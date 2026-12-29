"""停留警報 → 本機 Ollama 產生繁體中文通報（在電腦上執行）。

事件來源（二選一）：
- 即時：連樹莓派 lidar_server 的串流（預設 651d.local:5005），每圈都帶最近 10 個 events，這裡挑出新的。
- 檔案／管線：tracker.py --json 輸出的事件 JSON Lines（重播錄影時用，不用接光達）。

每個事件整理成情境（時間、時段、方位、距離、大小提示、停留秒數、區域、同地點第幾次警報）交給 LLM。
LLM 連不上、逾時、寫出簡體字、空白或太長，就改用固定句型，通報不會漏。

用法（PowerShell，在 pi 資料夾）：
    $env:PYTHONIOENCODING = "utf-8"
    python notifier.py                                   # 即時，連 651d.local
    python notifier.py --zones zones.json                # 加上區域名稱（門口、置物櫃前…）
    python tracker.py --bg background.json --file recordings/lift_20261110.jsonl --json | python notifier.py --events -

在樹莓派上獨立跑（不開電腦也會推 Telegram；電腦開著就用電腦的 LLM，關著自動改固定句型）：
    python3 notifier.py --host 127.0.0.1 --ollama http://<電腦IP>:11434 --timeout 20 --telegram telegram.env
"""

import argparse
import json
import queue
import re
import socket
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_MODEL = "qwen2.5:7b"
DEFAULT_OLLAMA = "http://127.0.0.1:11434"  # 用 localhost 時 Windows 會先試 IPv6，每次多等約 2 秒
MAX_CHARS = 120  # 超過就當成 LLM 失控，改用固定句型

# 常見簡體字（繁體裡不會這樣寫的）；LLM 偶爾會冒出簡體，抓到就改用固定句型
_SIMPLIFIED = set("这个们时间离开发现区东体处动无为该请检说对没还过进长两员数据报关观务统实场状态"
                  "确认记录点测侦达来应内后听见车门边单让给级话线着与从当")

SYSTEM_PROMPT = """你是「VisionGuard 光達視域偵測系統」的通報員。根據提供的偵測資料，用繁體中文（台灣用語）寫一則簡短通報給值班人員。
規則：
- 只能使用資料裡的事實；不要猜測身分、性別、意圖，也不要寫出資料裡沒有的東西，不要自己推算其他數字。
- 物體大小只能照「大小提示」的說法描述。
- 通報前面系統會自己加上時間，內文不要再寫時間。
- 位置：有區域名稱就只用區域名稱，不要再加方位或角度；沒有區域才用方位。
- 警報：一到兩句、60 字以內；先講位置、距離與停留秒數，再給一個具體建議（例如請人員前往確認）。
- 若「同地點第幾次警報」大於 1，在句尾點出「同一地點第 N 次」。
- 解除：一句、30 字以內，只說明物體已離開與總停留秒數，不要給建議。
- 只輸出通報內容，不要標題、前言、引號或 Markdown。"""


# ---------------- 情境整理 ----------------

def direction_label(angle_deg):
    """光達座標：正前方 0°，逆時針（左）為正。"""
    a = abs(angle_deg)
    side = "左" if angle_deg > 0 else "右"
    if a <= 15:
        return "正前方"
    if a <= 75:
        return f"{side}前方"
    if a <= 105:
        return f"{side}側"
    return f"{side}後方"


def size_hint(width_mm):
    if width_mm < 150:
        return "小型，寬不到 15 公分"
    if width_mm < 300:
        return "中型，約一個箱子寬"
    if width_mm <= 800:
        return "大小接近一個站立的人"
    return "大型，可能是多人或大型物品"


def zone_of(angle_deg, distance_mm, zones):
    """zones：[{"name", "from_deg", "to_deg", 選填 "max_mm"}]，回傳第一個符合的區域名稱。"""
    for z in zones or []:
        if z["from_deg"] <= angle_deg <= z["to_deg"] and distance_mm <= z.get("max_mm", float("inf")):
            return z["name"]
    return None


def _period(hour):
    if hour < 5 or hour >= 23:
        return "深夜"
    if hour < 8:
        return "清晨"
    if hour < 12:
        return "上午"
    if hour < 14:
        return "中午"
    if hour < 18:
        return "下午"
    return "晚上"


