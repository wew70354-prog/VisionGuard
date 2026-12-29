"""背景建模：錄空場景當基準，之後每圈比對，找出「比基準近、角度連續」的新物體。

用法（在電腦或樹莓派上都能跑）：
    python background.py learn --host 651d.local --frames 50 -o background.json     # 錄即時串流當基準
    python background.py learn --file recordings/filtered_live.jsonl --frames 50 -o background.json
    python background.py check --host 651d.local --bg background.json --frames 300  # 統計誤報
    python background.py check --file recordings/x.jsonl --bg background.json --skip 50

判定規則（預設值可用參數調）：
- 每個角度的基準 = 錄製期間有效值的中位數；多數圈沒回波的角度記 0（開放空間，任何回波都算新東西）。
- 距離 100 mm 以內的點不算（實測外殼、線材附近會冒出單圈雜點）。
- 讀值比基準近超過 max(150 mm, 基準 × 3%) 才算前景；變遠（東西被移走）不算。
- 基準取「自己與左右各 1 點」中最近的那個比，物體邊緣在前景／背景間跳動時不會誤報。
- 前景點依角度分群：中間最多容許 1 點空缺，相鄰兩點距離差超過 200 mm 就切開；少於 4 點的群丟掉。
"""

import argparse
import json
import math
import statistics
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Blob:
    start: int          # 起點 index（含）
    end: int            # 終點 index（含）
    points: int         # 前景點數
    distance_mm: float  # 距離中位數
    angle_deg: float    # 中心角度（逆時針為正，0 = 正前方）
    width_mm: float     # 兩端點的直線距離（可見寬度）

    def describe(self):
        side = "左" if self.angle_deg > 3 else "右" if self.angle_deg < -3 else "正前"
        return (f"{self.distance_mm / 1000:.2f} m @ {self.angle_deg:+.1f}°（{side}方），"
                f"寬約 {self.width_mm:.0f} mm，{self.points} 點")


def _polar_xy(r, angle_deg):
    a = math.radians(angle_deg)
    return r * math.cos(a), r * math.sin(a)


def find_blobs(ranges, mask, angle_min, angle_step, min_points=4, max_gap=1, max_jump_mm=200):
    """把 mask 為 True 的點依角度連續性分群，回傳 Blob 清單（由右到左）。"""
    groups, cur = [], []
    for i, (r, fg) in enumerate(zip(ranges, mask)):
        if not fg:
            continue
        if cur and (i - cur[-1] > max_gap + 1 or abs(r - ranges[cur[-1]]) > max_jump_mm):
            groups.append(cur)
            cur = []
        cur.append(i)
    if cur:
        groups.append(cur)

    blobs = []
    for g in groups:
        if len(g) < min_points:
            continue
        s, e = g[0], g[-1]
        x1, y1 = _polar_xy(ranges[s], angle_min + angle_step * s)
        x2, y2 = _polar_xy(ranges[e], angle_min + angle_step * e)
        blobs.append(Blob(start=s, end=e, points=len(g),
                          distance_mm=statistics.median(ranges[i] for i in g),
                          angle_deg=angle_min + angle_step * (s + e) / 2,
                          width_mm=math.hypot(x2 - x1, y2 - y1)))
    return blobs


