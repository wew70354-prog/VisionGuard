"""升降台橋接：電腦上跑，Godot 用本機 TCP 傳指令，這支程式轉給 Uno 的序列埠。

用法（PowerShell）：
    python lift_bridge.py                    # 自動找 Uno（USB VID 0403／PID 6001），聽 127.0.0.1:5006
    python lift_bridge.py --port COM5        # 手動指定序列埠
    python lift_bridge.py --fake             # 假 Uno，不接硬體；--fake-scale 0.3 把時間縮短
    python lift_bridge.py --exit-on-disconnect   # Godot 連上後又離線就停馬達並結束（啟動檔用）
    python lift_bridge.py --up-power 80      # Uno 開機後把往上力道設成 80%（預設 100；Uno 每次重開機都會回到韌體預設 60%）

協定（每行一筆 JSON）：
    Godot → 橋接   {"cmd": "up" | "down" | "stop"}
    橋接開機後會先設 Uno 的往上力道（p）與往上速度（w），Uno 每次重開機都會回預設，所以每次都要設。
    橋接 → Godot   {"event": "ready" | "moving" | "stopped" | "error", "dir": "up"|"down", "msg": "...",
                    "pos": "top" | "bottom" | "unknown"}      pos 只在 ready 與 stopped 事件裡
Uno 指令（見 arduino/README.md）：t＋換行＝往上 5 秒、b＋換行＝往下 10 秒、s＝立刻停。

位置記憶：t／b 自然跑完（沒被 s 打斷）就知道升降台在頂或底，記在 lift_state.json；移動一開始就先記成 unknown，
被打斷、橋接中途被殺掉、或檔案壞掉都當作位置不明。--forget-position 忽略存檔。注意：用別的方式（例如原本的按鈕盒）
動過升降台，程式不會知道。

安全：Godot 斷線、橋接結束時一定對 Uno 送 s；序列埠壞掉後不再寫入，只回報 error。
"""

import argparse
import json
import os
import queue
import socket
import sys
import threading
import time

import serial
import serial.tools.list_ports

UNO_VID, UNO_PID = 0x0403, 0x6001
DEFAULT_PORT = 5006
READY_FALLBACK_S = 3.0  # 開序列埠後 Uno 會重開機；這麼久沒等到 READY 就當作已就緒

COMMANDS = {"up": b"t\n", "down": b"b\n", "stop": b"s"}


def find_uno_port(ports=None):
    """找 Uno 的序列埠（FTDI 0403:6001）。COM 號碼會變，所以用 VID／PID 找。"""
    if ports is None:
        ports = serial.tools.list_ports.comports()
    for p in ports:
        if p.vid == UNO_VID and p.pid == UNO_PID:
            return p.device
    return None


def encode_cmd(name):
    try:
        return COMMANDS[name]
    except (KeyError, TypeError):
        raise ValueError(f"未知指令：{name!r}") from None


def parse_uno_line(line):
    """把 Uno 回的一行文字轉成給 Godot 的事件；不認得的回 None。"""
    if line.startswith("READY"):
        return {"event": "ready"}
    if line == "UP":
        return {"event": "moving", "dir": "up"}
    if line == "DOWN":
        return {"event": "moving", "dir": "down"}
    if line == "STOP":
        return {"event": "stopped"}
    if line.startswith("BUSY"):
        return {"event": "error", "msg": "busy"}
    if line.startswith("?"):
        return {"event": "error", "msg": "bad command"}
    return None