def build_context(event, zones=None, history=None):
    """把 tracker 的事件整理成給 LLM／固定句型用的情境。history：先前警報的情境（只放 alert）。"""
    lt = time.localtime(event["ts"])
    direction = direction_label(event["angle_deg"])
    zone = zone_of(event["angle_deg"], event["distance_mm"], zones)
    place = zone or direction
    repeat = 1 + sum(1 for h in history or [] if (h["zone"] or h["direction"]) == place)
    return {
        "kind": event["kind"],
        "track_id": event["track_id"],
        "time": time.strftime("%H:%M:%S", lt),
        "period": _period(lt.tm_hour),
        "direction": direction,
        "angle_deg": round(event["angle_deg"], 1),
        "distance_m": round(event["distance_mm"] / 1000, 2),
        "width_cm": round(event["width_mm"] / 10),
        "size_hint": size_hint(event["width_mm"]),
        "dwell_s": round(event["dwell_s"]),
        "zone": zone,
        "repeat": repeat,
    }


def template_message(ctx):
    place = ctx["zone"] or ctx["direction"]
    if ctx["kind"] == "cleared":
        return f"【解除】{place}的物體已離開，總共停留 {ctx['dwell_s']} 秒。"
    nth = f"（同地點第 {ctx['repeat']} 次）" if ctx["repeat"] > 1 else ""
    return (f"【警報】{place} {ctx['distance_m']:.2f} 公尺處有物體（{ctx['size_hint']}），已停留 {ctx['dwell_s']} 秒"
            f"{nth}，請派人確認。")


def build_messages(ctx):
    kind = "停留警報" if ctx["kind"] == "alert" else "警報解除"
    facts = [
        f"事件：{kind}",
        f"時間：{ctx['time']}（{ctx['period']}）",
        # 有區域就不給方位，否則 LLM 會寫成「左側走道左前方」
        f"區域：{ctx['zone']}" if ctx["zone"] else f"方位：{ctx['direction']}（{ctx['angle_deg']:+.1f}°）",
        f"距離光達：{ctx['distance_m']:.2f} 公尺",
        f"寬度：約 {ctx['width_cm']} 公分；大小提示：{ctx['size_hint']}",
        f"{'停留' if ctx['kind'] == 'alert' else '總共停留'}：{ctx['dwell_s']} 秒",
    ]
    if ctx["kind"] == "alert" and ctx["repeat"] > 1:  # 第 1 次不給，免得 LLM 寫「同一地點第 1 次」
        facts.append(f"同地點第幾次警報：{ctx['repeat']}")
    return [{"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": "偵測資料：\n" + "\n".join(facts)}]


def has_simplified(text):
    return any(ch in _SIMPLIFIED for ch in text)


def _clean(text):
    text = "".join(line.strip() for line in text.replace("**", "").splitlines())  # 多行接成一行
    if len(text) >= 2 and text[0] in "\"「『“" and text[-1] in "\"」』”":
        text = text[1:-1].strip()
    return text


_FIRST_TIME = re.compile(r"[^，。,]*第\s*[0-9一二三四五六七八九十]+\s*次[^，。,]*[，。,]?")


def _drop_first_time(text):
    """第 1 次警報時資料沒給次數，7B 仍常寫「同一地點第 1 次」甚至「第二次」，把講次數的子句刪掉。"""
    text = _FIRST_TIME.sub("", text).strip()
    if text.endswith(("，", ",")):
        text = text[:-1] + "。"
    return text


# ---------------- Ollama ----------------

def post_json(url, payload, timeout):
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def tcp_probe(url, timeout=2.0):
    """回傳一個探測函式：timeout 秒內連得上 Ollama 的埠就 True。電腦關機時防火牆不回應，不探測就要等完整個 chat 逾時。"""
    parts = urllib.parse.urlsplit(url)
    addr = (parts.hostname, parts.port or 11434)

    def probe():
        try:
            socket.create_connection(addr, timeout=timeout).close()
            return True
        except OSError:
            return False
    return probe


