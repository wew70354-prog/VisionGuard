"""VisionGuard 五分鐘展示影片（錄影重播，不需接光達）。

用法（PowerShell，在 pi 資料夾）：
    $env:PYTHONIOENCODING = "utf-8"
    python make_demo_video.py out.mp4                  # 完整 5 分鐘
    python make_demo_video.py --preview 10 40 100 230 290   # 只輸出指定秒數的畫面（PNG）檢查版面

結構（共 300 秒，1280x720、15 fps）：
    ① 0:00–0:20  標題與系統架構
    ② 0:20–1:08  光達掃描與背景建模（12-15 實機錄影 130–178 秒）
    ③ 1:08–3:21  停留警報（12-15 實機錄影前 133 秒；追蹤器重新重播，警報文字是本機 LLM 實際產生的）
    ④ 3:21–3:36  手機實機通報畫面（12-15 iPhone Telegram 截圖，緩慢捲動）
    ⑤ 3:36–4:36  升降台 3D 點雲掃描（11-10 實機錄影）
    ⑥ 4:36–5:00  成果

警報文字來自 recordings/demo_video_alerts.json（用 notifier.py 的 Notifier 產生）。
"""

import argparse
import bisect
import json
import math
import sys
import time
from pathlib import Path

import matplotlib
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from background import BackgroundModel
from tracker import DwellTracker

HERE = Path(__file__).resolve().parent
REC = HERE / "recordings"
W, H, FPS = 1280, 720, 15
TOTAL_S = 300

BG = (16, 20, 24)
PANEL = (24, 29, 35)
VIEW_BG = (13, 17, 21)
LINE = (42, 48, 56)
TXT = (230, 233, 238)
DIM = (138, 149, 163)
ACC = (255, 197, 49)
RED = (255, 90, 60)
GRN = (60, 200, 120)
CYAN = (90, 200, 232)
ORANGE = (255, 150, 50)

SECTIONS = [("①", "系統架構", 0, 20), ("②", "光達掃描與背景建模", 20, 68), ("③", "停留警報", 68, 201),
            ("④", "手機實機通報", 201, 216), ("⑤", "升降台 3D 點雲掃描", 216, 276), ("⑥", "成果", 276, 300)]

CAPTIONS = {
    1: [(0, 15, "光達每秒掃描約 10 圈，每圈 682 個距離點（240°）"),
        (15, 32, "背景建模：先錄一段淨空場景，記住每個角度的牆面與家具距離"),
        (32, 48, "比背景更近的點標成前景，相連的點框成一個物體")],
    2: [(0, 28, "追蹤：靜止的物體開始倒數，在 500 mm 範圍內晃動不影響計時"),
        (28, 40, "停留滿 30 秒 → 發出警報，本機 LLM 產生繁體中文通報"),
        (40, 118, "物體持續停留，警報維持；移動或離開後自動解除"),
        (118, 133, "物體被移動超過 500 mm → 解除通報，並重新計時")],
    3: [(0, 15, "實機測試的 Telegram 通報：警報與解除都推到手機，附本機 LLM 產生的繁體中文說明")],
    4: [(0, 41, "升降台載著光達上升，每一圈掃描疊成 3D 點雲（11/10 實測）"),
        (41, 60, "完整點雲旋轉檢視；高度依時間換算（相對值），新版改為由上往下掃（開發中）")],
}

_fonts = {}


def font(size, bold=False):
    key = (size, bold)
    if key not in _fonts:
        _fonts[key] = ImageFont.truetype(r"C:\Windows\Fonts\msjhbd.ttc" if bold else r"C:\Windows\Fonts\msjh.ttc", size)
    return _fonts[key]


def text(d, xy, s, size=20, fill=TXT, bold=False, anchor="la"):
    d.text(xy, s, font=font(size, bold), fill=fill, anchor=anchor)


def wrap(s, size, max_w, bold=False):
    """逐字折行（中文沒有空白可斷）。"""
    f = font(size, bold)
    lines, cur = [], ""
    for ch in s:
        if f.getlength(cur + ch) > max_w and cur:
            lines.append(cur)
            cur = ch
        else:
            cur += ch
    if cur:
        lines.append(cur)
    return lines


def mix(c, k):
    return tuple(int(v * k + b * (1 - k)) for v, b in zip(c, VIEW_BG))


# ------------------------------------------------------------ 資料

