# VisionGuard 視域偵測系統｜技術手冊

嵌入式系統課程專題。組員：黃炯寧、陳威穎、林慶致。

以 Hokuyo URG-04LX-UG01 光達量測環境距離，經 TCP 串流到 Godot，讓真實障礙物即時改變虛擬可視範圍；
並延伸出停留警報、本機 LLM 通報（Telegram）與升降台 3D 點雲。

## 1. 系統架構

```
Hokuyo 光達 --USB--> 樹莓派 4B                          電腦
                     lidar_server.py  --TCP 5005-->  Godot（2D 視野遮蔽／3D 點雲）
                     濾波 + 停留追蹤                    │ TCP 5006
                        │                              └─> lift_bridge.py --USB--> Arduino Uno --> L298N --> 升降台馬達
                        └─> notifier.py --> Ollama（qwen2.5:7b，在電腦）--> Telegram
```

## 2. 硬體與接線

| 元件 | 用途 |
|---|---|
| 樹莓派 4B + microSD + 5V/3A 電源 | 讀取光達、串流、通報 |
| Hokuyo URG-04LX-UG01 | 240°、682 點／圈、約 10 Hz、20–5600 mm |
| Arduino Uno + L298N + 12V 變壓器 | 控制升降台馬達 |
| 電腦 | 執行 Godot 與 Ollama |

| Arduino Uno | L298N | 備註 |
|---|---|---|
| D10 | ENA | 拔掉 ENA、ENB 跳帽 |
| D8 | IN1 | 往下 |
| D9 | IN2 | 往上 |
| D5 | ENB | |
| D7 | IN3 | 往下 |
| D6 | IN4 | 往上 |
| GND | GND | 一定要共地 |

12V 只接 L298N，L298N 的 5V 腳不要接 Arduino。升降台沒有感測器，操作時手要放在 12V 插頭旁。

## 3. 安裝

| 位置 | 需要 |
|---|---|
| 樹莓派 | Raspberry Pi OS、`sudo apt install -y python3-serial` |
| 電腦 | Godot 4.7、Python 3、`pip install pyserial`、Ollama（`ollama pull qwen2.5:7b`） |
| Arduino | Arduino IDE 上傳 `arduino/lift_controller/lift_controller.ino` |

下列指令的 `pi_user@651d.local` 請換成自己的樹莓派帳號與主機名稱。

## 4. 執行步驟

1. 把 `pi/` 複製到樹莓派並啟動伺服器：
   ```bash
   scp -r pi pi_user@651d.local:~/visionguard
   python3 ~/visionguard/lidar_server.py --real
   ```
2. 電腦開 Godot（PowerShell，`godot` 換成 Godot 執行檔路徑）：
   ```powershell
   godot --path godot -- --tcp --host=651d.local
   ```
3. 停留警報：清空場景後錄背景，再傳到樹莓派。光達一移動就要重錄。
   ```powershell
   cd pi
   python background.py learn --host 651d.local --frames 50 -o background.json
   scp background.json pi_user@651d.local:~/visionguard/
   ```
4. LLM 通報：`python notifier.py`（在 `pi/` 內執行）。Telegram 設定寫在樹莓派的 `telegram.env`
   （`TELEGRAM_TOKEN=`、`TELEGRAM_CHAT_ID=`），不要上傳到版本庫。
5. 升降台 3D 掃描：雙擊 `start_3d_scan_topdown.bat`（先修改裡面的 `GODOT` 路徑與 `HOST`）。

沒有硬體時：`python pi/lidar_server.py`（假資料）、`python tools/lift_bridge.py --fake`（假升降台）。

## 5. 程式說明

| 檔案 | 功能 |
|---|---|
| `pi/hokuyo_lidar.py` | 光達驅動（SCIP 2.0），拔插後自動重連 |
| `pi/scan_filter.py` | 3 圈時間中位數濾波 |
| `pi/lidar_server.py` | TCP 伺服器，每圈送一行 JSON |
| `pi/background.py` | 背景建模，找出新出現的物體 |
| `pi/tracker.py` | 停留追蹤，靜止 30 秒發警報 |
| `pi/notifier.py` | LLM 繁體中文通報與 Telegram 推播 |
| `pi/fake_lidar.py`、`pi/layout.json` | 假光達與模擬場景 |
| `pi/lift.py` | 升降台的樹莓派 GPIO 版（備用，實機用的是 Arduino 版） |
| `tools/lift_bridge.py` | Godot 與 Arduino 之間的橋接 |
| `tools/record_lidar.py` | 錄製光達資料 |
| `godot/scripts/vision_renderer.gd` | 視野遮蔽繪製 |
| `godot/scripts/track_renderer.gd` | 停留倒數與警報畫面 |
| `godot/scripts/scan_flow.gd`、`scan_cloud_3d.gd` | 升降掃描流程與 3D 點雲 |
| `arduino/lift_controller/lift_controller.ino` | 升降台韌體（序列埠 115200） |

各資料夾內的 `README.md` 有更詳細的參數說明。

### 資料格式

```json
{"ts": 1729400000.1, "angle_min": -119.88, "angle_step": 0.3515625, "ranges": [1234, 1240, 0]}
```
角度單位為度（逆時針為正），距離單位 mm，0 代表無效。

### 主要演算法

- **濾波**：連續 3 圈取中位數，實測逐圈變化 −55%、閃爍率 −64%。
- **背景建模**：每個角度取中位數距離；比背景近 `max(150 mm, 3%)` 才算前景。
- **停留追蹤**：物體在半徑 500 mm 內靜止滿 30 秒發警報，離開後解除。
- **3D 點雲**：依升降台運轉秒數換算高度（開迴路估算），逐圈堆疊。

## 6. 測試

```powershell
cd pi
python -m unittest test_lift test_notifier test_tracker test_background test_lidar_server test_scan_filter test_hokuyo_lidar
```
```powershell
cd tools
python -m unittest test_lift_bridge
```
```powershell
godot --headless --path godot --script tests/run_tests.gd
```

實機測試步驟與紀錄表見 `pi/HARDWARE_TEST.md`。

## 7. 常見問題

| 問題 | 解法 |
|---|---|
| 一直收到假警報 | 光達被移動過，重錄背景 |
| 拔插光達後沒資料 | 裝置名稱可能變成 `/dev/ttyACM1`，重插 USB |
| 升降台往上不動 | 先檢查供電與往上力道（`p 100`） |
| 矮的物體偵測不到 | 2D 光達只掃一個水平面，物體要高過掃描面 |

![有人場景掃描](docs/images/2026-12-01_有人場景掃描.png)
