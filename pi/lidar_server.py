"""VisionGuard 樹莓派端：把光達掃描以 JSON Lines（每筆一行）透過 TCP 廣播給 Godot。

用法：
    python lidar_server.py                  # 假資料，監聽 :5005（IPv4＋IPv6），10 Hz
    python lidar_server.py --port 6000 --hz 5 --no-noise
    python3 lidar_server.py --real          # 接 Hokuyo 實機（預設 /dev/ttyACM0）
每筆資料格式：{"ts": 秒, "angle_min": 度, "angle_step": 度, "ranges": [mm, ...]}，0 代表無效。
工作目錄有背景檔（--bg，預設 background.json）時會開啟停留追蹤，每筆再多三個欄位：
    "tracks": [{"id", "angle_deg", "distance_mm", "width_mm", "dwell_s", "alerted"}, ...]  目前追蹤中的物體
    "dwell_limit": 秒                                                                    停留幾秒警報
    "events": [{"kind": "alert"/"cleared", "track_id", "ts", ...}, ...]                  最近 10 個事件（每筆都帶）
背景檔換掉會在 2 秒內自動重新載入。
"""

import argparse
import json
import select
import socket
import threading
import time

from fake_lidar import DEFAULT_LAYOUT, FakeLidar
from scan_filter import TemporalMedianFilter
from tracker import TrackingSession


class Broadcaster:
    """接受多個 client 連線，每筆資料送給所有人；送不出去的 client 直接移除。"""

    ACCEPT_RETRY_SEC = 1.0

    def __init__(self, host, port):
        if host == "::" and socket.has_dualstack_ipv6():
            # 同一個 socket 收 IPv4 與 IPv6：651d.local 會先解析成 IPv6，只聽 IPv4 的話第一次連線會被拒
            self._server = socket.create_server((host, port), family=socket.AF_INET6, dualstack_ipv6=True)
        else:
            self._server = socket.create_server(("0.0.0.0" if host == "::" else host, port))
        self.address = self._server.getsockname()[:2]
        self._clients = []
        self._lock = threading.Lock()
        threading.Thread(target=self._accept_loop, daemon=True).start()

    def _accept(self):
        return self._server.accept()

    def _accept_loop(self):
        while True:
            try:
                conn, addr = self._accept()
            except OSError as e:  # 例如連線數用完（EMFILE）；執行緒結束的話之後永遠連不上
                print(f"[錯誤] 接受連線失敗：{e}，{self.ACCEPT_RETRY_SEC:g} 秒後重試")
                time.sleep(self.ACCEPT_RETRY_SEC)
                continue
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            conn.settimeout(1.0)  # client 卡住時不要拖慢掃描迴圈
            with self._lock:
                self._clients.append(conn)
            print(f"[連線] {addr[0].removeprefix('::ffff:')}:{addr[1]}")  # IPv4 經雙協定 socket 進來會帶 ::ffff: 前綴

    def send(self, data):
        with self._lock:
            for conn in self._clients[:]:
                try:
                    conn.sendall(data)
                except OSError:
                    self._clients.remove(conn)
                    conn.close()
                    print("[斷線] 一個 client 離開")

    def prune(self):
        """不送資料也能清掉對方已關閉的連線（光達斷線時 Godot 會一直逾時重連）。"""
        with self._lock:
            if not self._clients:
                return
            readable, _, _ = select.select(self._clients, [], [], 0)
            for conn in readable:
                try:
                    closed = conn.recv(1, socket.MSG_PEEK) == b""  # 可讀但讀到 0 bytes = 對方關閉
                except OSError:
                    closed = True
                if closed:
                    self._clients.remove(conn)
                    conn.close()
                    print("[斷線] 一個 client 離開")

    def client_count(self):
        with self._lock:
            return len(self._clients)