class Recording:
    def __init__(self, path, tkey="ts", tmax=None, tmin=0.0):
        rows = [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]
        t0 = rows[0][tkey]
        rows = [r for r in rows if tmin <= r[tkey] - t0 <= (tmax if tmax is not None else 1e9)]
        self.rows = rows
        self.t0 = rows[0][tkey]  # 時間從切出來的第一圈算起
        self.times = [r[tkey] - self.t0 for r in rows]
        self.a0 = rows[0]["angle_min"]
        self.st = rows[0]["angle_step"]
        self.tkey = tkey
        self.ang = np.radians(self.a0 + self.st * np.arange(len(rows[0]["ranges"])))

    def at(self, t):
        i = max(0, min(len(self.rows) - 1, bisect.bisect_right(self.times, t) - 1))
        return i, self.rows[i]


# ------------------------------------------------------------ 2D 掃描畫面

def scan_view(size, rec, ranges, bg=None, bg_alpha=0.0, show_fg=False, blobs=None, tracks=None, scale_h=5.2, back_m=1.2):
    """回傳 2D 俯視圖（PIL Image）。前方朝上，光達在畫面下方；tracks 是 (id, x_mm, y_mm, width_mm, dwell_s, alerted)。"""
    w, h = size
    img = Image.new("RGB", size, VIEW_BG)
    d = ImageDraw.Draw(img)
    m = h / scale_h
    cx, cy = w / 2, h - back_m * m
    for rm in (1, 2, 3, 4):
        d.ellipse([cx - rm * m, cy - rm * m, cx + rm * m, cy + rm * m], outline=(30, 37, 45))
        text(d, (cx + 5, cy - rm * m + 2), f"{rm} m", 13, (80, 92, 106))
    d.line([(cx, 0), (cx, h)], fill=(30, 37, 45))
    d.line([(0, cy), (w, cy)], fill=(30, 37, 45))

    def pt(r_mm, a):
        r = r_mm / 1000.0
        return cx - r * math.sin(a) * m, cy - r * math.cos(a) * m

    if bg is not None and bg_alpha > 0:
        col = mix((120, 130, 142), bg_alpha)
        for r, a in zip(bg.ranges, rec.ang):
            if 100 < r < 4000:
                x, y = pt(r, a)
                d.ellipse([x - 1.5, y - 1.5, x + 1.5, y + 1.5], fill=col)
    fg = bg.foreground(ranges) if (bg is not None and show_fg) else None
    for i, (r, a) in enumerate(zip(ranges, rec.ang)):
        if not 20 < r < 4000:
            continue
        x, y = pt(r, a)
        if fg is not None and fg[i]:
            d.ellipse([x - 2.5, y - 2.5, x + 2.5, y + 2.5], fill=ORANGE)
        else:
            d.ellipse([x - 1.5, y - 1.5, x + 1.5, y + 1.5], fill=CYAN)
    for b in blobs or []:
        a = math.radians(b.angle_deg)
        x, y = pt(b.distance_mm, a)
        rad = max(18, b.width_mm / 2000.0 * m + 8)
        d.ellipse([x - rad, y - rad, x + rad, y + rad], outline=ACC, width=2)
        text(d, (x + rad + 4, y - 10), f"{b.distance_mm / 1000:.2f} m", 14, ACC)
    for tid, x_mm, y_mm, w_mm, dwell, alerted in tracks or []:
        # 光達座標 x 前、y 左 → 畫面
        x, y = cx - y_mm / 1000.0 * m, cy - x_mm / 1000.0 * m
        rad = max(24, w_mm / 2000.0 * m + 10)
        col = RED if alerted else ACC
        d.ellipse([x - rad, y - rad, x + rad, y + rad], outline=col, width=3)
        if not alerted:
            frac = min(1.0, dwell / 30.0)
            d.arc([x - rad - 7, y - rad - 7, x + rad + 7, y + rad + 7], -90, -90 + 360 * frac, fill=GRN, width=5)
        label = f"#{tid}  {'已警報' if alerted else f'{dwell:.0f} / 30 s'}"
        text(d, (x + rad + 10, y - 12), label, 16, col, bold=True)
    # 光達
    d.ellipse([cx - 7, cy - 7, cx + 7, cy + 7], fill=ACC)
    d.line([(cx, cy), (cx, cy - 26)], fill=ACC, width=3)
    d.polygon([(cx, cy - 34), (cx - 6, cy - 24), (cx + 6, cy - 24)], fill=ACC)
    d.rectangle([0, 0, w - 1, h - 1], outline=LINE)
    return img


