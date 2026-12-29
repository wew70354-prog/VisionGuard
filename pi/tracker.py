"""停留追蹤：把背景建模每圈找到的 blob 追蹤成物體，靜止停留超過設定秒數才發警報。

判定規則（預設值可用參數調）：
- 中心相距 < 300 mm 的 blob 先合併（一個人站著，兩隻腳常被切成兩群）。
- 每圈把現有物體和這圈的 blob 依距離由近到遠配對，超過 400 mm 不配。
- 物體離「錨點」超過 500 mm 就算在移動：錨點移到目前位置、計時從頭開始；在半徑內晃動不影響計時。
- 停留滿 30 秒發一次 alert；已警報的物體離開錨點或消失時發 cleared。
- 沒配到的物體保留 2 秒（容許光達閃爍），超過才移除。
- 時間一律用每圈資料的 ts，重播錄影和即時串流結果一致；ts 倒退就清空重來。

用法（在電腦或樹莓派上都能跑）：
    python tracker.py --bg background.json --host 651d.local -v          # 即時串流
    python tracker.py --bg background.json --file recordings/x.jsonl     # 重播錄影
    python tracker.py --bg background.json --json > events.jsonl         # 事件存成 JSON Lines
"""

import argparse
import json
import math
import socket
import sys
import time
from dataclasses import dataclass
from pathlib import Path

_EPS = 1e-6


@dataclass
class Observation:
    x_mm: float      # 前方為 +x
    y_mm: float      # 左方為 +y
    width_mm: float
    points: int

    @property
    def angle_deg(self):
        return math.degrees(math.atan2(self.y_mm, self.x_mm))

    @property
    def distance_mm(self):
        return math.hypot(self.x_mm, self.y_mm)

    def dist_to(self, x, y):
        return math.hypot(self.x_mm - x, self.y_mm - y)


def _blob_obs(b):
    a = math.radians(b.angle_deg)
    return Observation(b.distance_mm * math.cos(a), b.distance_mm * math.sin(a), b.width_mm, b.points)


def merge_blobs(blobs, merge_mm=300.0):
    """依角度排序後，相鄰中心距 < merge_mm 的 blob 併成一個 Observation。"""
    groups = []
    for b in sorted(blobs, key=lambda b: b.angle_deg):
        o = _blob_obs(b)
        if groups and groups[-1][-1].dist_to(o.x_mm, o.y_mm) < merge_mm:
            groups[-1].append(o)
        else:
            groups.append([o])

    out = []
    for g in groups:
        if len(g) == 1:
            out.append(g[0])
            continue
        n = sum(o.points for o in g)
        out.append(Observation(
            x_mm=sum(o.x_mm * o.points for o in g) / n,
            y_mm=sum(o.y_mm * o.points for o in g) / n,
            width_mm=g[0].dist_to(g[-1].x_mm, g[-1].y_mm) + (g[0].width_mm + g[-1].width_mm) / 2,
            points=n))
    return out


@dataclass
class Event:
    kind: str          # "alert" 或 "cleared"
    track_id: int
    ts: float          # 事件發生的時間
    since_ts: float    # 開始靜止停留的時間
    dwell_s: float     # 停留秒數（cleared 為總停留秒數）
    obs: Observation   # 物體最後的位置與大小

    def to_dict(self):
        o = self.obs
        return {"kind": self.kind, "track_id": self.track_id, "ts": self.ts, "since_ts": self.since_ts,
                "dwell_s": round(self.dwell_s, 1), "angle_deg": round(o.angle_deg, 1),
                "distance_mm": round(o.distance_mm), "width_mm": round(o.width_mm),
                "x_mm": round(o.x_mm), "y_mm": round(o.y_mm)}

    def describe(self):
        o = self.obs
        if self.kind == "cleared":
            return f"[解除] 物體 #{self.track_id} 已離開，總共停留 {self.dwell_s:.0f} 秒"
        side = "左" if o.angle_deg > 3 else "右" if o.angle_deg < -3 else "正前"
        return (f"[警報] 物體 #{self.track_id} 在 {o.distance_mm / 1000:.2f} m @ {o.angle_deg:+.1f}°"
                f"（{side}方）停留 {self.dwell_s:.0f} 秒，寬約 {o.width_mm:.0f} mm")


@dataclass
class Track:
    id: int
    obs: Observation
    anchor_x: float
    anchor_y: float
    anchor_ts: float
    last_seen: float
    alerted: bool = False

    def dwell(self, ts):
        return max(0.0, ts - self.anchor_ts)

    def _event(self, kind, ts, dwell_s):
        return Event(kind, self.id, ts, self.anchor_ts, dwell_s, self.obs)


