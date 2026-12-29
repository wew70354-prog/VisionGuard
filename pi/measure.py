"""測試用量測工具：從 lidar_server 收幾圈資料，報告指定方向的距離與最近物體的位置。

    python measure.py                         # 正前方 ±2° 的距離，收 20 圈
    python measure.py --angle 90 --frames 30  # 左側 90°（逆時針為正）

距離以光達掃描中心（頂部圓形旋轉頭的中心軸）為原點。
"""

import argparse
import json
import math
import socket
import statistics


def collect(host, port, frames):
    with socket.create_connection((host, port), timeout=5) as s:
        reader = s.makefile("r", encoding="utf-8")
        reader.readline()  # 丟掉第一筆（可能是連線前就在緩衝區的舊資料）
        return [json.loads(reader.readline()) for _ in range(frames)]


def main():
    parser = argparse.ArgumentParser(description="VisionGuard 量測工具")
    parser.add_argument("--host", default="651d.local")
    parser.add_argument("--port", type=int, default=5005)
    parser.add_argument("--frames", type=int, default=20)
    parser.add_argument("--angle", type=float, default=0.0, help="要量的方向（度，0 = 正前方，逆時針為正）")
    parser.add_argument("--width", type=float, default=2.0, help="方向兩側各取幾度")
    args = parser.parse_args()

    scans = collect(args.host, args.port, args.frames)
    a0, step = scans[0]["angle_min"], scans[0]["angle_step"]
    n = len(scans[0]["ranges"])
    angle_of = lambda i: a0 + step * i

    # 1. 指定方向：每圈取扇區內有效值的中位數
    sector = [i for i in range(n) if abs(angle_of(i) - args.angle) <= args.width]
    per_frame = []
    for s in scans:
        vals = [s["ranges"][i] for i in sector if s["ranges"][i] > 0]
        if vals:
            per_frame.append(statistics.median(vals))
    print(f"[方向 {args.angle:+.0f}°±{args.width:g}°] ", end="")
    if per_frame:
        sd = statistics.pstdev(per_frame) if len(per_frame) > 1 else 0.0
        print(f"距離 {statistics.mean(per_frame):.0f} mm（標準差 {sd:.1f}，範圍 {min(per_frame):.0f}–{max(per_frame):.0f}，"
              f"有回波 {len(per_frame)}/{len(scans)} 圈）")
    else:
        print("沒有回波")

    # 2. 最近物體：每個角度取各圈中位數，找最近點，往兩側延伸到距離差 > 100 mm 為止
    med = []
    for i in range(n):
        vals = [s["ranges"][i] for s in scans if s["ranges"][i] > 0]
        med.append(statistics.median(vals) if len(vals) >= len(scans) // 2 else 0)
    valid = [i for i in range(n) if med[i] > 0]
    if not valid:
        print("[最近物體] 沒有任何回波")
        return
    k = min(valid, key=lambda i: med[i])
    lo = hi = k
    while lo > 0 and med[lo - 1] > 0 and abs(med[lo - 1] - med[lo]) < 100:
        lo -= 1
    while hi < n - 1 and med[hi + 1] > 0 and abs(med[hi + 1] - med[hi]) < 100:
        hi += 1
    span = math.radians(step * (hi - lo + 1))
    center = (angle_of(lo) + angle_of(hi)) / 2
    side = "左" if center > 3 else "右" if center < -3 else "正前"
    print(f"[最近物體] {med[k]:.0f} mm @ {angle_of(k):+.1f}°；物體橫跨 {angle_of(lo):+.1f}° ~ {angle_of(hi):+.1f}°"
          f"（中心 {center:+.1f}°，在光達{side}方，可見寬度約 {2 * med[k] * math.sin(span / 2):.0f} mm）")


if __name__ == "__main__":
    main()