# ------------------------------------------------------------ 3D 點雲

class Cloud:
    def __init__(self, path, t_start=4.0, t_end=57.0, exclude=(31.8, 36.8), max_r=4000, tmax=62.0):
        self.rec = Recording(path, tkey="pc_t", tmax=tmax)
        cmap = matplotlib.colormaps["turbo"]
        xs, ys, zs, counts = [], [], [], []
        total = 0
        for t, r in zip(self.rec.times, self.rec.rows):
            if t_start <= t <= t_end and not (exclude[0] <= t <= exclude[1]):
                rng = np.asarray(r["ranges"], dtype=float)
                ok = (rng > 0) & (rng < max_r)
                rr = rng[ok] / 1000.0
                x, y = rr * np.cos(self.rec.ang[ok]), rr * np.sin(self.rec.ang[ok])
                z = np.full(len(x), float(np.clip((t - t_start) / (t_end - t_start), 0, 1)))
                xs.append(x[::2]); ys.append(y[::2]); zs.append(z[::2])
                total += len(x[::2])
            counts.append(total)
        self.X = np.concatenate(xs).astype(np.float32)
        self.Y = np.concatenate(ys).astype(np.float32)
        self.Z = np.concatenate(zs).astype(np.float32)
        self.C = (cmap(self.Z)[:, :3] * 255).astype(np.uint8)
        self.counts = counts
        self.t_start, self.t_end = t_start, t_end

    def rel_height(self, t):
        return float(np.clip((t - self.t_start) / (self.t_end - self.t_start), 0, 1))


ZS = 2.4       # 相對高度 1.0 在畫面上的長度（公尺）
PX_PER_M = 88


def project(X, Y, Z, azim, elev=24.0):
    """世界座標（x 前、y 左、z 相對高度）→ 畫面偏移（像素，右、下為正）。"""
    xs, ys = -Y, X
    a, e = math.radians(azim), math.radians(elev)
    xr = xs * math.cos(a) - ys * math.sin(a)
    yr = xs * math.sin(a) + ys * math.cos(a)
    sx = xr * PX_PER_M
    sy = -((Z * ZS) * math.cos(e) + yr * math.sin(e)) * PX_PER_M
    return sx, sy


def draw_cloud(canvas, cloud, n, rect, azim, height_now):
    x0, y0, w, h = rect
    cx, cy = x0 + w / 2, y0 + h * 0.62
    sub = canvas[y0:y0 + h, x0:x0 + w]
    sub[:] = VIEW_BG
    a, e = math.radians(azim), math.radians(24.0)
    X, Y, Z = cloud.X[:n], cloud.Y[:n], cloud.Z[:n]
    xs, ys = -Y, X
    xr = xs * math.cos(a) - ys * math.sin(a)
    yr = xs * math.sin(a) + ys * math.cos(a)
    px = (xr * PX_PER_M + w / 2).astype(np.int32)
    py = (h * 0.62 - ((Z * ZS) * math.cos(e) + (yr - 1.0) * math.sin(e)) * PX_PER_M).astype(np.int32)
    ok = (px >= 0) & (px < w - 1) & (py >= 0) & (py < h - 1)
    px, py, col = px[ok], py[ok], cloud.C[:n][ok]
    for dx, dy in ((0, 0), (1, 0), (0, 1)):
        sub[py + dy, px + dx] = col


def cloud_overlay(d, rect, azim, height_now):
    """3D 框線、升降台、光達位置（畫在點雲上面）。"""
    x0, y0, w, h = rect

    def P(x, y, z):
        sx, sy = project(x, y - 1.0, z, azim)  # 和 draw_cloud 一樣把場景中心往前移 1 m
        return x0 + w / 2 + sx, y0 + h * 0.62 + sy

    corners = [(-3, -1.5), (3, -1.5), (3, 3.5), (-3, 3.5)]
    for i in range(4):
        a, b = corners[i], corners[(i + 1) % 4]
        d.line([P(a[0], a[1], 0), P(b[0], b[1], 0)], fill=(56, 66, 78), width=1)
        d.line([P(a[0], a[1], 1), P(b[0], b[1], 1)], fill=(36, 44, 52), width=1)
        d.line([P(a[0], a[1], 0), P(a[0], a[1], 1)], fill=(36, 44, 52), width=1)
    d.line([P(0, 0, 0), P(0, 0, 1)], fill=ACC, width=3)
    px, py = P(0, 0, height_now)
    d.ellipse([px - 8, py - 8, px + 8, py + 8], fill=ACC, outline=BG)
    text(d, P(0, 0, 1.0), "頂", 16, ACC, bold=True, anchor="ra")
    text(d, P(0, 0, 0.0), "底", 16, ACC, bold=True, anchor="ra")