class BackgroundModel:
    def __init__(self, ranges, angle_min, angle_step, margin_mm=150, rel_margin=0.03, neighbor=1,
                 min_range_mm=100, min_points=4, max_gap=1, max_jump_mm=200):
        self.ranges = list(ranges)
        self.angle_min = angle_min
        self.angle_step = angle_step
        self.margin_mm = margin_mm
        self.rel_margin = rel_margin
        self.min_range_mm = min_range_mm
        self.min_points = min_points
        self.max_gap = max_gap
        self.max_jump_mm = max_jump_mm
        # 每個角度的比較基準：自己與左右 neighbor 點中最近的有效背景；全是 0 就維持 0（開放空間）
        n = len(self.ranges)
        self._ref = []
        for i in range(n):
            near = [r for r in self.ranges[max(0, i - neighbor):i + neighbor + 1] if r > 0]
            self._ref.append(min(near) if near else 0)

    @classmethod
    def learn(cls, scans, angle_min, angle_step, min_valid_ratio=0.5, **kwargs):
        scans = [list(s) for s in scans]
        if not scans:
            raise ValueError("至少要 1 圈資料")
        if any(len(s) != len(scans[0]) for s in scans):
            raise ValueError("每圈點數不一致，不能混在一起建背景")
        need = math.floor(len(scans) * min_valid_ratio) + 1  # 過半圈數有回波才算有背景
        base = []
        for column in zip(*scans):
            valid = sorted(r for r in column if r > 0)
            base.append(valid[(len(valid) - 1) // 2] if len(valid) >= need else 0)
        return cls(base, angle_min, angle_step, **kwargs)

    def foreground(self, ranges):
        if len(ranges) != len(self.ranges):
            raise ValueError(f"點數 {len(ranges)} 和背景 {len(self.ranges)} 不同，要重新錄背景")
        out = []
        for r, ref in zip(ranges, self._ref):
            if r < self.min_range_mm:  # 0 = 無效；太近的是外殼、線材附近的雜點
                out.append(False)
            elif ref == 0:
                out.append(True)
            else:
                out.append(r < ref - max(self.margin_mm, ref * self.rel_margin))
        return out

    def detect(self, ranges):
        return find_blobs(ranges, self.foreground(ranges), self.angle_min, self.angle_step,
                          self.min_points, self.max_gap, self.max_jump_mm)

    def save(self, path, frames=None):
        data = {"created": time.strftime("%Y-%m-%d %H:%M:%S"), "frames": frames,
                "angle_min": self.angle_min, "angle_step": self.angle_step, "ranges": self.ranges}
        Path(path).write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")

    @classmethod
    def load(cls, path, **kwargs):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(data["ranges"], data["angle_min"], data["angle_step"], **kwargs)


# ---------------- CLI ----------------

def _read_scans(args, frames, skip=0):
    """從檔案或即時串流讀 frames 圈（先丟掉 skip 圈）。"""
    if args.file:
        with open(args.file, encoding="utf-8") as f:
            rows = [json.loads(line) for line in f if line.strip()]
        return rows[skip:skip + frames] if frames else rows[skip:]
    from measure import collect
    return collect(args.host, args.port, skip + frames)[skip:]


def cmd_learn(args):
    scans = _read_scans(args, args.frames, args.skip)
    print(f"[錄背景] 讀到 {len(scans)} 圈，場景裡不要有人走動")
    bg = BackgroundModel.learn([s["ranges"] for s in scans], scans[0]["angle_min"], scans[0]["angle_step"])
    bg.save(args.out, frames=len(scans))
    valid = sum(r > 0 for r in bg.ranges)
    print(f"[完成] 存到 {args.out}：{len(bg.ranges)} 個角度，{valid} 個有背景、{len(bg.ranges) - valid} 個是開放空間")


def cmd_check(args):
    bg = BackgroundModel.load(args.bg, margin_mm=args.margin, min_points=args.min_points)
    scans = _read_scans(args, args.frames, args.skip)
    hit_frames = 0
    for k, s in enumerate(scans):
        blobs = bg.detect(s["ranges"])
        if blobs:
            hit_frames += 1
            if args.verbose or hit_frames <= 10:
                print(f"  第 {k + args.skip} 圈：" + "；".join(b.describe() for b in blobs))
    print(f"[結果] {len(scans)} 圈中有 {hit_frames} 圈偵測到物體（{hit_frames / max(1, len(scans)):.1%}）")


def main():
    parser = argparse.ArgumentParser(description="VisionGuard 背景建模與新物體偵測")
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("learn", "check"):
        p = sub.add_parser(name)
        src = p.add_mutually_exclusive_group()
        src.add_argument("--file", help="JSON Lines 錄影檔（lidar_server 的格式）")
        src.add_argument("--host", default="651d.local", help="即時串流的主機（預設 651d.local）")
        p.add_argument("--port", type=int, default=5005)
        p.add_argument("--frames", type=int, default=50 if name == "learn" else 0,
                       help="讀幾圈（check 讀檔時 0 = 全部）")
        p.add_argument("--skip", type=int, default=0, help="先跳過幾圈")
    sub.choices["learn"].add_argument("-o", "--out", default="background.json")
    chk = sub.choices["check"]
    chk.add_argument("--bg", default="background.json")
    chk.add_argument("--margin", type=float, default=150, help="比背景近多少 mm 才算前景")
    chk.add_argument("--min-points", type=int, default=4)
    chk.add_argument("-v", "--verbose", action="store_true", help="列出每一圈的偵測結果")
    args = parser.parse_args()
    if args.cmd == "check" and not args.file and not args.frames:
        args.frames = 100  # 即時串流不能讀「全部」
    {"learn": cmd_learn, "check": cmd_check}[args.cmd](args)


if __name__ == "__main__":
    main()