def main():
    parser = argparse.ArgumentParser(description="VisionGuard 光達資料 TCP 伺服器")
    parser.add_argument("--host", default="::", help="預設 :: = IPv4 與 IPv6 都收；0.0.0.0 = 只收 IPv4")
    parser.add_argument("--port", type=int, default=5005)
    parser.add_argument("--hz", type=float, default=10.0)
    parser.add_argument("--no-noise", action="store_true", help="關閉雜訊與掉點")
    parser.add_argument("--layout", default=str(DEFAULT_LAYOUT), help="場景配置（Godot 自動匯出）")
    parser.add_argument("--height", type=float, help="光達架設高度（m），預設用 layout.json 裡的值")
    parser.add_argument("--real", action="store_true", help="接 Hokuyo URG-04LX-UG01 實機（需要 pyserial）")
    parser.add_argument("--device", default="/dev/ttyACM0", help="實機序列埠，Windows 為 COMx")
    parser.add_argument("--filter", type=int, default=3, metavar="N",
                        help="時間中位數濾波圈數（預設 3，約多 100 ms 延遲；1 = 關閉，送原始資料）")
    parser.add_argument("--bg", default="background.json", help="背景檔；存在就開啟停留追蹤（background.py learn 產生）")
    parser.add_argument("--dwell", type=float, default=30.0, help="停留幾秒警報（預設 30）")
    args = parser.parse_args()
    scan_filter = TemporalMedianFilter(max(1, args.filter))
    session = TrackingSession(args.bg, dwell_s=args.dwell)

    if args.real:
        from hokuyo_lidar import HokuyoLidar
        try:
            lidar = HokuyoLidar(args.device)
        except (OSError, RuntimeError) as e:
            raise SystemExit(f"[錯誤] 打不開光達 {args.device}：{e}\n"
                             "  檢查：ls -l /dev/ttyACM*、帳號是否在 dialout 群組、USB 線與供電")
        source = f"Hokuyo 實機 {lidar.info.get('SERI', '')}（{args.device}，{lidar.steps} 點）"
    else:
        noise = {"noise_mm": 0.0, "dropout_rate": 0.0} if args.no_noise else {}
        lidar = FakeLidar(args.layout, mount_height=args.height, **noise)
        source = f"假光達資料（架設高度 {lidar.mount_height:.2f} m）"
    server = Broadcaster(args.host, args.port)
    filter_text = f"中位數濾波 {scan_filter.window} 圈" if scan_filter.window > 1 else "不濾波"
    print(f"[啟動] {source}，{filter_text}，監聽 {args.host}:{args.port}，{args.hz:g} Hz（Ctrl+C 結束）")

    period = 1.0 / args.hz
    next_t = time.perf_counter()
    sent = 0
    last_report = time.monotonic()
    try:
        while True:
            try:
                ranges = scan_filter(lidar.get_scan())
            except (OSError, RuntimeError) as e:  # USB 被拔掉、光達沒回應等，等一下重新連線
                print(f"[錯誤] 讀取光達失敗：{e}，1 秒後重新連線")
                scan_filter.reset()  # 斷線前後的資料不要混在一起算中位數
                server.prune()  # 沒資料可送時，send() 發現不了已離開的 client
                time.sleep(1.0)
                try:
                    lidar.reconnect()
                    print("[重連] 光達已重新連線")
                except (OSError, RuntimeError) as e2:
                    print(f"[錯誤] 重新連線失敗：{e2}")
                next_t = time.perf_counter()
                continue
            msg = {"ts": time.time(), "angle_min": lidar.angle_min_deg, "angle_step": lidar.angle_step_deg, "ranges": ranges}
            msg.update(session.fields(msg["ts"], ranges))
            server.send((json.dumps(msg, separators=(",", ":")) + "\n").encode())
            sent += 1
            if time.monotonic() - last_report >= 5.0:
                print(f"[狀態] 已產生 {sent} 筆，目前連線 {server.client_count()} 個")
                last_report = time.monotonic()
            next_t += period
            delay = next_t - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            else:
                next_t = time.perf_counter()  # 算太慢就不追進度，避免爆量補送
    except KeyboardInterrupt:
        print("\n[結束]")


if __name__ == "__main__":
    main()