# ------------------------------------------------------------ 共用版面

def chrome(d, t, sec_idx):
    d.rectangle([0, 0, W, 52], fill=PANEL)
    d.line([(0, 52), (W, 52)], fill=LINE)
    text(d, (24, 26), "VisionGuard 光達視域偵測系統", 22, TXT, bold=True, anchor="lm")
    num, name, _, _ = SECTIONS[sec_idx]
    text(d, (W - 150, 26), f"{num} {name}", 20, ACC, bold=True, anchor="rm")
    text(d, (W - 24, 26), f"{int(t // 60)}:{int(t % 60):02d} / 5:00", 18, DIM, anchor="rm")
    # 總進度條
    d.rectangle([0, 52, W * t / TOTAL_S, 55], fill=ACC)


def caption(d, local_t, sec_idx):
    caps = CAPTIONS.get(sec_idx)
    if not caps:
        return
    for a, b, s in caps:
        if a <= local_t < b:
            d.rectangle([0, 652, W, H], fill=(10, 13, 16))
            text(d, (W / 2, 686), s, 26, TXT, anchor="mm")
            return


def card(d, rect, title, border=LINE):
    x0, y0, x1, y1 = rect
    d.rounded_rectangle(rect, 10, fill=PANEL, outline=border, width=2)
    text(d, (x0 + 16, y0 + 12), title, 18, DIM, bold=True)


# ------------------------------------------------------------ 各段

def section1(d, local_t):
    k = min(1.0, local_t / 2.0)
    text(d, (W / 2, 120), "VisionGuard", int(74 * (0.6 + 0.4 * k)), TXT, bold=True, anchor="mm")
    text(d, (W / 2, 190), "光達視域偵測與停留警報系統", 34, ACC, bold=True, anchor="mm")
    text(d, (W / 2, 235), "嵌入式系統專題・組員：黃炯寧、陳威穎、林慶致", 20, DIM, anchor="mm")

    boxes = [
        (80, 330, "Hokuyo\nURG-04LX", "光達 240°\n10 Hz"),
        (370, 330, "樹莓派 4B", "濾波・背景建模\n停留追蹤"),
        (660, 330, "電腦", "Godot 3D 視覺化\n本機 LLM (Ollama)"),
        (950, 330, "手機", "Telegram\n警報通報"),
    ]
    bw, bh = 250, 120
    for i, (x, y, name, sub) in enumerate(boxes):
        if local_t < 3.0 + i * 2.2:
            continue
        d.rounded_rectangle([x, y, x + bw, y + bh], 12, fill=PANEL, outline=ACC if i == 1 else LINE, width=2)
        text(d, (x + bw / 2, y + 30), name.replace("\n", " "), 24, TXT, bold=True, anchor="mm")
        for j, line in enumerate(sub.split("\n")):
            text(d, (x + bw / 2, y + 66 + j * 26), line, 18, DIM, anchor="mm")
        if i < 3 and local_t > 4.0 + i * 2.2:
            ax = x + bw + 8
            ay = y + bh / 2
            pulse = 0.5 + 0.5 * math.sin(local_t * 5 + i)
            col = tuple(int(c * (0.55 + 0.45 * pulse)) for c in ACC)
            d.line([(ax, ay), (ax + 28, ay)], fill=col, width=4)
            d.polygon([(ax + 38, ay), (ax + 26, ay - 9), (ax + 26, ay + 9)], fill=col)
    # 升降台
    if local_t > 12.0:
        y = 520
        items = [(80, "電腦 (lift_bridge)"), (370, "Arduino Uno"), (660, "L298N 驅動板"), (950, "升降台馬達\n光達上下移動")]
        for i, (x, name) in enumerate(items):
            d.rounded_rectangle([x, y, x + bw, y + 80], 12, fill=PANEL, outline=LINE, width=2)
            for j, line in enumerate(name.split("\n")):
                text(d, (x + bw / 2, y + (40 if "\n" not in name else 26 + j * 28)), line, 20 if j == 0 else 17,
                     TXT if j == 0 else DIM, bold=(j == 0), anchor="mm")
            if i < 3:
                ax = x + bw + 8
                d.line([(ax, y + 40), (ax + 28, y + 40)], fill=(120, 130, 142), width=3)
                d.polygon([(ax + 38, y + 40), (ax + 26, y + 32), (ax + 26, y + 48)], fill=(120, 130, 142))
        text(d, (W / 2, 495), "升降台掃描：由電腦經 Arduino 控制馬達，光達邊升降邊掃出 3D 點雲", 18, DIM, anchor="mm")