class FakeUno:
    """假 Uno：介面同 pyserial（write／readline／close），行為同 lift_controller.ino。"""

    UP_S, DOWN_S = 5.0, 10.0  # 全速往上全程 t 的秒數；w 設得越慢，t 就越久

    def __init__(self, scale=1.0):
        self.scale = scale
        self.writes = []  # 收到的每一筆寫入，測試用
        self._queue = queue.Queue()
        self._lock = threading.Lock()
        self._moving = False
        self._timer = None
        self._up_speed = 100
        self._say("READY  u 1 = up, d 1 = down, s = stop")

    def _say(self, text):
        self._queue.put((text + "\r\n").encode())

    def write(self, data):
        self.writes.append(data)
        if data == b"s":
            with self._lock:
                if self._timer:
                    self._timer.cancel()
                self._moving = False
            self._say("STOP")
        elif data.startswith(b"p ") and data.endswith(b"\n"):
            self._say("UP POWER " + data[2:-1].decode())
        elif data.startswith(b"w ") and data.endswith(b"\n"):
            self._up_speed = int(data[2:-1])
            self._say("UP SPEED " + data[2:-1].decode())
        elif data[:2] in (b"u ", b"d ") and data.endswith(b"\n"):
            with self._lock:
                if self._moving:
                    self._say("BUSY (s = stop)")
                    return
                self._moving = True
                self._timer = threading.Timer(float(data[2:-1]) * self.scale, self._finish)
                self._timer.daemon = True
                self._timer.start()
            self._say("UP" if data[:1] == b"u" else "DOWN")
        elif data in (b"t\n", b"b\n"):
            with self._lock:
                if self._moving:
                    self._say("BUSY (s = stop)")
                    return
                self._moving = True
                up = data == b"t\n"
                seconds = self.UP_S * 100 / self._up_speed if up else self.DOWN_S
                self._timer = threading.Timer(seconds * self.scale, self._finish)
                self._timer.daemon = True
                self._timer.start()
            self._say("UP" if up else "DOWN")

    def _finish(self):
        with self._lock:
            self._moving = False
        self._say("STOP")

    def readline(self):
        try:
            return self._queue.get(timeout=0.2)
        except queue.Empty:
            return b""

    def close(self):
        with self._lock:
            if self._timer:
                self._timer.cancel()