class DwellTracker:
    def __init__(self, dwell_s=30.0, radius_mm=500.0, gate_mm=400.0, lost_s=2.0, merge_mm=300.0):
        self.dwell_s = dwell_s
        self.radius_mm = radius_mm
        self.gate_mm = gate_mm
        self.lost_s = lost_s
        self.merge_mm = merge_mm
        self.tracks = []
        self._next_id = 1
        self._last_ts = None

    def update(self, ts, blobs):
        """餵一圈的偵測結果，回傳這圈產生的事件（先 cleared 後 alert）。"""
        if self._last_ts is not None and ts < self._last_ts:
            self.tracks = []  # 時間倒退（例如換了一份錄影）：舊的物體都不算了
        self._last_ts = ts

        obs = merge_blobs(blobs, self.merge_mm)
        pairs = sorted((t.obs.dist_to(o.x_mm, o.y_mm), ti, oi)
                       for ti, t in enumerate(self.tracks) for oi, o in enumerate(obs))
        used_t, used_o = set(), set()
        cleared, alerted = [], []
        for d, ti, oi in pairs:
            if d > self.gate_mm:
                break
            if ti in used_t or oi in used_o:
                continue
            used_t.add(ti)
            used_o.add(oi)
            t, o = self.tracks[ti], obs[oi]
            t.obs, t.last_seen = o, ts
            if o.dist_to(t.anchor_x, t.anchor_y) > self.radius_mm:  # 在移動：錨點跟過去、重新計時
                if t.alerted:
                    cleared.append(t._event("cleared", ts, t.dwell(ts)))
                    t.alerted = False
                t.anchor_x, t.anchor_y, t.anchor_ts = o.x_mm, o.y_mm, ts
            if not t.alerted and t.dwell(ts) >= self.dwell_s - _EPS:
                t.alerted = True
                alerted.append(t._event("alert", ts, t.dwell(ts)))

        keep = []
        for ti, t in enumerate(self.tracks):
            if ti in used_t or ts - t.last_seen <= self.lost_s + _EPS:
                keep.append(t)
            elif t.alerted:
                cleared.append(t._event("cleared", ts, t.last_seen - t.anchor_ts))
        self.tracks = keep

        for oi, o in enumerate(obs):
            if oi not in used_o:
                self.tracks.append(Track(self._next_id, o, o.x_mm, o.y_mm, ts, ts))
                self._next_id += 1
        return cleared + alerted


class TrackingSession:
    """給 lidar_server 用：讀背景檔、每圈偵測＋追蹤，產生要附在掃描訊息裡的欄位。

    - 背景檔不存在、讀不了、點數和掃描不符：追蹤關閉（回傳 {}），掃描照送，只記一次 log。
    - 每 check_every_s 秒檢查背景檔修改時間，變了就重新載入並清空追蹤（換背景不用重啟服務）。
    - 每筆都帶最近 keep_events 個事件，client 跳幀也不會漏掉警報（client 用 kind+track_id+ts 去重）。
    """

    def __init__(self, bg_path, dwell_s=30.0, keep_events=10, check_every_s=2.0, log=print, **tracker_kw):
        self.bg_path = Path(bg_path)
        self.dwell_s = dwell_s
        self.keep_events = keep_events
        self.check_every_s = check_every_s
        self.log = log
        self.tracker_kw = tracker_kw
        self.bg = None
        self.tracker = None
        self.events = []
        self._mtime = None
        self._next_check = None
        self._missing_logged = False
        self._paused = False  # 點數不符：等背景檔換掉才恢復

    def _check_background(self, ts):
        if self._next_check is not None and self._next_check - self.check_every_s <= ts < self._next_check:
            return
        self._next_check = ts + self.check_every_s
        try:
            mtime = self.bg_path.stat().st_mtime
        except OSError:
            if not self._missing_logged:
                self.log(f"[追蹤] 找不到背景檔 {self.bg_path}，追蹤關閉"
                         "（用 background.py learn 錄好放到這裡，會自動載入）")
                self._missing_logged = True
            self.bg, self._mtime = None, None
            return
        if mtime == self._mtime:
            return
        reload = self._mtime is not None
        self._mtime = mtime
        try:
            from background import BackgroundModel
            self.bg = BackgroundModel.load(self.bg_path)
        except (OSError, ValueError, KeyError) as e:
            self.log(f"[追蹤] 背景檔讀取失敗：{e}，追蹤關閉")
            self.bg = None
            return
        self.tracker = DwellTracker(dwell_s=self.dwell_s, **self.tracker_kw)
        self._paused = False
        self._missing_logged = False
        self.log(f"[追蹤] {'重新載入' if reload else '載入'}背景 {self.bg_path}（{len(self.bg.ranges)} 個角度），"
                 f"停留 {self.dwell_s:g} 秒警報")

    def fields(self, ts, ranges):
        self._check_background(ts)
        if self.bg is None or self._paused:
            return {}
        try:
            blobs = self.bg.detect(ranges)
        except ValueError as e:
            self.log(f"[追蹤] {e}；追蹤暫停，換上新的背景檔會自動恢復")
            self._paused = True
            return {}
        for e in self.tracker.update(ts, blobs):
            self.events.append(e.to_dict())
            self.log(f"[追蹤] {e.describe()}")
        del self.events[:-self.keep_events]
        tracks = [{"id": t.id, "angle_deg": round(t.obs.angle_deg, 1), "distance_mm": round(t.obs.distance_mm),
                   "width_mm": round(t.obs.width_mm), "dwell_s": round(t.dwell(ts), 1), "alerted": t.alerted}
                  for t in self.tracker.tracks]
        return {"tracks": tracks, "dwell_limit": self.dwell_s, "events": list(self.events)}