class Section2:
    def __init__(self, bg):
        self.rec = Recording(REC / "lift_topdown_20261215.jsonl", tkey="ts", tmin=130.0, tmax=178.0)
        self.bg = bg
        self.frames = json.loads((HERE / "background.json").read_text(encoding="utf-8")).get("frames") or 100

    def draw(self, img, d, local_t):
        i, row = self.rec.at(local_t)
        alpha = 0.0 if local_t < 15 else min(1.0, (local_t - 15) / 4.0)
        show_fg = local_t >= 32
        blobs = self.bg.detect(row["ranges"]) if local_t >= 32 else None
        view = scan_view((760, 580), self.rec, row["ranges"], self.bg, alpha, show_fg, blobs)
        img.paste(view, (20, 66))
        # 右側說明
        card(d, (800, 66, 1260, 246), "① 原始掃描")
        text(d, (816, 100), "每秒約 10 圈", 22, TXT, bold=True)
        text(d, (816, 134), "240° 範圍，682 個距離點", 18, DIM)
        text(d, (816, 162), f"目前：第 {i + 1} 圈，{len(row['ranges'])} 點", 18, DIM)
        card(d, (800, 258, 1260, 438), "② 背景建模", ACC if 15 <= local_t < 32 else LINE)
        if local_t < 15:
            text(d, (816, 296), "尚未開始", 20, DIM)
        else:
            learned = min(self.frames, int(self.frames * min(1.0, (local_t - 15) / 14.0)))
            text(d, (816, 292), f"已學習 {learned} / {self.frames} 圈", 22, TXT, bold=True)
            d.rounded_rectangle([816, 332, 1244, 350], 8, outline=LINE, fill=(18, 22, 27))
            d.rounded_rectangle([816, 332, 816 + 428 * learned / self.frames, 350], 8, fill=ACC)
            text(d, (816, 366), "灰點 = 記住的背景（牆、家具）", 18, DIM)
            text(d, (816, 394), "取每個角度的中位數距離", 18, DIM)
        card(d, (800, 450, 1260, 636), "③ 前景偵測", ACC if local_t >= 32 else LINE)
        if local_t < 32:
            text(d, (816, 488), "等背景建好後開始", 20, DIM)
        else:
            blobs_n = len(blobs)
            text(d, (816, 484), f"偵測到 {blobs_n} 個物體", 24, TXT, bold=True)
            text(d, (816, 524), "橘點 = 比背景更近", 18, ORANGE)
            text(d, (816, 552), "黃圈 = 相連的點合成一個物體", 18, ACC)
            text(d, (816, 580), "標示與光達的距離", 18, DIM)