class Notifier:
    def __init__(self, model=DEFAULT_MODEL, url=DEFAULT_OLLAMA, zones=None, timeout=60.0, post=post_json,
                 retry_s=60.0, clock=time.monotonic, probe=None):
        self.model = model
        self.chat_url = url.rstrip("/") + "/api/chat"
        self.zones = zones
        self.timeout = timeout
        self.post = post
        self.retry_s = retry_s    # Ollama 失敗後這段時間內不再試（電腦關機時不用每則都等逾時）
        self.clock = clock
        self.probe = probe
        self._down_until = None
        self.history = []  # 先前警報的情境，算「同地點第幾次」
        self._alerted = {}  # track_id → 警報時的情境，解除時講同一個地點

    def _chat(self, messages):
        payload = {"model": self.model, "messages": messages, "stream": False,
                   "options": {"temperature": 0.3}, "keep_alive": "30m"}
        try:
            if self.probe is not None and not self.probe():
                raise ConnectionError("連不上 Ollama（電腦沒開或沒開放區網連線）")
            reply = self.post(self.chat_url, payload, self.timeout)["message"]["content"]
        except Exception:
            self._down_until = self.clock() + self.retry_s
            raise
        self._down_until = None
        return reply

    def warmup(self):
        """先把模型載進顯示卡，第一個警報才不用等載入。"""
        try:
            self._chat([{"role": "user", "content": "回覆「好」"}])
            return True
        except Exception:
            return False

    def notify(self, event):
        ctx = build_context(event, self.zones, self.history)
        rec = {"kind": ctx["kind"], "track_id": ctx["track_id"], "ts": event["ts"],
               "text": None, "source": "llm", "latency_s": 0.0, "model": self.model, "context": ctx}
        if ctx["kind"] != "alert":
            # 解除事件帶的是離開前最後的位置（人走掉時已經移開），改講當初警報的地點
            alerted = self._alerted.pop(ctx["track_id"], None)
            if alerted is not None:
                ctx.update(direction=alerted["direction"], zone=alerted["zone"])
            # 解除只要一句「已離開、停留幾秒」，7B 模型反而會把警報內容重講一次，直接用固定句型
            rec.update(text=template_message(ctx), source="template")
            return rec
        self.history.append(ctx)
        self._alerted[ctx["track_id"]] = ctx
        if self._down_until is not None and self.clock() < self._down_until:
            rec.update(text=template_message(ctx), source="template",
                       error=f"Ollama 稍早連不上，{self.retry_s:g} 秒內不重試")
            return rec
        t0 = time.perf_counter()
        text, error = None, None
        try:
            text = _clean(self._chat(build_messages(ctx)))
            if ctx["repeat"] == 1:
                text = _drop_first_time(text)
            if not text:
                error = "LLM 回覆空白"
            elif len(text) > MAX_CHARS:
                error = f"LLM 回覆太長（{len(text)} 字）"
            elif has_simplified(text):
                error = f"LLM 回覆含簡體字：{text}"
        except Exception as e:  # 連不上、逾時、格式不對都改用固定句型
            error = f"Ollama 失敗：{e}"
        rec.update(text=text, latency_s=round(time.perf_counter() - t0, 2))
        if error:
            rec.update(text=template_message(ctx), source="template", error=error)
        return rec


# ---------------- Telegram ----------------

def load_env(path):
    """讀 KEY=VALUE 檔（# 開頭是註解）。telegram.env 放 token，不要放進專案資料夾。"""
    env = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


def post_form(url, data, timeout):
    body = urllib.parse.urlencode(data).encode("utf-8")
    with urllib.request.urlopen(url, data=body, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def format_telegram(rec):
    ctx = rec["context"]
    head = "🚨 VisionGuard 停留警報" if rec["kind"] == "alert" else "✅ VisionGuard 警報解除"
    text = rec["text"]
    for tag in ("【警報】", "【解除】"):
        text = text.removeprefix(tag)
    msg = f"{head}｜{ctx['time']}\n{text}"
    if rec["source"] == "llm":
        msg += f"\n（本機 LLM {rec['model']} 產生）"
    return msg


class TelegramSender:
    def __init__(self, token, chat_ids, post=post_form, timeout=10.0):
        self.token = token
        self.chat_ids = list(chat_ids)
        self.post = post
        self.timeout = timeout

    @classmethod
    def from_env(cls, env, **kw):
        ids = [c.strip() for c in env["TELEGRAM_CHAT_ID"].split(",") if c.strip()]
        return cls(env["TELEGRAM_TOKEN"], ids, **kw)

    def send(self, text):
        """傳給每個 chat；失敗只回傳錯誤訊息（不丟例外、不含 token），通報流程照常。"""
        url = f"https://api.telegram.org/bot{self.token}/sendMessage"
        errors = []
        for chat_id in self.chat_ids:
            try:
                resp = self.post(url, {"chat_id": chat_id, "text": text}, self.timeout)
                if not resp.get("ok"):
                    errors.append(f"chat {chat_id}：{resp.get('description', '未知錯誤')}")
            except Exception as e:
                errors.append(f"chat {chat_id}：{e}".replace(self.token, "<token>"))
        return errors


# ---------------- 事件來源 ----------------

class EventFilter:
    """串流每圈都帶最近 10 個事件；用 kind+track_id+ts 去重。剛連上那一圈帶的是舊事件，不重報。"""

    def __init__(self):
        self.seen = set()
        self.primed = False

    def new_events(self, frame):
        fresh = []
        for e in frame.get("events", []):
            key = (e["kind"], e["track_id"], e["ts"])
            if key not in self.seen:
                self.seen.add(key)
                fresh.append(e)
        if not self.primed:
            self.primed = True
            return []
        return fresh


def _emit(rec, out, log, telegram=None):
    tag = f"{rec['source']} {rec['latency_s']:.1f}s"
    print(f"[通報] {rec['context']['time']} {rec['text']}  （{tag}）", file=out, flush=True)
    if rec.get("error"):
        print(f"       ↳ 改用固定句型：{rec['error']}", file=out, flush=True)
    if telegram is not None:
        errors = telegram.send(format_telegram(rec))
        rec["telegram"] = "ok" if not errors else errors
        for e in errors:
            print(f"       ↳ Telegram 失敗：{e}", file=out, flush=True)
    if log is not None:
        print(json.dumps(rec, ensure_ascii=False), file=log, flush=True)


def run_events(lines, notifier, out=sys.stdout, log=None, telegram=None):
    """逐行讀事件 JSON Lines（tracker.py --json 的輸出），回傳通報數。"""
    n = 0
    for line in lines:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict) or event.get("kind") not in ("alert", "cleared"):
            continue
        _emit(notifier.notify(event), out, log, telegram)
        n += 1
    return n