class LiftBridge:
    def __init__(self, serial_port, host="127.0.0.1", port=DEFAULT_PORT, exit_on_disconnect=False,
                 up_power=None, verbose=False, state_path=None, forget_position=False, up_speed=None,
                 up_full=None, down_seconds=None, log_path=None):
        self._serial = serial_port
        self._exit_on_disconnect = exit_on_disconnect
        self._log_path = log_path
        self._down_seconds = down_seconds  # 往下固定跑幾秒；有給就用 d <秒> 取代韌體的 b
        self._up_full = up_full  # 往上固定跑幾秒（也是 Godot 對應高度用的全程秒數）；有給就用 u <秒> 取代 t
        self._up_speed = up_speed  # 百分比 25-100：往上用「通電一下、停一下」放慢（力道仍是 up_power），Uno 重開機也會回 100
        self._up_power = up_power  # 百分比 10-100；Uno 每次重開機都會回到韌體預設 60%，所以每次開機後要重設
        self._power_sent = False
        self._verbose = verbose
        self._state_path = state_path
        self._pos = "unknown" if forget_position else self._load_pos()
        self._moving_dir = None  # 正在往哪個方向動（"up"／"down"），沒在動是 None
        self._interrupted = False  # 這一段移動有沒有被我們送 s 打斷
        self._server = socket.create_server((host, port))
        self._server.settimeout(0.2)
        self.port = self._server.getsockname()[1]
        self._lock = threading.Lock()  # 保護 _client／_ready／_failed，並讓「狀態＋送出」不被打斷
        self._client = None
        self._ready = False
        self._failed = False
        self._closing = threading.Event()
        self._threads = []

    # ---- 啟動與結束 ----
    def start(self):
        for target in (self._accept_loop, self._serial_loop):
            thread = threading.Thread(target=target, daemon=True)
            thread.start()
            self._threads.append(thread)
        timer = threading.Timer(READY_FALLBACK_S, self._mark_ready)
        timer.daemon = True
        timer.start()

    def serve_forever(self):
        self.start()
        self._closing.wait()

    def wait_closed(self, timeout=None):
        """等橋接結束；結束了回 True，逾時回 False。"""
        return self._closing.wait(timeout)

    def close(self):
        if self._closing.is_set():
            return
        self._closing.set()
        if not self._failed:
            try:
                self._serial.write(b"s")  # 結束前一定先停馬達
            except (serial.SerialException, OSError):
                pass
        self._server.close()
        with self._lock:
            if self._client:
                self._client.close()
        for thread in self._threads:  # 等背景執行緒收尾（它們可能還在處理剛送出的 s 的回應、寫位置檔）
            if thread is not threading.current_thread():
                thread.join(timeout=1.0)
        self._serial.close()

    # ---- 位置記憶 ----
    def _load_pos(self):
        try:
            with open(self._state_path, encoding="utf-8") as f:
                pos = json.load(f).get("pos")
        except (TypeError, OSError, ValueError, AttributeError):  # 沒設路徑、沒有檔、壞掉、不是 dict
            return "unknown"
        return pos if pos in ("top", "bottom") else "unknown"

    def _set_pos(self, pos):
        self._pos = pos
        if self._state_path:
            try:
                with open(self._state_path, "w", encoding="utf-8") as f:
                    json.dump({"pos": pos, "saved_at": time.time()}, f)
            except OSError:
                pass

    def _track(self, event):
        """Uno 事件進來時更新位置，並在 ready／stopped 事件上附上 pos。"""
        with self._lock:
            kind = event["event"]
            if kind == "moving":
                self._moving_dir, self._interrupted = event["dir"], False
                self._set_pos("unknown")  # 在途中位置不明；這時被殺掉，下次也不會誤信舊位置
            elif kind == "stopped" and self._moving_dir:
                self._set_pos("unknown" if self._interrupted else ("top" if self._moving_dir == "up" else "bottom"))
                self._moving_dir = None
            if kind in ("ready", "stopped"):
                return {**event, "pos": self._pos}
        return event

    def _ready_event_locked(self):
        return {"event": "ready", "pos": self._pos}

    def _log(self, text):
        line = f"{time.strftime('%H:%M:%S')} {text}"
        if self._verbose:
            print(line, flush=True)
        if self._log_path:  # 關掉視窗後還能回頭看發生什麼事
            try:
                with open(self._log_path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except OSError:
                pass

    def _send_up_power(self):
        """Uno 準備好之後，設一次往上力道（之後的 t／u 才會推得動）。"""
        with self._lock:
            if self._power_sent or self._failed:
                return
            self._power_sent = True
        if self._up_power is not None:
            self._write(f"p {self._up_power}\n".encode())
        if self._up_speed is not None:
            self._write(f"w {self._up_speed}\n".encode())

    # ---- 送事件給 Godot ----
    def _send_locked(self, conn, event):
        try:
            conn.sendall((json.dumps(event) + "\n").encode())
        except OSError:
            pass

    def _send(self, event):
        with self._lock:
            if self._client:
                self._send_locked(self._client, event)

    def _mark_ready(self):
        with self._lock:
            if self._ready or self._failed:
                return
            self._ready = True
            if self._client:
                self._send_locked(self._client, self._ready_event_locked())
        self._send_up_power()

    def _fail(self):
        with self._lock:
            if self._failed:
                return
            self._failed = True
            if self._client:
                self._send_locked(self._client, {"event": "error", "msg": "serial lost"})

    # ---- Uno → Godot ----
    def _serial_loop(self):
        while not self._closing.is_set():
            try:
                raw = self._serial.readline()
            except (serial.SerialException, OSError):
                self._fail()
                return
            if not raw:
                continue
            text = raw.decode("utf-8", "replace").strip()
            self._log(f"[Uno] {text}")
            event = parse_uno_line(text)
            if event is None:
                continue
            if event["event"] == "ready":
                with self._lock:
                    self._ready = True
            event = self._track(event)
            if event["event"] == "ready":
                self._send_up_power()
            self._send(event)

    # ---- Godot → Uno ----
    def _accept_loop(self):
        while not self._closing.is_set():
            try:
                conn, _ = self._server.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            with self._lock:
                if self._client is not None:  # 一次只接一個 Godot
                    conn.close()
                    continue
                self._client = conn
                if self._failed:
                    self._send_locked(conn, {"event": "error", "msg": "serial lost"})
                elif self._ready:
                    self._send_locked(conn, self._ready_event_locked())
            threading.Thread(target=self._client_loop, args=(conn,), daemon=True).start()

    def _client_loop(self, conn):
        try:
            for raw in conn.makefile("rb"):
                self._handle_line(raw)
        except OSError:
            pass
        finally:
            with self._lock:
                if self._client is conn:
                    self._client = None
                failed = self._failed
            conn.close()
            if not failed and not self._closing.is_set():
                self._write(b"s")  # Godot 走了，馬達不能繼續跑
            if self._exit_on_disconnect:
                self.close()  # 啟動檔用：Godot 關了橋接也跟著結束

    def _handle_line(self, raw):
        self._log(f"[Godot] {raw.decode('utf-8', 'replace').strip()}")
        try:
            message = json.loads(raw)
            data = encode_cmd(message["cmd"])
            if data == COMMANDS["up"] and self._up_full is not None:
                data = f"u {self._up_full:.1f}\n".encode()  # 使用者設幾秒就往上跑幾秒
            elif data == COMMANDS["down"] and self._down_seconds is not None:
                data = f"d {self._down_seconds:.1f}\n".encode()  # 使用者設幾秒就往下跑幾秒
        except (ValueError, KeyError, TypeError):  # JSONDecodeError 與 encode_cmd 的 ValueError 都在內
            self._send({"event": "error", "msg": "bad json or unknown cmd"})
            return
        if self._failed:
            self._send({"event": "error", "msg": "serial lost"})
            return
        self._write(data)

    def _write(self, data):
        if data == b"s":
            with self._lock:
                self._interrupted = True  # 這一段移動是被我們停下的，不算自然跑完
        try:
            self._serial.write(data)
        except (serial.SerialException, OSError):
            self._fail()


def main():
    parser = argparse.ArgumentParser(description="升降台橋接（Godot ⇄ Uno）")
    parser.add_argument("--port", help="Uno 的序列埠（預設自動找）")
    parser.add_argument("--fake", action="store_true", help="用假 Uno，不接硬體")
    parser.add_argument("--fake-scale", type=float, default=1.0, help="假 Uno 的時間倍率（0.3 = 縮短成 30%%）")
    parser.add_argument("--listen-port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--up-power", type=int, default=100, choices=range(10, 101), metavar="10-100",
                        help="Uno 開機後設定的往上力道百分比（預設 100）")
    parser.add_argument("--up-speed", type=int, default=100, choices=range(10, 101), metavar="10-100",
                        help="往上的速度百分比（預設 100 = 連續全速；調低會變成通電一下、停一下，掃描點雲更密）")
    parser.add_argument("--up-full", type=float, default=None,
                        help="往上固定跑幾秒（0.5-35）；有給就用「往上 N 秒」取代韌體的 t")
    parser.add_argument("--down-seconds", type=float, default=None,
                        help="往下固定跑幾秒（0.5-11）；有給就用「往下 N 秒」取代韌體的 b")
    parser.add_argument("--log-file", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "lift_bridge.log"),
                        help="收發紀錄檔（預設 tools/lift_bridge.log，每次啟動接在後面）；給空字串就不寫")
    parser.add_argument("--state-file", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "lift_state.json"),
                        help="記住升降台位置的檔案（預設 tools/lift_state.json）")
    parser.add_argument("--forget-position", action="store_true", help="忽略存檔，把位置當作不明")
    parser.add_argument("--quiet", action="store_true", help="不印收發紀錄")
    parser.add_argument("--exit-on-disconnect", action="store_true", help="Godot 連上後又離線，就讓馬達停下並結束橋接")
    args = parser.parse_args()

    if args.up_full is not None and not 0.5 <= args.up_full <= 35.0:
        parser.error("--up-full 要在 0.5 到 35 秒之間（韌體單次往上最多 35 秒）")
    if args.down_seconds is not None and not 0.5 <= args.down_seconds <= 11.0:
        parser.error("--down-seconds 要在 0.5 到 11 秒之間（韌體單次往下最多 11 秒）")
    if args.fake:
        ser, where = FakeUno(scale=args.fake_scale), f"假 Uno（時間 ×{args.fake_scale:g}）"
    else:
        port = args.port or find_uno_port()
        if not port:
            print("[錯誤] 找不到 Uno（USB 序列裝置 0403:6001）。檢查 USB 線，或用 --port COMx 指定。", file=sys.stderr)
            return 1
        try:
            ser = serial.Serial(port, 115200, timeout=0.2)
        except serial.SerialException as e:
            print(f"[錯誤] 打不開 {port}：{e}\n  可能被 Arduino IDE 序列埠監視器或 arduino-cli monitor 佔用。", file=sys.stderr)
            return 1
        where = f"Uno（{port}）"
    try:
        bridge = LiftBridge(ser, port=args.listen_port, exit_on_disconnect=args.exit_on_disconnect,
                            up_power=args.up_power, up_speed=args.up_speed, up_full=args.up_full, down_seconds=args.down_seconds, log_path=args.log_file or None, verbose=not args.quiet,
                            state_path=args.state_file, forget_position=args.forget_position)
    except OSError as e:
        print(f"[錯誤] 無法監聽 127.0.0.1:{args.listen_port}：{e}（橋接是不是已經在跑？）", file=sys.stderr)
        return 1
    bridge._log(f"==== 橋接啟動 {where} 參數：{' '.join(sys.argv[1:])}")
    print(f"橋接啟動：{where} <-> 127.0.0.1:{bridge.port}，Ctrl+C 結束（結束前會先讓馬達停）")  # 不用 ⇄：cp950 終端機印不出來
    try:
        bridge.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        bridge.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
