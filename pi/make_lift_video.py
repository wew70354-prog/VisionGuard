"""把升降掃描錄影（JSON Lines）做成影片：左邊是當下的 2D 掃描，右邊是累積的 3D 點雲。
高度還不知道實際數值，先用時間換算成「相對高度 0–100%」。"""
import json
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import imageio_ffmpeg

SRC, OUT = sys.argv[1], sys.argv[2]
T_START, T_END = 4.0, 57.0          # 升降期間（秒，由輪廓變化判斷）
EXCLUDE = (31.8, 36.8)              # 疑似被碰到／有人經過，3D 不疊入
MAX_R = 4000                        # 只畫 4 m 內
FPS = 15

plt.rcParams["font.family"] = ["Microsoft JhengHei", "sans-serif"]
plt.rcParams["axes.unicode_minus"] = False

rows = [json.loads(l) for l in open(SRC, encoding="utf-8") if l.strip()]
t0 = rows[0]["pc_t"]
rows = [r for r in rows if r["pc_t"] - t0 <= 62.0]
a0, st = rows[0]["angle_min"], rows[0]["angle_step"]
ang = np.radians(a0 + st * np.arange(len(rows[0]["ranges"])))


def xy(ranges):
    r = np.asarray(ranges, dtype=float)
    ok = (r > 0) & (r < MAX_R)
    r = r[ok] / 1000.0
    return r * np.cos(ang[ok]), r * np.sin(ang[ok])  # x 前方、y 左方（公尺）


def rel_h(t):
    return float(np.clip((t - T_START) / (T_END - T_START), 0, 1))


cloud = []  # (x, y, z)
fig = plt.figure(figsize=(12.8, 7.2), dpi=100, facecolor="#101418")
ax2 = fig.add_axes([0.03, 0.08, 0.42, 0.82], facecolor="#101418")
ax3 = fig.add_axes([0.47, 0.02, 0.52, 0.92], projection="3d", facecolor="#101418")
cmap = plt.get_cmap("turbo")

writer = imageio_ffmpeg.write_frames(OUT, (1280, 720), fps=FPS, quality=8, macro_block_size=8)
writer.send(None)


def draw(r, t, azim):
    ax2.cla(); ax3.cla()
    # ---- 左：2D 俯視（前方朝上） ----
    x, y = xy(r["ranges"])
    moving = T_START <= t <= T_END
    excluded = EXCLUDE[0] <= t <= EXCLUDE[1]
    color = "#ff5a3c" if not excluded else "#888888"
    ax2.scatter(-y, x, s=3, c=color, linewidths=0)
    ax2.plot([0], [0], marker="o", ms=9, color="#ffc531")
    ax2.annotate("", xy=(0, 0.35), xytext=(0, 0), arrowprops=dict(arrowstyle="->", color="#ffc531", lw=2))
    ax2.set_xlim(-4, 4); ax2.set_ylim(-2.5, 4); ax2.set_aspect("equal")
    ax2.grid(color="#2a3038", lw=0.6); ax2.tick_params(colors="#8a95a3", labelsize=8)
    for s in ax2.spines.values(): s.set_color("#2a3038")
    state = "升降中" if moving else ("尚未開始" if t < T_START else "已到頂")
    if excluded: state += "（異常，不疊入）"
    ax2.set_title(f"當下掃描（俯視，1 格 = 1 m）  t = {t:5.1f} s  ・  {state}", color="#e6e9ee", fontsize=12, loc="left")
    # ---- 右：累積 3D 點雲 ----
    if cloud:
        c = np.array(cloud)
        ax3.scatter(-c[:, 1], c[:, 0], c[:, 2], s=0.6, c=cmap(c[:, 2]), linewidths=0, depthshade=False)
    ax3.set_xlim(-4, 4); ax3.set_ylim(-2.5, 4); ax3.set_zlim(0, 1)
    ax3.set_box_aspect((8, 6.5, 3))
    ax3.view_init(elev=24, azim=azim)
    ax3.set_xlabel("左右 (m)", color="#8a95a3"); ax3.set_ylabel("前方 (m)", color="#8a95a3"); ax3.set_zlabel("相對高度", color="#8a95a3")
    ax3.tick_params(colors="#8a95a3", labelsize=7)
    for pane in (ax3.xaxis.pane, ax3.yaxis.pane, ax3.zaxis.pane):
        pane.set_facecolor("#161b21"); pane.set_edgecolor("#2a3038")
    ax3.set_title(f"累積 3D 點雲（高度依時間換算）  {len(cloud):,} 點", color="#e6e9ee", fontsize=12)
    fig.text(0.5, 0.015, "VisionGuard・Hokuyo URG-04LX 升降掃描（高度為相對值，光達轉向尚未校正）",
             ha="center", color="#6b7682", fontsize=9)
    fig.canvas.draw()
    img = np.asarray(fig.canvas.buffer_rgba())[:, :, :3]
    writer.send(np.ascontiguousarray(img))
    fig.texts.clear()


for i, r in enumerate(rows):
    t = r["pc_t"] - t0
    if T_START <= t <= T_END and not (EXCLUDE[0] <= t <= EXCLUDE[1]):
        x, y = xy(r["ranges"])
        z = rel_h(t)
        for k in range(0, len(x), 2):
            cloud.append((x[k], y[k], z))
    if i % 2 == 0:  # 10 Hz 資料每 2 圈出一格，15 fps → 約 3 倍速
        draw(r, t, azim=-60 + 0.25 * (i // 2))

# 結尾：完整點雲轉一圈
last = rows[-1]
for k in range(120):
    draw(last, last["pc_t"] - t0, azim=-60 + 0.25 * (len(rows) // 2) + 3 * k)

writer.close()
print("done", OUT, "points", len(cloud))
