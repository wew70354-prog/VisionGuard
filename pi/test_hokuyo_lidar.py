"""用假的 URG-04LX-UG01（照 SCIP 2.0 格式回應）測試 hokuyo_lidar.py，不需要實機與 pyserial。

執行：python -m unittest test_hokuyo_lidar -v
"""

import unittest

from hokuyo_lidar import HokuyoLidar, ScipError, checksum, decode

AMIN, AMAX, AFRT, ARES = 44, 725, 384, 1024
STEPS = AMAX - AMIN + 1


def encode(v: int, width: int = 3) -> bytes:
    return bytes(((v >> (6 * k)) & 0x3F) + 0x30 for k in reversed(range(width)))


def with_sum(body: bytes) -> bytes:
    return body + bytes([checksum(body)]) + b"\n"


class FakeUrg:
    """模擬 USB 序列埠：write 收指令、readline 吐回應，緩衝區讀完就當逾時。"""

    def __init__(self, distances):
        self.distances = distances
        self.laser = False
        self.corrupt_next_scan = False
        self.junk_before_next_echo = b""
        self._buf = bytearray()

    def write(self, data: bytes):
        for cmd in data.split(b"\n")[:-1]:
            self._buf += self.junk_before_next_echo
            self.junk_before_next_echo = b""
            self._buf += self._respond(cmd.decode())

    def readline(self) -> bytes:
        i = self._buf.find(b"\n")
        if i < 0:
            out, self._buf = bytes(self._buf), bytearray()
            return out
        out, self._buf = bytes(self._buf[:i + 1]), self._buf[i + 1:]
        return out

    def reset_input_buffer(self):
        self._buf.clear()

    def close(self):
        pass

    def _respond(self, cmd: str) -> bytes:
        echo = cmd.encode() + b"\n"
        if cmd == "QT":
            self.laser = False
            return echo + with_sum(b"00") + b"\n"
        if cmd == "SCIP2.0":
            return echo + with_sum(b"0E") + b"\n"
        if cmd == "VV":
            lines = [b"VEND:Hokuyo Automatic Co.,Ltd.;", b"PROD:SOKUIKI Sensor URG-04LX-UG01;",
                     b"FIRM:3.4.03;", b"PROT:SCIP 2.0;", b"SERI:H1234567;"]
            return echo + with_sum(b"00") + b"".join(with_sum(l) for l in lines) + b"\n"
        if cmd == "PP":
            lines = [b"MODL:URG-04LX-UG01;", b"DMIN:20;", b"DMAX:5600;", f"ARES:{ARES};".encode(),
                     f"AMIN:{AMIN};".encode(), f"AMAX:{AMAX};".encode(), f"AFRT:{AFRT};".encode(), b"SCAN:600;"]
            return echo + with_sum(b"00") + b"".join(with_sum(l) for l in lines) + b"\n"
        if cmd == "BM":
            status = b"02" if self.laser else b"00"
            self.laser = True
            return echo + with_sum(status) + b"\n"
        if cmd.startswith("GD"):
            if not self.laser:
                return echo + with_sum(b"10") + b"\n"
            data = b"".join(encode(d) for d in self.distances)
            out = echo + with_sum(b"00") + with_sum(encode(123456, 4))
            for i in range(0, len(data), 64):
                line = with_sum(data[i:i + 64])
                if self.corrupt_next_scan and i == 0:
                    line = line[:-2] + bytes([line[-2] ^ 1]) + b"\n"
                    self.corrupt_next_scan = False
                out += line
            return out + b"\n"
        return echo + with_sum(b"0E") + b"\n"


def make(distances=None):
    distances = distances if distances is not None else [1000] * STEPS
    dev = FakeUrg(distances)
    return HokuyoLidar("fake", serial_factory=lambda: dev), dev


class DecodeTest(unittest.TestCase):
    def test_spec_example(self):
        # SCIP 2.0 規格書範例：「1Dh」= 5432
        self.assertEqual(decode(b"1Dh"), [5432])

    def test_roundtrip(self):
        values = [0, 20, 1234, 5600, 262143]
        self.assertEqual(decode(b"".join(encode(v) for v in values)), values)


class HokuyoLidarTest(unittest.TestCase):
    def test_reads_params_and_angles(self):
        lidar, _ = make()
        self.assertEqual(lidar.steps, 682)
        self.assertAlmostEqual(lidar.angle_step_deg, 360 / 1024)
        self.assertAlmostEqual(lidar.angle_min_deg, (44 - 384) * 360 / 1024)
        self.assertEqual(lidar.info["PROD"], "SOKUIKI Sensor URG-04LX-UG01")

    def test_scan_decodes_and_filters_invalid(self):
        distances = [1000] * STEPS
        distances[0] = 7        # 錯誤碼 → 0
        distances[1] = 6000     # 超過量程 → 0
        distances[340] = 1234   # 正前方
        lidar, _ = make(distances)
        scan = lidar.get_scan()
        self.assertEqual(len(scan), STEPS)
        self.assertEqual(scan[0], 0)
        self.assertEqual(scan[1], 0)
        self.assertEqual(scan[340], 1234)
        self.assertEqual(scan[-1], 1000)

    def test_turns_laser_back_on(self):
        lidar, dev = make()
        dev.laser = False
        self.assertEqual(lidar.get_scan()[0], 1000)

    def test_retries_after_checksum_error(self):
        lidar, dev = make()
        dev.corrupt_next_scan = True
        self.assertEqual(lidar.get_scan()[0], 1000)

    def test_skips_stale_data_before_echo(self):
        lidar, dev = make()
        dev.junk_before_next_echo = b"0Dh0Dh0Dh0Dh\n00P\n\n"  # 上一筆沒讀完的殘留
        self.assertEqual(lidar.get_scan()[0], 1000)

    def test_failed_reconnect_raises_scip_error(self):
        # USB 拔掉後重連失敗：之後的 get_scan 要丟 ScipError 讓 server 繼續重試，不能 AttributeError 當掉
        lidar, _ = make()

        def unplugged():
            raise OSError("could not open port")
        lidar._factory = unplugged
        with self.assertRaises(OSError):
            lidar.reconnect()
        with self.assertRaises(ScipError):
            lidar.get_scan()

    def test_timeout_raises(self):
        lidar, dev = make()
        dev.write = lambda data: None  # 光達不回應
        with self.assertRaises(ScipError):
            lidar.get_scan()


if __name__ == "__main__":
    unittest.main()
