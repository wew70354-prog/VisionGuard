"""錄一段光達資料，比較濾波前後的雜訊指標（給報告用）。

    python noise_report.py --record raw.jsonl --host 651d.local --count 100   # 從 server 錄 100 圈
    python noise_report.py raw.jsonl                                          # 分析已錄的檔案

錄的時候場景請保持靜止（人不要走進光達視野），指標才代表感測雜訊本身。
注意：server 若已開濾波，錄到的就是濾波後的資料；要錄原始資料請用 --filter 1 啟動 server。

指標（只看「多數圈都有回波」的角度）：
- 距離標準差：同一角度在各圈之間的跳動，越小越穩。
- 逐圈變化：相鄰兩圈同一角度距離差的平均。
- 閃爍率：相鄰兩圈之間「有回波 ↔ 無回波」切換的比例，霧邊緣閃爍主要來自這個。
"""

import argparse
import json
import socket
import statistics

from scan_filter import TemporalMedianFilter


def record(path, host, port, count):
    with socket.create_connection((host, port), timeout=5) as s, open(path, "w", encoding="utf-8") as f:
        reader = s.makefile("r", encoding="utf-8")
        for i in range(count):
            f.write(reader.readline())
            print(f"\r錄製 {i + 1}/{count}", end="", flush=True)
    print()


def metrics(scans):
    n = len(scans[0])
    stds, steps, flips, pairs = [], [], 0, 0
    for i in range(n):
        col = [s[i] for s in scans]
        valid = [r for r in col if r > 0]
        if len(valid) >= len(col) * 0.8 and len(valid) >= 2:
            stds.append(statistics.pstdev(valid))
            steps += [abs(a - b) for a, b in zip(col, col[1:]) if a > 0 and b > 0]
        flips += sum((a > 0) != (b > 0) for a, b in zip(col, col[1:]))
        pairs += len(col) - 1
    return {
        "穩定角度數": len(stds),
        "距離標準差 中位數 (mm)": statistics.median(stds),
        "距離標準差 平均 (mm)": statistics.mean(stds),
        "距離標準差 最大 (mm)": max(stds),
        "逐圈變化 平均 (mm)": statistics.mean(steps),
        "閃爍率 (%)": 100.0 * flips / pairs,
        "平均有效點": statistics.mean(sum(r > 0 for r in s) for s in scans),
    }


def main():
    parser = argparse.ArgumentParser(description="光達雜訊分析")
    parser.add_argument("file", help="JSON Lines 檔（lidar_server 的輸出格式）")
    parser.add_argument("--record", action="store_true", help="先從 server 錄製再分析")
    parser.add_argument("--host", default="651d.local")
    parser.add_argument("--port", type=int, default=5005)
    parser.add_argument("--count", type=int, default=100)
    parser.add_argument("--window", type=int, default=3, help="中位數濾波的圈數")
    args = parser.parse_args()

    if args.record:
        record(args.file, args.host, args.port, args.count)
    with open(args.file, encoding="utf-8") as f:
        raw = [json.loads(line)["ranges"] for line in f if line.strip()]
    filt = TemporalMedianFilter(args.window)
    filtered = [filt(s) for s in raw][args.window:]  # 去掉剛啟動還在累積的前幾圈
    a, b = metrics(raw[args.window:]), metrics(filtered)
    print(f"共 {len(raw)} 圈，{len(raw[0])} 點；濾波：時間中位數 {args.window} 圈")
    print(f"{'指標':<22}{'原始':>10}{'濾波後':>10}")
    for k in a:
        print(f"{k:<22}{a[k]:>10.2f}{b[k]:>10.2f}")


if __name__ == "__main__":
    main()