class Section3:
    def __init__(self, bg):
        self.rec = Recording(REC / "lift_topdown_20261215.jsonl", tkey="ts", tmax=133.0)
        self.bg = bg
        self.msgs = json.loads((REC / "demo_video_alerts.json").read_text(encoding="utf-8"))
        tr = DwellTracker()
        self.snap = []     # 每圈的 tracks
        self.events = []   # (相對時間, kind)
        for row, t in zip(self.rec.rows, self.rec.times):
            for e in tr.update(row["ts"], bg.detect(row["ranges"])):
                self.events.append((t, e.kind))
            self.snap.append([(tk.id, tk.obs.x_mm, tk.obs.y_mm, tk.obs.width_mm, tk.dwell(row["ts"]), tk.alerted)
                              for tk in tr.tracks])
        self.alert_t = next(t for t, k in self.events if k == "alert")
        self.clear_t = next((t for t, k in self.events if k == "cleared"), None)
        self.msg_alert = next(m for m in self.msgs["messages"] if m["kind"] == "alert")
        self.msg_clear = next((m for m in self.msgs["messages"] if m["kind"] == "cleared"), None)

    def draw(self, img, d, local_t):
        i, row = self.rec.at(local_t)
        tracks = [t for t in self.snap[i] if t[5] or t[4] >= 3.0]  # 不到 3 秒的短暫物體不畫，畫面才不亂
        view = scan_view((760, 580), self.rec, row["ranges"], self.bg, 0.55, True, None, tracks)
        vd = ImageDraw.Draw(view)
        since = local_t - self.alert_t
        if 0 <= since < 6.0 and int(since * 3) % 2 == 0:
            vd.rounded_rectangle([140, 14, 620, 64], 10, fill=(150, 30, 20), outline=RED, width=3)
            text(vd, (380, 39), "停留警報：物體已停留 30 秒", 26, (255, 255, 255), bold=True, anchor="mm")
        img.paste(view, (20, 66))

        # 追蹤狀態
        card(d, (800, 66, 1260, 226), "追蹤狀態")
        if not tracks:
            text(d, (816, 110), "場景淨空，沒有靜止物體", 20, DIM)
        for k, (tid, x, y, w_mm, dwell, alerted) in enumerate(tracks[:2]):
            ang = math.degrees(math.atan2(y, x))
            dist = math.hypot(x, y) / 1000
            yy = 100 + k * 58
            text(d, (816, yy), f"物體 #{tid}   {dist:.2f} m @ {ang:+.0f}°", 20, TXT, bold=True)
            frac = min(1.0, dwell / 30.0)
            d.rounded_rectangle([816, yy + 32, 1100, yy + 46], 6, outline=LINE, fill=(18, 22, 27))
            d.rounded_rectangle([816, yy + 32, 816 + 284 * frac, yy + 46], 6, fill=RED if alerted else GRN)
            text(d, (1112, yy + 28), "已警報" if alerted else f"{dwell:.0f} / 30 秒", 18, RED if alerted else DIM, bold=alerted)

        # 通報（Telegram 樣式）
        card(d, (800, 238, 1260, 538), "通報（推到手機 Telegram）")
        y = 274
        if local_t < self.alert_t:
            text(d, (816, 300), "等待警報…", 20, DIM)
        else:
            y = self._notice(d, y, self.msg_alert, RED, "停留警報", local_t - self.alert_t)
        if self.clear_t is not None and local_t >= self.clear_t and self.msg_clear:
            self._notice(d, y + 10, self.msg_clear, GRN, "警報解除", local_t - self.clear_t)

        # 時間軸
        card(d, (800, 550, 1260, 636), "時間軸")
        x0, x1 = 820, 1240
        d.line([(x0, 604), (x1, 604)], fill=LINE, width=4)
        dur = self.rec.times[-1]
        for t, kind in self.events:
            x = x0 + (x1 - x0) * t / dur
            col = RED if kind == "alert" else GRN
            d.ellipse([x - 7, 597, x + 7, 611], fill=col)
            text(d, (x, 584), "警報" if kind == "alert" else "解除", 14, col, anchor="mm")
        px = x0 + (x1 - x0) * min(1.0, local_t / dur)
        d.polygon([(px, 616), (px - 7, 628), (px + 7, 628)], fill=ACC)

    def _notice(self, d, y, msg, col, head, age):
        lines = wrap(msg["text"].removeprefix("【警報】").removeprefix("【解除】"), 19, 410)
        h = 62 + 26 * len(lines) + (22 if msg["source"] == "llm" else 0)
        d.rounded_rectangle([814, y, 1246, y + h], 10, fill=(30, 36, 43), outline=col, width=2)
        d.ellipse([826, y + 10, 846, y + 30], fill=col)
        if col == RED:
            text(d, (836, y + 20), "!", 14, (255, 255, 255), bold=True, anchor="mm")
        else:
            d.line([(830, y + 20), (835, y + 25), (843, y + 15)], fill=(255, 255, 255), width=3)
        text(d, (856, y + 8), f"VisionGuard {head}", 18, col, bold=True)
        text(d, (1236, y + 10), msg["time"], 16, DIM, anchor="ra")
        for k, line in enumerate(lines):
            text(d, (830, y + 42 + 26 * k), line, 19, TXT)
        if msg["source"] == "llm":
            text(d, (830, y + 46 + 26 * len(lines)), f"本機 LLM {msg['model']}・{msg['latency_s']:.1f} 秒產生", 14, DIM)
        return y + h


