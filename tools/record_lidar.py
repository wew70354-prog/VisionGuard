r"""錄下光達串流（JSON Lines），每圈多加一個 pc_t（電腦收到的時間），之後可用 pi/make_lift_video.py 做成影片。

用法（PowerShell）：
    python tools\record_lidar.py                       # 錄到 pi\recordings\lift_topdown_日期時間.jsonl，最多 300 秒
    python tools\record_lidar.py --seconds 60 --out x.jsonl
Ctrl+C 或時間到就結束。光達伺服器可以同時給 Godot 與這支程式用。
"""

import argparse
import json
import os
import socket
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DIR = os.path.join(os.path.dirname(HERE), "pi", "recordings")


def main():
    parser = argparse.ArgumentParser(description="錄光達串流")
    parser.add_argument("--host", default="651d.local")
    parser.add_argument("--port", type=int, default=5005)
    parser.add_argument("--seconds", type=float, default=300.0, help="最長錄幾秒")
    parser.add_argument("--out", help="輸出檔（預設 pi\\recordings\\lift_topdown_時間.jsonl）")
    args = parser.parse_args()

    out = args.out or os.path.join(DEFAULT_DIR, time.strftime("lift_topdown_%Y%m%d_%H%M%S.jsonl"))
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    sock = socket.create_connection((args.host, args.port), timeout=10)
    sock.settimeout(5.0)
    print(f"已連上 {args.host}:{args.port}，錄到 {out}（最多 {args.seconds:.0f} 秒，Ctrl+C 結束）", flush=True)

    start = time.time()
    count = 0
    buf = b""
    with open(out, "w", encoding="utf-8") as f:
        try:
            while time.time() - start < args.seconds:
                try:
                    chunk = sock.recv(65536)
                except socket.timeout:
                    print("5 秒沒收到資料（光達伺服器還在嗎？）", flush=True)
                    continue
                if not chunk:
                    print("伺服器關閉連線", flush=True)
                    break
                now = time.time()
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(row, dict) or "ranges" not in row:
                        continue
                    row["pc_t"] = now
                    f.write(json.dumps(row, separators=(",", ":")) + "\n")
                    count += 1
                    if count % 100 == 0:
                        f.flush()
                        print(f"已錄 {count} 圈（{now - start:.0f} 秒）", flush=True)
        except KeyboardInterrupt:
            pass
    sock.close()
    print(f"結束：共 {count} 圈 → {out}", flush=True)
    return 0 if count else 1


if __name__ == "__main__":
    sys.exit(main())
