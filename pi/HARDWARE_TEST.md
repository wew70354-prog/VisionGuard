# VisionGuard 實機測試步驟：樹莓派 4B + Hokuyo URG-04LX-UG01

對應規劃表「肆、實作內容與流程」的**硬體電路實作**與**樹莓派端程式實作**，以及「測試驗證」的
硬體感測測試、網路通訊測試、虛實整合測試。Godot 端不用改，按 M 切到 TCP 模式就會吃實機資料。

```
URG-04LX-UG01 ──USB──▶ 樹莓派 4B（lidar_server.py --real）──Wi-Fi TCP:5005──▶ 電腦 Godot（TCP 模式）
```

## 0. 材料檢查

- [ ] 樹莓派 4B、5.1 V / 3 A Type-C 原廠電源（光達由 Pi 的 USB 供電，啟動瞬間電流較大，電源不足會一直斷線）
- [ ] microSD 卡 32 GB 以上
- [ ] URG-04LX-UG01 與它的 USB 線（光達端是 mini-USB）
- [ ] 電腦與樹莓派連到**同一個 Wi-Fi**（學校 Wi-Fi 常封鎖裝置互連，建議用手機熱點或自備分享器）

## 1.（建議先做）光達直接接電腦測試

先排除「光達或線材本身有問題」，之後在 Pi 上出問題時比較好找原因。

1. 光達插電腦 USB，打開「裝置管理員 → 連接埠 (COM 和 LPT)」，記下 COM 編號（例如 COM3）。
   若出現在「其他裝置」且有驚嘆號，到 Hokuyo 官網下載 URG 系列 USB 驅動程式安裝。
2. PowerShell：
   ```powershell
   pip install pyserial
   cd "%USERPROFILE%\Desktop\嵌入式系統\VisionGuard\pi"
   python hokuyo_lidar.py --device COM3
   ```
3. 看到型號（PROD 為 URG-04LX-UG01）與跳動的距離就是正常的。也可以直接在電腦上跑
   `python lidar_server.py --real --device COM3`，Godot 用預設的 127.0.0.1 按 M 就能看到實機畫面。

## 2. 樹莓派安裝系統

1. 電腦安裝 **Raspberry Pi Imager**，裝置選 Raspberry Pi 4，系統選 **Raspberry Pi OS (64-bit)**（Lite 版也可以，全程用 SSH）。
2. 燒錄前的「自訂設定」填好：
   - 主機名稱：`visionguard`
   - 使用者名稱／密碼（下面以 `pi` 為例）
   - Wi-Fi SSID、密碼，國家選 `TW`
   - 服務：開啟 SSH（使用密碼驗證）
3. 插卡開機，等 1–2 分鐘。

## 3. 連線與環境設定

PowerShell：
```powershell
ssh pi@visionguard.local
```
連不上時到分享器或手機熱點的管理頁面找 Pi 的 IP，改用 `ssh pi@192.168.x.x`。

登入後在 Pi 上執行：
```bash
sudo apt update
sudo apt install -y python3-serial
sudo usermod -aG dialout $USER     # 讓一般帳號能讀序列埠
hostname -I                         # 記下 IP，Godot 要用
exit                                # 登出再登入，dialout 群組才會生效
```

## 4. 複製程式到樹莓派

在**電腦**的 PowerShell：
```powershell
scp -r "%USERPROFILE%\Desktop\嵌入式系統\VisionGuard\pi" pi@visionguard.local:~/visionguard
```
之後程式有改，再執行一次同樣的指令覆蓋即可。

## 5. 硬體感測測試

光達插 Pi 的 USB（藍色 USB 3.0 或黑色 USB 2.0 都可以），SSH 登入後：
```bash
ls -l /dev/ttyACM*          # 應該看到 /dev/ttyACM0
cd ~/visionguard
python3 hokuyo_lidar.py
```
正常輸出類似：
```
PROD: SOKUIKI Sensor URG-04LX-UG01
量程 20–5600 mm，角度 -119.53° 起、每步 0.3516°、共 682 點
 9.8 Hz｜有效 640/682｜正前方 1532 mm｜最近  412 mm @ -35°
```
- 手放在光達正前方 30 cm，「正前方」應約 300 mm。
- 手移到光達**左邊**，「最近」的角度應為**正值**（逆時針為正）；如果是負的代表方向相反，回報給組員檢查。

實機是 682 點、角度 −119.53° 起，跟模擬的 683 點、−119.88° 略有不同；資料裡都帶有 `angle_min`、`angle_step`，Godot 會照實際值畫，不用改。

