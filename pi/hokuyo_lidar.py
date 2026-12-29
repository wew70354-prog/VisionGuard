"""Hokuyo URG-04LX-UG01 實機驅動（SCIP 2.0 協定，USB 虛擬序列埠）。

介面跟 FakeLidar 相同：get_scan() 回傳距離陣列（mm，int，0 = 無效），
angle_min_deg / angle_step_deg 由光達回報的參數（PP 指令）算出，lidar_server.py 直接填進 JSON。

需要 pyserial：樹莓派 `sudo apt install -y python3-serial`，Windows `pip install pyserial`。

單獨執行就是硬體測試（印出型號、參數與即時距離）：
    python3 hokuyo_lidar.py                  # 樹莓派，預設 /dev/ttyACM0
    python hokuyo_lidar.py --device COM3     # Windows 直接插電腦測
"""

import argparse
import time

DEFAULT_DEVICE = "/dev/ttyACM0"
LF = b"\n"


class ScipError(RuntimeError):
    """光達回應格式錯誤、狀態碼異常或逾時。"""


def checksum(data: bytes) -> int:
    """SCIP 2.0 檢查碼：所有位元組相加取低 6 位元再加 0x30。"""
    return (sum(data) & 0x3F) + 0x30


def decode(data: bytes, width: int = 3) -> list:
    """SCIP 字元編碼：每個字元減 0x30 得 6 位元，width 個字元組成一個數值。"""
    values = []
    for i in range(0, len(data) - width + 1, width):
        v = 0
        for c in data[i:i + width]:
            v = (v << 6) | (c - 0x30)
        values.append(v)
    return values


class HokuyoLidar:
    def __init__(self, device=DEFAULT_DEVICE, timeout=1.0, serial_factory=None):
        """serial_factory：回傳類序列埠物件的函式，測試時用來注入假裝置。"""
        self.device = device
        if serial_factory is None:
            import serial  # 只有接實機才需要 pyserial，假資料模式不受影響

            def serial_factory():
                return serial.Serial(device, baudrate=115200, timeout=timeout)
        self._factory = serial_factory
        self._ser = None
        self._open()

    # ---------- 連線與初始化 ----------

    def _open(self):
        self._ser = self._factory()
        self._ser.write(b"QT\n")  # 上次程式若中斷，先停掉雷射與連續輸出
        time.sleep(0.1)
        self._ser.reset_input_buffer()
        self._command("SCIP2.0", ok=None)  # UG01 開機預設就是 SCIP 2.0，送了也無妨
        self.info = self._info("VV")
        self.params = self._info("PP")
        try:
            amin, amax, afrt, ares = (int(self.params[k]) for k in ("AMIN", "AMAX", "AFRT", "ARES"))
        except (KeyError, ValueError) as e:
            raise ScipError(f"PP 參數不完整：{self.params}") from e
        self.dmin = int(self.params.get("DMIN", 20))
        self.dmax = int(self.params.get("DMAX", 5600))
        self.angle_step_deg = 360.0 / ares
        self.angle_min_deg = (amin - afrt) * self.angle_step_deg  # 0° = 正前方，逆時針為正
        self.steps = amax - amin + 1
        self._gd = f"GD{amin:04d}{amax:04d}01"
        self._laser_on()

    def reconnect(self):
        self.close()
        time.sleep(0.5)
        self._open()

    def close(self):
        if self._ser is None:
            return
        try:
            self._ser.write(b"QT\n")
            self._ser.close()
        except OSError:
            pass  # USB 已經拔掉時關不掉也沒關係
        self._ser = None

    def _laser_on(self):
        status, _ = self._command("BM", ok=None)
        if status not in ("00", "02"):  # 02 = 雷射本來就開著
            raise ScipError(f"雷射無法開啟（BM 狀態 {status}）")

    # ---------- SCIP 指令收發 ----------

    def _readline(self) -> bytes:
        line = self._ser.readline()
        if not line.endswith(LF):
            raise ScipError("讀取逾時，光達沒有回應")
        return line[:-1]

    def _command(self, cmd: str, ok=("00",)):
        """送出指令，回傳 (狀態碼, 資料行)。回應格式：回音、狀態行、資料行…、空行。"""
        if self._ser is None:  # 上次重新連線失敗（例如 USB 還沒插回）
            raise ScipError("光達尚未連線")
        echo = cmd.encode()
        self._ser.write(echo + LF)
        for _ in range(100):  # 跳過殘留的舊資料，直到看到這個指令的回音
            if self._readline() == echo:
                break
        else:
            raise ScipError(f"{cmd} 沒有收到回音")
        status_line = self._readline()
        if not status_line:
            return "", []
        status = status_line[:2].decode("ascii", errors="replace")
        lines = []
        while True:
            line = self._readline()
            if not line:
                break
            lines.append(line)
        if ok is not None and status not in ok:
            raise ScipError(f"{cmd} 回應狀態 {status}")
        return status, lines

    def _info(self, cmd: str) -> dict:
        """VV / PP 回應的每行是 `名稱:值;檢查碼`。"""
        _, lines = self._command(cmd)
        out = {}
        for line in lines:
            text = line.decode("ascii", errors="replace")
            key, sep, rest = text.partition(":")
            if sep and ";" in rest:
                out[key] = rest[:rest.rfind(";")]
        return out

    # ---------- 掃描 ----------

    def get_scan(self) -> list:
        """回傳 steps 個距離（mm，int），0 代表無效。每次呼叫等下一圈掃描（約 100 ms）。"""
        last_error = None
        for _ in range(3):
            try:
                status, lines = self._command(self._gd, ok=None)
                if status != "00":
                    self._laser_on()  # 最常見原因是雷射被關掉，開起來再試
                    raise ScipError(f"GD 回應狀態 {status}")
                return self._parse_scan(lines)
            except ScipError as e:
                last_error = e
        raise last_error

    def _parse_scan(self, lines) -> list:
        if len(lines) < 2:
            raise ScipError("掃描資料是空的")
        payload = bytearray()
        for line in lines[1:]:  # 第一行是時間戳記
            body, s = line[:-1], line[-1]
            if checksum(body) != s:
                raise ScipError("掃描資料檢查碼錯誤")
            payload += body
        values = decode(bytes(payload))
        if len(values) != self.steps:
            raise ScipError(f"點數不符：收到 {len(values)}，應為 {self.steps}")
        # 小於 DMIN 的是錯誤碼（太近、反射太弱等），超過 DMAX 視為無回波
        return [v if self.dmin <= v <= self.dmax else 0 for v in values]