# ---------------- CLI ----------------

def iter_file(path):
    """逐圈讀 JSON Lines 錄影檔（lidar_server 的格式）。"""
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def iter_stream(host, port, retry_s=3.0):
    """逐圈讀即時串流；斷線（樹莓派重開機、Wi-Fi 斷）就每 retry_s 秒重連，不會結束。"""
    while True:
        try:
            with socket.create_connection((host, port), timeout=5) as s:
                reader = s.makefile("r", encoding="utf-8")
                reader.readline()  # 丟掉第一筆（可能是連線前的舊資料）
                print(f"[連線] {host}:{port}", file=sys.stderr, flush=True)
                for line in reader:
                    try:
                        yield json.loads(line)
                    except json.JSONDecodeError:
                        continue  # 斷線時可能收到半行
            print("[斷線] 對方關閉連線", file=sys.stderr, flush=True)
        except OSError as e:
            print(f"[重連] 連不上 {host}:{port}（{e}），{retry_s:.0f} 秒後再試", file=sys.stderr, flush=True)
        time.sleep(retry_s)


def _clock(ts):
    return time.strftime("%H:%M:%S", time.localtime(ts))


def run(scans, bg, tracker, as_json=False, verbose=False, out=sys.stdout):
    """每圈偵測 + 追蹤，印出事件；回傳警報次數。Ctrl+C 會停下並印總結。"""
    info = sys.stderr if as_json else out  # --json 時 stdout 只留事件，其他訊息走 stderr
    frames = n_alert = 0
    next_status = None
    try:
        for s in scans:
            ts = s["ts"]
            frames += 1
            for e in tracker.update(ts, bg.detect(s["ranges"])):
                n_alert += e.kind == "alert"
                if as_json:
                    print(json.dumps(e.to_dict(), ensure_ascii=False), file=out, flush=True)
                else:
                    print(f"{_clock(ts)} {e.describe()}", file=out, flush=True)
            if verbose and (next_status is None or ts >= next_status or ts < next_status - 1):
                next_status = ts + 1
                items = [f"#{t.id} {t.obs.distance_mm / 1000:.2f} m @ {t.obs.angle_deg:+.0f}° "
                         + ("已警報" if t.alerted else f"還差 {max(0, tracker.dwell_s - t.dwell(ts)):.0f} 秒")
                         for t in tracker.tracks]
                print(f"{_clock(ts)} 追蹤中：" + ("；".join(items) or "無"), file=info, flush=True)
    except KeyboardInterrupt:
        pass
    print(f"[結果] {frames} 圈，警報 {n_alert} 次", file=info, flush=True)
    return n_alert


def main():
    from background import BackgroundModel
    parser = argparse.ArgumentParser(description="VisionGuard 停留追蹤：物體靜止停留超過設定秒數就警報")
    parser.add_argument("--bg", default="background.json", help="background.py learn 錄的背景")
    src = parser.add_mutually_exclusive_group()
    src.add_argument("--file", help="JSON Lines 錄影檔")
    src.add_argument("--host", default="651d.local", help="即時串流的主機（預設 651d.local）")
    parser.add_argument("--port", type=int, default=5005)
    parser.add_argument("--dwell", type=float, default=30.0, help="停留幾秒才警報")
    parser.add_argument("--radius", type=float, default=500.0, help="離錨點超過幾 mm 算移動")
    parser.add_argument("--gate", type=float, default=400.0, help="前後兩圈相距幾 mm 內算同一個物體")
    parser.add_argument("--lost", type=float, default=2.0, help="消失幾秒才移除（容許閃爍）")
    parser.add_argument("--json", action="store_true", help="事件輸出成 JSON Lines（給 LLM 通報用）")
    parser.add_argument("-v", "--verbose", action="store_true", help="每秒列出追蹤中的物體與倒數")
    args = parser.parse_args()

    bg = BackgroundModel.load(args.bg)
    tracker = DwellTracker(dwell_s=args.dwell, radius_mm=args.radius, gate_mm=args.gate, lost_s=args.lost)
    scans = iter_file(args.file) if args.file else iter_stream(args.host, args.port)
    try:
        run(scans, bg, tracker, as_json=args.json, verbose=args.verbose)
    except ValueError as e:  # 背景點數和資料不同
        print(f"[錯誤] {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