class SectionPhone:
    """真實手機 Telegram 截圖：左側緩慢捲動，右側逐項說明。"""

    SHOT = REC / "telegram_alerts_20261215.png"
    VIEW = (40, 66, 600, 580)   # 手機畫面框 x, y, w, h

    def __init__(self):
        im = Image.open(self.SHOT).convert("RGB")
        im = im.crop((0, 482, im.width, 2422))          # 去掉狀態列與輸入列，只留訊息區
        w = self.VIEW[2]
        self.img = im.resize((w, round(im.height * w / im.width)), Image.LANCZOS)
        self.scroll_max = self.img.height - self.VIEW[3]

    def draw(self, img, d, local_t):
        x0, y0, w, h = self.VIEW
        # 先停 1.5 秒，再用 ease-in-out 捲到最底，最後停 1.5 秒
        k = min(1.0, max(0.0, (local_t - 1.5) / 11.5))
        k = k * k * (3 - 2 * k)
        off = int(self.scroll_max * k)
        img.paste(self.img.crop((0, off, w, off + h)), (x0, y0))
        d.rounded_rectangle([x0 - 2, y0 - 2, x0 + w + 1, y0 + h + 1], 6, outline=ACC, width=2)

        items = [
            (RED, "停留警報", "物體靜止滿 30 秒即推送：方位、與光達的距離、物體大小、停留秒數與處理建議"),
            (ORANGE, "重複警報", "同一地點重複警報時，加註累計次數（如第 4、5 次）"),
            (GRN, "警報解除", "物體離開後推送「已離開，總共停留 N 秒」，使用固定句型"),
            (CYAN, "本機 LLM", "警報內容由本機 qwen2.5:7b 產生，訊息最後一行會標註來源"),
        ]
        text(d, (680, 78), "實機測試通報畫面（12/15 iPhone Telegram）", 22, TXT, bold=True)
        y = 122
        for k2, (col, head, body) in enumerate(items):
            if local_t < 1.0 + k2 * 2.0:
                continue
            lines = wrap(body, 19, 520)
            hh = 50 + 26 * len(lines) + 8
            d.rounded_rectangle([680, y, 1260, y + hh], 10, fill=PANEL, outline=LINE, width=2)
            d.ellipse([696, y + 14, 716, y + 34], fill=col)
            text(d, (728, y + 12), head, 21, col, bold=True)
            for j, line in enumerate(lines):
                text(d, (698, y + 46 + 26 * j), line, 19, TXT)
            y += hh + 12


class Section4:
    def __init__(self):
        self.cloud = Cloud(REC / "lift_20261110.jsonl")
        self.speed = 1.5
        self.play_s = self.cloud.rec.times[-1] / self.speed

    def draw(self, img, d, canvas, local_t):
        data_t = min(local_t * self.speed, self.cloud.rec.times[-1])
        i, row = self.cloud.rec.at(data_t)
        n = self.cloud.counts[i]
        azim = -60 + (12.0 * local_t if local_t < self.play_s else 12.0 * self.play_s + 360 * (local_t - self.play_s) / (60 - self.play_s))
        rect = (500, 66, 760, 580)
        draw_cloud(canvas, self.cloud, n, rect, azim, 0)
        img.paste(Image.fromarray(canvas[66:66 + 580, 500:500 + 760]), (500, 66))
        d = ImageDraw.Draw(img)
        z = self.cloud.rel_height(data_t)
        cloud_overlay(d, rect, azim, z)
        view = scan_view((460, 580), self.cloud.rec, row["ranges"], None, 0, False, None, None)
        img.paste(view, (20, 66))
        d.rounded_rectangle([20, 66, 480, 110], 8, fill=(10, 13, 16))
        text(d, (34, 88), f"當下掃描（俯視）  資料時間 {data_t:4.1f} s", 18, TXT, anchor="lm")
        d.rounded_rectangle([510, 76, 1030, 150], 8, fill=(10, 13, 16))
        text(d, (524, 84), f"累積 3D 點雲  {n:,} 點", 20, TXT, bold=True)
        text(d, (524, 114), f"相對高度 {z * 100:3.0f} %（依時間換算）", 18, DIM)
        d.rounded_rectangle([1238, 110, 1252, 560], 6, outline=LINE, fill=(18, 22, 27))
        d.rounded_rectangle([1238, 560 - 450 * z, 1252, 560], 6, fill=ACC)
        text(d, (1245, 96), "高", 14, DIM, anchor="mm")
        text(d, (1245, 574), "低", 14, DIM, anchor="mm")