def run_frames(frames, notifier, out=sys.stdout, log=None, telegram=None):
    """讀串流的每一圈，新事件丟給背景執行緒呼叫 LLM（LLM 要幾秒，不能卡住讀串流）。回傳通報數。"""
    jobs = queue.Queue()
    count = [0]

    def worker():
        while True:
            event = jobs.get()
            if event is None:
                return
            _emit(notifier.notify(event), out, log, telegram)
            count[0] += 1

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    filt = EventFilter()
    try:
        for frame in frames:
            for e in filt.new_events(frame):
                jobs.put(e)
    finally:
        jobs.put(None)
        t.join()
    return count[0]


# ---------------- CLI ----------------

def main():
    parser = argparse.ArgumentParser(description="VisionGuard 停留警報 → Ollama 繁體中文通報")
    parser.add_argument("--host", default="651d.local", help="樹莓派 lidar_server 主機")
    parser.add_argument("--port", type=int, default=5005)
    parser.add_argument("--events", help="改讀事件 JSON Lines 檔（tracker.py --json 的輸出），- 代表 stdin")
    parser.add_argument("--zones", help="區域設定 JSON：[{\"name\", \"from_deg\", \"to_deg\", 選填 \"max_mm\"}]")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--ollama", default=DEFAULT_OLLAMA)
    parser.add_argument("--timeout", type=float, default=60.0, help="等 LLM 回覆的秒數上限")
    parser.add_argument("--telegram", help="telegram.env（TELEGRAM_TOKEN、TELEGRAM_CHAT_ID，多個 chat 用逗號分隔）")
    parser.add_argument("--log", default="notifications.jsonl", help="通報紀錄（JSON Lines，附加寫入）")
    args = parser.parse_args()

    for s in (sys.stdout, sys.stderr, sys.stdin):
        s.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    zones = json.loads(Path(args.zones).read_text(encoding="utf-8")) if args.zones else None
    notifier = Notifier(model=args.model, url=args.ollama, zones=zones, timeout=args.timeout,
                        probe=tcp_probe(args.ollama))
    telegram = None
    if args.telegram:
        telegram = TelegramSender.from_env(load_env(args.telegram))
        print(f"[Telegram] 推播到 {len(telegram.chat_ids)} 個聊天", file=sys.stderr, flush=True)

    print(f"[LLM] 載入 {args.model}…", file=sys.stderr, flush=True)
    if notifier.warmup():
        print("[LLM] 就緒", file=sys.stderr, flush=True)
    else:
        print(f"[LLM] 連不上 Ollama（{args.ollama}）或沒有 {args.model}，先用固定句型通報", file=sys.stderr, flush=True)

    with open(args.log, "a", encoding="utf-8") as log:
        try:
            if args.events:
                src = sys.stdin if args.events == "-" else open(args.events, encoding="utf-8")
                n = run_events(src, notifier, log=log, telegram=telegram)
            else:
                from tracker import iter_stream
                n = run_frames(iter_stream(args.host, args.port), notifier, log=log, telegram=telegram)
        except KeyboardInterrupt:
            return
    print(f"[結果] 通報 {n} 則，紀錄在 {args.log}", file=sys.stderr, flush=True)


if __name__ == "__main__":
    main()