## 6. 網路通訊測試

Pi 上啟動資料端：
```bash
cd ~/visionguard
python3 lidar_server.py --real
```
電腦 PowerShell 確認連得到 port：
```powershell
Test-NetConnection visionguard.local -Port 5005    # TcpTestSucceeded : True 才算通
```

## 7. 虛實整合測試（Godot）

兩種方式擇一：
- **編輯器**：開 `godot/project.godot`，點場景樹的 `TcpLidar` 節點，Inspector 的 `host` 改成 Pi 的 IP，F5 後按 **M**。
- **命令列**（PowerShell，不用改場景）：
  ```powershell
  & "%USERPROFILE%\Downloads\Godot_v4.7.2-stable_win64.exe\Godot_v4.7.2-stable_win64_console.exe" `
    --path "%USERPROFILE%\Desktop\嵌入式系統\VisionGuard\godot" -- --tcp --host=192.168.x.x
  ```

狀態列顯示「已連線」與掃描 Hz 就成功了。按 **F** 切成全遮霧（實機視角）。
注意：畫面上的機房障礙物是虛擬場景，不是真實的；實機模式下霧只由真實光達資料決定。

## 8. 測試紀錄表（填進期末報告）

| # | 測試項目 | 做法 | 通過標準 | 結果 |
|---|---|---|---|---|
| 1 | 測距準確度 | 紙箱放在正前方 0.5／1／2／3 m，捲尺量實際距離，對照 Godot 狀態列「最近障礙」 | 符合規格：1 m 內 ±30 mm，1 m 以上 ±3% | **通過**（2026-11-10）：0.53／1.03／1.73 m 誤差 0／−11／−8 mm，詳見 8.1 |
| 2 | 方向正確 | 障礙物放在光達左側、右側 | Godot 畫面上出現在同一側，沒有左右鏡像 | **通過**（2026-11-10）：左前方箱子在 +20°～+31°（0.8 m），右斜前方的人在 −40°～−26°（2.2 m），Godot 畫面同側 |
| 3 | 視野遮蔽 | 光達前放一個箱子 | 箱子後方被霧蓋住，邊緣清楚 | **通過**（2026-11-10）：箱子在 +54°、0.58 m，後方形成一道邊緣筆直的暗色扇形；掃描 9.9 Hz、有效點 609／682 |
| 4 | 動態更新 | 人從光達前方走過 | 霧即時跟著移動，沒有明顯延遲 | **通過**（2026-11-10）：人走過時掃描點與陰影即時跟隨；電腦端接收 9.93 Hz、間隔中位 101 ms（最長 141 ms），推估端到端延遲約 0.2 s（掃描 100 ms + 濾波 100 ms） |
| 5 | 掃描頻率 | 看 Godot 狀態列 | 約 9–10 Hz | **通過**（2026-11-10）：Godot 狀態列 9.9 Hz，電腦端實測 9.93 Hz |
| 6 | 光達斷線 | 拔掉光達 USB 再插回 | Pi 端印出「重新連線」後恢復 | **通過**（2026-11-10，修正後重測）：14:31:32 偵測到拔除，每 1.5 秒重試；插回後雷射暖機約 3 秒（BM 狀態 0J）後 14:32:12 自動恢復。PID 不變、systemd 重啟次數 0，程式自己恢復。修正連線堆積後再測一次（斷線約 30 秒）：舊連線約 1.3 秒內清掉，同時最多 2 條 |
| 7 | 網路斷線 | Pi 端 Ctrl+C 後重新啟動 | Godot 數秒內自動重連 | |
| 8 | 特殊材質 | 黑色物品、玻璃、鏡面 | 記錄是否量得到（雷射對這些常沒有回波） | **進行中**（2026-11-10）：手機亮面螢幕約 0.6 m 量得到（20/20 圈有回波）；窗戶 2.5 m 被前方 1.5 m 處物體擋住未量到；黑色物品、玻璃杯待測 |

### 8.1 測距準確度紀錄（2026-11-10）

量法：用 `pi/measure.py` 讀樹莓派串流（已含 3 圈中位數濾波），每組 30 圈取中位數。
實際距離用尺從**光達外殼前緣**量，再加 25 mm 換算到旋轉頭中心（光達量測原點）。

| # | 目標 | 尺量（外殼前緣） | 實際距離（旋轉頭中心） | 光達量到 | 誤差 | 規格 | 結果 |
|---|---|---|---|---|---|---|---|
| a | 小箱子 | 15 cm | 175 mm | 175 mm（σ 0.9） | 0 mm | ±30 mm | 通過 |
| b | 小箱子 | 50 cm | 525 mm | 525 mm（σ 0.8） | 0 mm | ±30 mm | 通過 |
| c | 小箱子 | 100 cm | 1025 mm | 1014 mm（σ 1.1） | −11 mm（−1.1%） | ±30 mm | 通過 |
| d | 小箱子（偏 +7°） | 170 cm | 1725 mm | 1717 mm（σ 3.0） | −8 mm（−0.5%） | ±3%（±52 mm） | 通過 |

觀察：
- 從外殼前緣量起加 25 mm 後，15 cm 與 50 cm 兩組誤差都是 0 mm，驗證光達原點在旋轉頭中心、比外殼前緣後退約 2.5 cm。
- 物體越遠角寬越小：約 15 cm 寬的箱子在 0.5 m 佔約 15°、1 m 佔約 6°、1.7 m 只剩約 5°，擺偏幾度就會掃不到，遠距離量測建議改用牆面。
- 第一次用紙箱量不到是因為箱子太矮、沒蓋過頂部透明窗的掃描平面；用手掌也量得到但表面不平，不適合當測距基準。
- 場地最遠只能放到約 1.7 m，2 m／3 m 尚未量，之後可用牆面補。

## 常見問題

| 狀況 | 處理 |
|---|---|
| `Permission denied: '/dev/ttyACM0'` | 第 3 步的 `usermod` 做完後要登出再登入 |
| 沒有 `/dev/ttyACM0` | 換 USB 線（有些線只能充電）、執行 `dmesg \| tail` 看有沒有偵測到裝置 |
| 一直「讀取逾時」或反覆重連 | 供電不足：用原廠 3 A 電源，或改接有外接電源的 USB Hub |
| Godot 一直「連線中」 | 確認同一個網段、IP 正確、Pi 端 `lidar_server.py` 有在跑；學校 Wi-Fi 換手機熱點 |
| `ModuleNotFoundError: serial` | `sudo apt install -y python3-serial` |

## 開機自動啟動（已設定，2026-11-03）

目前這台樹莓派：主機名稱 `651d`、帳號 `pi_user`，程式在 `~/visionguard`，
systemd 服務 `visionguard` 開機約 60 秒後自動執行 `lidar_server.py --real`，程式中斷 3 秒後自動重啟。

```bash
systemctl status visionguard --no-pager       # 狀態
journalctl -u visionguard -f -o cat           # 即時紀錄
sudo systemctl restart visionguard            # 更新程式後重啟
sudo systemctl disable --now visionguard      # 停用自動啟動
```

電腦端用主機名稱連線，樹莓派換 IP 也不用改（PowerShell）：
```powershell
& "%USERPROFILE%\Downloads\Godot_v4.7.2-stable_win64.exe\Godot_v4.7.2-stable_win64.exe" `
  --path "%USERPROFILE%\Desktop\嵌入式系統\VisionGuard\godot" -- --tcp --host=651d.local
```
更新程式：`scp hokuyo_lidar.py lidar_server.py pi_user@651d.local:visionguard/` 後重啟服務。

## 雜訊濾波（已完成，2026-11-03）

樹莓派端對每個角度取最近 3 圈的中位數（`scan_filter.py`），對應流程圖「資料前處理（濾波）」。
實機靜態場景錄 100 圈（`recordings/raw_static.jsonl`），同一段資料濾波前後：

| 指標 | 原始 | 中位數 3 圈 | 中位數 5 圈 |
|---|---|---|---|
| 逐圈變化 平均 | 9.82 mm | 4.45 mm（−55%） | 2.97 mm（−70%） |
| 閃爍率（有回波↔無回波切換） | 0.73% | 0.26%（−64%） | 0.14%（−81%） |
| 距離標準差 中位數 | 4.13 mm | 2.76 mm | 2.26 mm |
| 額外延遲 | — | 約 100 ms | 約 200 ms |

樹莓派 4B 上濾波每圈 1.55 ms（掃描週期 100 ms）。預設 3 圈；要改圈數就修改 systemd 服務的 `ExecStart` 加 `--filter N`。

## 下一步

- 延伸方向：異常障礙偵測＋本機 LLM 語意警報，或 Socket 加密傳輸搭配 Wireshark 驗證。
