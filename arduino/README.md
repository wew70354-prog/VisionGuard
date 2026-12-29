# 升降台控制（Arduino Uno + L298N）

`lift_controller/lift_controller.ino`：電腦經 USB 序列埠下指令控制升降台上下。2026-12-15 改用 Uno（COM5）。
樹莓派版是 `pi/lift.py`，兩者擇一接到 L298N，不要同時接。

## 接線

| Uno | L298N | 備註 |
|---|---|---|
| D10 | ENA | **拔掉 ENA、ENB 跳帽**；建議 ENA／ENB 加 10 kΩ 下拉到 GND，Uno 重開機時馬達不會亂動 |
| D8 | IN1 | 往下 |
| D9 | IN2 | 往上 |
| D5 | ENB | |
| D7 | IN3 | 往下 |
| D6 | IN4 | 往上 |
| GND | GND | **一定要共地** |

A、B 兩路同方向同時動，馬達接 OUT1/OUT2 或 OUT3/OUT4 都可以；電流不夠時可把 OUT1 與 OUT3、OUT2 與 OUT4 並聯。

| 另外 | |
|---|---|
| `p 10-100` | 往上力道百分比（預設 60，重開機回預設） |

12V 變壓器接 L298N 的 12V / GND，OUT1 / OUT2 接馬達。L298N 的 5V 腳不要接 Uno（Uno 用 USB 供電）。

## 指令（115200 baud，換行選 Newline）

| 指令 | 動作 |
|---|---|
| `u 1` | 往上 1 秒 |
| `d 1` | 往下 1 秒（通電 0.1 秒、停 0.4 秒，放慢下降） |
| `t` | 一鍵升到頂（往上 5 秒 = 實測 4.5 秒 + 0.5 秒餘裕） |
| `b` | 一鍵降到底（往下 10 秒 = 實測 9.5 秒 + 0.5 秒餘裕） |
| `s` | 立刻停 |

單次最多：往上 6 秒、往下 11 秒。實測全程：從下到頂 `u 4.5`、從上到底 `d 9.5`（往下分段放慢所以比較久）。運轉中收到新的 u/d 會回 `BUSY`，要先停。

## 開啟序列埠（PowerShell）

```powershell
& "$env:LOCALAPPDATA\Programs\Arduino IDE\resources\app\lib\backend\resources\arduino-cli.exe" monitor -p COM5 -c baudrate=115200
```

## 上傳

Arduino IDE：Board 選 **Arduino Uno**、Port **COM5**。上傳前要先關掉佔用 COM5 的序列埠視窗。

原本板子裡的韌體備份在 `uno_flash_backup_20261215.hex`。

## 往上速度 `w`（2026-12-15）
- `w 50`：往上速度改成 50%（25–100，預設 100＝連續全速；重開機回預設）。低於 100 時馬達仍用 `p` 設的力道，但改成「通電一下、停一下」（週期 0.2 秒），不會推不動，只是變慢。
- `t` 的秒數會依 `w` 自動放大（全速 4.5 秒 ÷ 速度 + 0.5 秒餘裕；`w 50` 約 9.5 秒）。`u` 單次上限提高到 20 秒。
- 橋接用 `--up-speed 50` 在 Uno 開機後自動設定；Godot 用 `--up-full=9.0` 指定這個速度下的全程秒數（需實測校正，放在 `start_3d_scan.bat` 的 `UPFULL`）。