def main():
    parser = argparse.ArgumentParser(description="Hokuyo URG-04LX-UG01 硬體測試")
    parser.add_argument("--device", default=DEFAULT_DEVICE, help="序列埠，樹莓派 /dev/ttyACM0、Windows COMx")
    args = parser.parse_args()

    lidar = HokuyoLidar(args.device)
    for key in ("VEND", "PROD", "FIRM", "PROT", "SERI"):
        print(f"{key}: {lidar.info.get(key, '?')}")
    print(f"量程 {lidar.dmin}–{lidar.dmax} mm，角度 {lidar.angle_min_deg:+.2f}° 起、"
          f"每步 {lidar.angle_step_deg:.4f}°、共 {lidar.steps} 點")
    print("即時量測中（Ctrl+C 結束），把手放在光達正前方試試：")

    front = round(-lidar.angle_min_deg / lidar.angle_step_deg)
    last = time.perf_counter()
    hz = 0.0
    try:
        while True:
            scan = lidar.get_scan()
            now = time.perf_counter()
            hz = 1.0 / (now - last) if hz == 0.0 else hz * 0.8 + 0.2 / (now - last)
            last = now
            valid = [(r, i) for i, r in enumerate(scan) if r > 0]
            nearest = "—"
            if valid:
                r, i = min(valid)
                nearest = f"{r:4d} mm @ {lidar.angle_min_deg + lidar.angle_step_deg * i:+4.0f}°"
            print(f"\r{hz:4.1f} Hz｜有效 {len(valid):3d}/{len(scan)}｜正前方 {scan[front]:4d} mm｜最近 {nearest}   ",
                  end="", flush=True)
    except KeyboardInterrupt:
        print("\n[結束]")
    finally:
        lidar.close()


if __name__ == "__main__":
    main()
