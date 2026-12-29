"""假光達：讀 Godot 匯出的 layout.json（場景配置），做 raycast 產生 URG-04LX-UG01 格式的距離陣列。

layout.json 由 Godot 執行時自動寫出，場景只要在 Godot 裡改，這裡不用跟著改。
只有跨過光達架設高度的零件會被掃到（例如架 30 cm 高只會掃到桌腳、椅腳）。

光達座標系：光達在原點，x 朝正前方、y 朝左，角度逆時針為正，單位 m。
之後接實機時，另寫一個有 get_scan() 的 HokuyoLidar 取代這個類別即可。
"""

import json
import math
import random
import time
from pathlib import Path

STEPS = 683
ANGLE_STEP_DEG = 360.0 / 1024.0  # 約 0.352°
ANGLE_MIN_DEG = -ANGLE_STEP_DEG * (STEPS - 1) / 2  # 約 -119.88°
RANGE_MIN_MM = 20
RANGE_MAX_MM = 5600

DEFAULT_LAYOUT = Path(__file__).with_name("layout.json")
_A0 = math.radians(ANGLE_MIN_DEG)
_STEP = math.radians(ANGLE_STEP_DEG)


class FakeLidar:
    angle_min_deg = ANGLE_MIN_DEG
    angle_step_deg = ANGLE_STEP_DEG

    def __init__(self, layout_path=DEFAULT_LAYOUT, mount_height=None, noise_mm=10.0, dropout_rate=0.005):
        layout_path = Path(layout_path)
        if not layout_path.exists():
            raise FileNotFoundError(f"找不到 {layout_path}，請先用 Godot 執行一次模擬（會自動產生）")
        layout = json.loads(layout_path.read_text(encoding="utf-8"))
        self.mount_height = layout["mount_height"] if mount_height is None else mount_height
        self.noise_mm = noise_mm
        self.dropout_rate = dropout_rate
        sx, sy, rot = layout["sensor"]
        self._sensor = (sx, sy, math.cos(rot), math.sin(rot))
        self._dirs = [(math.cos(_A0 + _STEP * i), math.sin(_A0 + _STEP * i)) for i in range(STEPS)]

        # 只留跨過掃描高度的零件，轉成光達座標的線段 / 圓
        self._segments = []
        self._circles = []
        for part in layout["parts"]:
            if not part["z0"] <= self.mount_height <= part["z1"]:
                continue
            if "poly" in part:
                pts = [self._to_lidar(x, y) for x, y in part["poly"]]
                self._segments += list(zip(pts, pts[1:] + pts[:1]))
            else:
                cx, cy, r = part["circle"]
                self._circles.append((*self._to_lidar(cx, cy), r / 100.0))
        self._walkers = [w for w in layout["walkers"] if w["z0"] <= self.mount_height <= w["z1"]]
        self._t0 = time.monotonic()

    def _to_lidar(self, x_cm, y_cm):
        """Godot 畫面座標（cm，y 朝下）→ 光達座標（m，x 朝前、y 朝左）。"""
        sx, sy, c, s = self._sensor
        dx, dy = (x_cm - sx) / 100.0, (y_cm - sy) / 100.0
        return dx * c + dy * s, dx * s - dy * c

    def _walker_position(self, walker):
        """行人沿封閉路徑等速移動（最後一點會走回第一點），回傳光達座標。"""
        path = walker["path"]
        segs = list(zip(path, path[1:] + path[:1]))
        lengths = [math.dist(a, b) for a, b in segs]
        s = (time.monotonic() - self._t0) * walker["speed"] % sum(lengths)
        for (a, b), length in zip(segs, lengths):
            if s <= length:
                k = s / length
                return self._to_lidar(a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k)
            s -= length
        return self._to_lidar(*path[0])

    def get_scan(self):
        """回傳 STEPS 個距離（mm，int），0 代表無效（沒回波或超出量程）。"""
        best = [math.inf] * STEPS
        for p, q in self._segments:
            self._cast_segment(best, p, q)
        circles = self._circles + [(*self._walker_position(w), w["radius"] / 100.0) for w in self._walkers]
        for cx, cy, r in circles:
            self._cast_circle(best, cx, cy, r)
        return [self._to_mm(d) for d in best]

    def _ray_range(self, lo, hi):
        """角度區間 [lo, hi]（弧度）內的射線編號。"""
        return range(max(0, math.ceil((lo - _A0) / _STEP)), min(STEPS - 1, math.floor((hi - _A0) / _STEP)) + 1)

    def _cast_segment(self, best, p, q):
        # 只測線段張角範圍內的射線，桌腳這種小零件只會測到一兩條
        (px, py), (qx, qy) = p, q
        ex, ey = qx - px, qy - py
        tp = math.atan2(py, px)
        diff = (math.atan2(qy, qx) - tp + math.pi) % math.tau - math.pi
        cross_pe = px * ey - py * ex
        for i in self._ray_range(min(tp, tp + diff), max(tp, tp + diff)):
            dx, dy = self._dirs[i]
            den = dx * ey - dy * ex
            if abs(den) > 1e-12:
                s = cross_pe / den
                if 0.0 < s < best[i]:
                    best[i] = s

    def _cast_circle(self, best, cx, cy, r):
        d2 = cx * cx + cy * cy
        if d2 <= r * r:
            return
        phi = math.atan2(cy, cx)
        half = math.asin(r / math.sqrt(d2))
        for i in self._ray_range(phi - half, phi + half):
            dx, dy = self._dirs[i]
            b = dx * cx + dy * cy
            disc = b * b - (d2 - r * r)
            if disc >= 0.0:
                s = b - math.sqrt(disc)
                if 0.0 < s < best[i]:
                    best[i] = s

    def _to_mm(self, dist_m):
        if math.isinf(dist_m):
            return 0
        mm = dist_m * 1000.0 + random.gauss(0.0, self.noise_mm)
        if random.random() < self.dropout_rate or not RANGE_MIN_MM <= mm <= RANGE_MAX_MM:
            return 0
        return round(mm)
