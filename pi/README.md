# VisionGuard 樹莓派端

假資料模式只用 Python 標準函式庫（Python 3.8 以上）；接實機需要 pyserial
（樹莓派 `sudo apt install -y python3-serial`）。

```
python lidar_server.py                    # 假資料，監聽 0.0.0.0:5005，10 Hz
python lidar_server.py --height 0.75      # 模擬光達架在 75 cm（會掃到桌面）
python lidar_server.py --hz 5 --no-noise  # 其他參數見 --help
python3 lidar_server.py --real            # 接 Hokuyo 實機（預設 /dev/ttyACM0，Windows 加 --device COM3）
python3 hokuyo_lidar.py                   # 只測光達本身：印出型號、參數與即時距離
python3 lidar_server.py --real --filter 1 # 關閉濾波，送原始資料（預設 --filter 3）
python noise_report.py raw.jsonl --record --count 100   # 錄資料並比較濾波前後雜訊
```

- `fake_lidar.py`：假光達，讀 `layout.json` 做 raycast，產生 URG-04LX 格式（683 點、mm）。
  只有跨過架設高度的零件會被掃到（架 30 cm 只會掃到桌腳、椅腳）。
- `hokuyo_lidar.py`：實機驅動（SCIP 2.0），介面同 `FakeLidar`；角度與點數由光達回報（UG01 為 682 點）。
- `scan_filter.py`：時間中位數濾波（預設 3 圈，約多 100 ms 延遲），濾掉單圈跳動與掉點。
- `noise_report.py`：錄製並計算雜訊指標（距離標準差、逐圈變化、閃爍率），`recordings/` 放錄好的資料。
- `measure.py`：測試用量測工具（在電腦上跑，讀 server 串流），報告指定方向距離與最近物體位置。
- `layout.json`：場景配置，由 Godot 執行時自動匯出，不要手動改。
- `lidar_server.py`：TCP 伺服器，每筆掃描送一行 JSON，可同時接多個 client；實機讀取失敗會自動重連。
- `background.py`：背景建模，場景淨空時 `learn` 錄基準，`check` 列出比基準近的新物體（blob）。
- `tracker.py`：停留追蹤，接在背景建模後面。物體在半徑 500 mm 內靜止 30 秒發 `[警報]`，離開或消失超過 2 秒發 `[解除]`；
  路過的人會一直移動，計時會重來，不觸發。時間用每圈的 `ts`，重播錄影和即時串流結果一致。
  ```
  python tracker.py --bg background.json --host 651d.local -v        # 即時串流，每秒列出倒數
  python tracker.py --bg background.json --file recordings/x.jsonl   # 重播錄影
  python tracker.py --bg background.json --json > events.jsonl       # 事件存成 JSON Lines（給 LLM 通報用）
  python tracker.py --dwell 10 --radius 300 ...                      # 調整秒數與半徑，其他見 --help
  ```
- **伺服器內建停留追蹤**：工作目錄有 `background.json`（`--bg` 可改）就自動開啟，每筆掃描多 `tracks`／`dwell_limit`／`events`
  欄位給 Godot 畫圈與警報；`--dwell 30` 改警報秒數。**光達被移動或轉動後背景就失效**，要清場重錄並傳到樹莓派，
  伺服器 2 秒內自動重新載入，不用重啟服務：
  ```powershell
  python background.py learn --host 651d.local --frames 50 -o background.json
  scp background.json pi_user@651d.local:~/visionguard/
  ```
- `notifier.py`：**LLM 語意通報**（在電腦上跑，需 Ollama 與 `qwen2.5:7b`）。訂閱伺服器串流，有新的警報／解除就把
  時間、時段、方位、距離、大小、停留秒數、區域、同地點第幾次交給本機 LLM，產生繁體中文通報，印在終端機並附加到
  `notifications.jsonl`。LLM 連不上、逾時、寫出簡體字、空白或超過 120 字，就改用固定句型（標 `template`），通報不會漏。
  剛連上時串流帶的舊事件不重報。
  ```powershell
  $env:PYTHONIOENCODING = "utf-8"
  python notifier.py                                  # 即時，連 651d.local:5005
  python notifier.py --zones zones.example.json       # 方位對應到區域名稱（自己複製一份改成展示場地）
  python tracker.py --bg background.json --file recordings/x.jsonl --json | python notifier.py --events -   # 重播錄影
  ```
  **樹莓派上獨立執行＋Telegram**：systemd 服務 `visionguard-notifier`（`visionguard-notifier.service`），開機自動跑，
  讀本機 5005 串流、LLM 用電腦 `http://hong.local:11434`（電腦 Ollama 要設 `OLLAMA_HOST=0.0.0.0`），推到 `telegram.env` 裡的聊天。
  電腦沒開：先 2 秒探測，連不上就直接用固定句型，60 秒內不再試，所以通報不會延遲。
  `telegram.env`（權限 600，只放樹莓派，不進專案資料夾）：`TELEGRAM_TOKEN=...`、`TELEGRAM_CHAT_ID=id1,id2`（多個用逗號）。
  ```
  journalctl -u visionguard-notifier -f        # 看即時通報與錯誤
  ```
- `lift.py`：**升降台簡易控制**（樹莓派 GPIO → L298N → 升降台 12V 馬達）。2026-12-15 重寫：`u 秒數` 往上、
  `d 秒數` 往下、`q` 結束，單次最多 5 秒；往下用「通電 0.1 秒、停 0.4 秒」放慢（尚未實機驗證）；
  `Ctrl+C`／SSH 斷線立刻停。沒有撥桿、限位開關、速度百分比、`SCAN`（舊版在樹莓派 `~/visionguard/old-20261215/`）。
  接線（BCM／實體腳位）：

  | 樹莓派 | 接到 | 備註 |
  |---|---|---|
  | GPIO12（32） | L298N ENA | **拔掉 ENA 跳帽**；PWM 1 kHz |
  | GPIO23（16） | L298N IN1 | 往下 |
  | GPIO24（18） | L298N IN2 | 往上 |
  | GND（34） | L298N GND | **一定要共地**；L298N 的 5V 腳不要接樹莓派 |

  往下時重量帶著走，PWM 調不了往下的速度；下降太快就把 `lift.py` 的 `DOWN_OFF_S` 拉長。
  L298N 每路連續只能 2 A：先看 12V 變壓器標籤，3 A 以上要換 BTS7960 這類驅動板。
  程式被 `kill -9` 或樹莓派當機時腳位會停在最後狀態，要靠升降台本身的限位停下。
- `test_hokuyo_lidar.py`：用模擬裝置測試驅動，不需實機：`python -m unittest test_hokuyo_lidar test_scan_filter -v`。
  全部測試：`python -m unittest test_lift test_notifier test_tracker test_background test_lidar_server test_scan_filter test_hokuyo_lidar`。

實機安裝與測試流程見 [HARDWARE_TEST.md](HARDWARE_TEST.md)。