def section5(d, local_t):
    text(d, (W / 2, 110), "成果", 44, ACC, bold=True, anchor="mm")
    items = [
        ("掃描", "光達串流 9.8 Hz，樹莓派開機自動啟動、斷線自動重連"),
        ("濾波", "時間中位數濾波 3 圈：逐圈變化減少 55%、閃爍率減少 64%"),
        ("警報", "停留 30 秒警報、走開自動解除、走動不觸發；淨空背景 0 誤報"),
        ("通報", "本機 LLM 產生繁體中文通報，約 0.7～1.1 秒；LLM 離線自動改固定句型"),
        ("3D 掃描", "升降台載光達上下，累積點雲；由上往下掃的新流程開發中"),
    ]
    for k, (head, body) in enumerate(items):
        if local_t < 1.0 + k * 1.6:
            continue
        y = 180 + k * 88
        d.rounded_rectangle([110, y, 1170, y + 72], 12, fill=PANEL, outline=LINE, width=2)
        text(d, (140, y + 36), head, 24, ACC, bold=True, anchor="lm")
        text(d, (290, y + 36), body, 22, TXT, anchor="lm")
    if local_t > 12:
        text(d, (W / 2, 640), "謝謝觀看", 30, TXT, bold=True, anchor="mm")


# ------------------------------------------------------------ 主流程

def build():
    bg = BackgroundModel.load(HERE / "background.json")
    print("載入資料…", flush=True)
    s2, s3, s4, sp = Section2(bg), Section3(bg), Section4(), SectionPhone()
    print(f"警報時間 {s3.alert_t:.1f}s，解除 {s3.clear_t}", flush=True)
    return s2, s3, s4, sp


def render_frame(f, secs):
    s2, s3, s4, sp = secs
    t = f / FPS
    idx = next(i for i, (_, _, a, b) in enumerate(SECTIONS) if a <= t < b) if t < TOTAL_S else len(SECTIONS) - 1
    local = t - SECTIONS[idx][2]
    canvas = np.empty((H, W, 3), dtype=np.uint8)
    canvas[:] = BG
    img = Image.fromarray(canvas)
    d = ImageDraw.Draw(img)
    if idx == 0:
        section1(d, local)
    elif idx == 1:
        s2.draw(img, d, local)
    elif idx == 2:
        s3.draw(img, d, local)
    elif idx == 3:
        sp.draw(img, d, local)
    elif idx == 4:
        s4.draw(img, d, canvas, local)
    else:
        section5(d, local)
    d = ImageDraw.Draw(img)
    chrome(d, t, idx)
    caption(d, local, idx)
    if local < 0.5 and idx > 0:   # 段落開頭淡入
        img = Image.blend(Image.new("RGB", (W, H), BG), img, max(0.0, local / 0.5))
    return img


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out", nargs="?", default="demo_5min.mp4")
    ap.add_argument("--preview", nargs="*", type=float, help="只輸出這些秒數的畫面（PNG，存在輸出檔旁）")
    args = ap.parse_args()
    secs = build()
    if args.preview:
        for t in args.preview:
            p = Path(args.out).with_name(f"preview_{int(t):03d}.png")
            render_frame(int(t * FPS), secs).save(p)
            print("存", p, flush=True)
        return
    import imageio_ffmpeg
    writer = imageio_ffmpeg.write_frames(args.out, (W, H), fps=FPS, quality=8, macro_block_size=8)
    writer.send(None)
    n = TOTAL_S * FPS
    t0 = time.time()
    for f in range(n):
        writer.send(np.ascontiguousarray(np.asarray(render_frame(f, secs))))
        if f % 150 == 0:
            print(f"{f}/{n}  {time.time() - t0:.0f}s", flush=True)
    writer.close()
    print("完成", args.out, flush=True)


if __name__ == "__main__":
    sys.exit(main())
