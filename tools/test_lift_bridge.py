"""升降台橋接程式的測試。在 tools/ 裡執行：python -m unittest test_lift_bridge -v

全部用假 Uno（FakeUno）與本機 TCP，不碰真硬體。
"""

import json
import os
import socket
import tempfile
import time
import unittest

import serial

from lift_bridge import FakeUno, LiftBridge, encode_cmd, find_uno_port, parse_uno_line


class FakePort:
    """模擬 serial.tools.list_ports 的一筆資料。"""

    def __init__(self, device, vid, pid):
        self.device, self.vid, self.pid = device, vid, pid


class BrokenSerial:
    """讀取一開始就丟 SerialException（Uno 被拔掉）。"""

    def __init__(self):
        self.writes = []

    def write(self, data):
        self.writes.append(data)

    def readline(self):
        raise serial.SerialException("device disconnected")

    def close(self):
        pass


class Client:
    """測試用的 Godot 端：連橋接、送 JSON、讀事件。"""

    def __init__(self, port):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=2.0)
        self.file = self.sock.makefile("rb")

    def send(self, obj):
        data = obj if isinstance(obj, bytes) else (json.dumps(obj) + "\n").encode()
        self.sock.sendall(data)

    def read_event(self, timeout=2.0):
        """讀一筆事件；逾時或對方關閉回 None。"""
        self.sock.settimeout(timeout)
        try:
            line = self.file.readline()
        except (socket.timeout, OSError):
            return None
        return json.loads(line) if line else None

    def read_event_name(self, timeout=2.0):
        """讀一筆事件並回傳它的名稱；沒收到就讓測試失敗。"""
        event = self.read_event(timeout)
        assert event is not None, "沒有收到事件（逾時或連線被關閉）"
        return event["event"]

    def close(self):
        self.file.close()
        self.sock.close()


class BridgeCase(unittest.TestCase):
    def start_bridge(self, ser):
        bridge = LiftBridge(ser, port=0)  # port 0 = 讓系統挑一個空的
        bridge.start()
        self.addCleanup(bridge.close)
        return bridge

    def connect(self, bridge):
        client = Client(bridge.port)
        self.addCleanup(client.close)
        return client


class TestPureFunctions(unittest.TestCase):
    def test_encode_cmd_maps_up_down_stop(self):
        self.assertEqual(encode_cmd("up"), b"t\n")
        self.assertEqual(encode_cmd("down"), b"b\n")
        self.assertEqual(encode_cmd("stop"), b"s")

    def test_encode_cmd_rejects_unknown(self):
        with self.assertRaises(ValueError):
            encode_cmd("fly")

    def test_parse_uno_line_events(self):
        self.assertEqual(parse_uno_line("READY  u 1 = up, d 1 = down, s = stop"), {"event": "ready"})
        self.assertEqual(parse_uno_line("UP"), {"event": "moving", "dir": "up"})
        self.assertEqual(parse_uno_line("DOWN"), {"event": "moving", "dir": "down"})
        self.assertEqual(parse_uno_line("STOP"), {"event": "stopped"})
        self.assertEqual(parse_uno_line("BUSY (s = stop)"), {"event": "error", "msg": "busy"})
        self.assertEqual(parse_uno_line("? t = top, b = bottom"), {"event": "error", "msg": "bad command"})
        self.assertIsNone(parse_uno_line("something else"))

    def test_find_uno_port_picks_ftdi_vid_pid(self):
        ports = [FakePort("COM3", None, None), FakePort("COM5", 0x0403, 0x6001)]
        self.assertEqual(find_uno_port(ports), "COM5")

    def test_find_uno_port_none_when_missing(self):
        self.assertIsNone(find_uno_port([FakePort("COM3", None, None), FakePort("COM4", 0x2341, 0x0043)]))


class TestBridge(BridgeCase):
    def test_ready_event_sent_on_connect(self):
        bridge = self.start_bridge(FakeUno(scale=0.02))
        client = self.connect(bridge)
        self.assertEqual(client.read_event(), {"event": "ready", "pos": "unknown"})

    def test_up_command_writes_t_and_forwards_moving_event(self):
        uno = FakeUno(scale=0.02)
        client = self.connect(self.start_bridge(uno))
        self.assertEqual(client.read_event_name(), "ready")
        client.send({"cmd": "up"})
        self.assertEqual(client.read_event(), {"event": "moving", "dir": "up"})
        self.assertEqual(client.read_event(), {"event": "stopped", "pos": "top"})  # 5 秒 × 0.02 = 0.1 秒後
        self.assertEqual(uno.writes, [b"t\n"])

    def test_bad_json_returns_error_and_writes_nothing(self):
        uno = FakeUno(scale=0.02)
        client = self.connect(self.start_bridge(uno))
        client.read_event()  # ready
        for bad in (b"not json\n", b'{"cmd":"fly"}\n', b"{}\n"):
            client.send(bad)
            self.assertEqual(client.read_event_name(), "error", bad)
        self.assertEqual(uno.writes, [])
        client.send({"cmd": "stop"})  # 連線還活著
        self.assertEqual(client.read_event(), {"event": "stopped", "pos": "unknown"})
        self.assertEqual(uno.writes, [b"s"])

    def test_client_disconnect_sends_stop_byte(self):
        uno = FakeUno(scale=1.0)  # 不縮時間：關連線時 Uno 還在動
        bridge = self.start_bridge(uno)
        client = self.connect(bridge)
        client.read_event()
        client.send({"cmd": "up"})
        self.assertEqual(client.read_event(), {"event": "moving", "dir": "up"})
        client.close()
        deadline = time.time() + 2.0
        while time.time() < deadline and uno.writes[-1:] != [b"s"]:
            time.sleep(0.02)
        self.assertEqual(uno.writes, [b"t\n", b"s"])

    def test_up_power_sent_once_after_uno_ready(self):
        uno = FakeUno(scale=0.02)
        bridge = LiftBridge(uno, port=0, up_power=100)
        bridge.start()
        self.addCleanup(bridge.close)
        deadline = time.time() + 2.0
        while time.time() < deadline and not uno.writes:
            time.sleep(0.02)
        self.assertEqual(uno.writes, [b"p 100\n"])  # Uno 一開機就把往上力道設好
        client = self.connect(bridge)
        client.read_event()
        client.send({"cmd": "up"})
        self.assertEqual(client.read_event(), {"event": "moving", "dir": "up"})
        self.assertEqual(uno.writes, [b"p 100\n", b"t\n"])  # 力道在移動指令之前，而且只送一次

    def test_up_speed_sent_after_up_power_once_after_uno_ready(self):
        uno = FakeUno(scale=0.02)
        bridge = LiftBridge(uno, port=0, up_power=100, up_speed=50)
        bridge.start()
        self.addCleanup(bridge.close)
        deadline = time.time() + 2.0
        while time.time() < deadline and len(uno.writes) < 2:
            time.sleep(0.02)
        self.assertEqual(uno.writes, [b"p 100\n", b"w 50\n"])
        client = self.connect(bridge)
        client.read_event()
        client.send({"cmd": "up"})
        client.read_event()
        self.assertEqual(uno.writes, [b"p 100\n", b"w 50\n", b"t\n"])  # 只送一次

    def test_up_speed_alone_sends_only_w(self):
        uno = FakeUno(scale=0.02)
        bridge = LiftBridge(uno, port=0, up_speed=40)
        bridge.start()
        self.addCleanup(bridge.close)
        deadline = time.time() + 2.0
        while time.time() < deadline and not uno.writes:
            time.sleep(0.02)
        time.sleep(0.1)
        self.assertEqual(uno.writes, [b"w 40\n"])

    def test_fake_uno_slow_up_takes_longer_but_down_does_not(self):
        def run_time(uno, cmd):
            t0 = time.time()
            uno.write(cmd)
            lines = []
            while "STOP" not in "".join(lines):
                lines.append(uno.readline().decode())
            return time.time() - t0
        fast = run_time(FakeUno(scale=0.04), b"t\n")           # 5 * 0.04 = 0.2 秒
        uno = FakeUno(scale=0.04)
        uno.write(b"w 50\n")
        slow = run_time(uno, b"t\n")                           # 速度減半 → 約 0.4 秒
        down = run_time(uno, b"b\n")                           # 往下不受 w 影響：10 * 0.04 = 0.4 秒
        self.assertGreater(slow, fast * 1.6)
        self.assertLess(abs(down - 0.4), 0.15)

    def test_up_full_makes_up_command_a_timed_u_exact_seconds(self):
        uno = FakeUno(scale=0.02)
        bridge = LiftBridge(uno, port=0, up_full=10.0)
        bridge.start()
        self.addCleanup(bridge.close)
        client = self.connect(bridge)
        client.read_event()
        t0 = time.time()
        client.send({"cmd": "up"})
        self.assertEqual(client.read_event(), {"event": "moving", "dir": "up"})
        self.assertEqual(uno.writes, [b"u 10.0\n"])  # 使用者設幾秒就跑幾秒，不另外加餘裕
        self.assertEqual(client.read_event(), {"event": "stopped", "pos": "top"})
        self.assertGreater(time.time() - t0, 0.15)  # 10 * 0.02 = 0.2 秒

    def test_down_seconds_makes_down_command_a_timed_d(self):
        uno = FakeUno(scale=0.02)
        bridge = LiftBridge(uno, port=0, down_seconds=9.0)
        bridge.start()
        self.addCleanup(bridge.close)
        client = self.connect(bridge)
        client.read_event()
        t0 = time.time()
        client.send({"cmd": "down"})
        self.assertEqual(client.read_event(), {"event": "moving", "dir": "down"})
        self.assertEqual(uno.writes, [b"d 9.0\n"])
        self.assertEqual(client.read_event(), {"event": "stopped", "pos": "bottom"})
        self.assertGreater(time.time() - t0, 0.15)  # 9 * 0.02 = 0.18 秒

    def test_down_still_uses_b_when_only_up_full_given(self):
        uno = FakeUno(scale=0.02)
        bridge = LiftBridge(uno, port=0, up_full=10.0)
        bridge.start()
        self.addCleanup(bridge.close)
        client = self.connect(bridge)
        client.read_event()
        client.send({"cmd": "down"})
        client.read_event()
        self.assertEqual(uno.writes, [b"b\n"])

    def test_log_file_records_both_directions_with_timestamps(self):
        folder = tempfile.mkdtemp()
        log = os.path.join(folder, "bridge.log")
        self.addCleanup(lambda: [os.remove(os.path.join(folder, f)) for f in os.listdir(folder)] and os.rmdir(folder))
        bridge = LiftBridge(FakeUno(scale=0.02), port=0, log_path=log, verbose=False)
        bridge.start()
        client = self.connect(bridge)
        client.read_event()
        client.send({"cmd": "down"})
        client.read_event()
        client.read_event()
        client.close()
        time.sleep(0.2)
        bridge.close()  # close() 會等背景執行緒收尾，檔案才不會被佔住
        with open(log, encoding="utf-8") as f:
            text = f.read()
        self.assertIn('[Godot] {"cmd": "down"}', text)
        self.assertIn("[Uno] DOWN", text)
        self.assertIn("[Uno] STOP", text)
        self.assertRegex(text.splitlines()[-1], r"^\d\d:\d\d:\d\d ")

    def test_no_up_power_by_default(self):
        uno = FakeUno(scale=0.02)
        self.start_bridge(uno)
        time.sleep(0.5)
        self.assertEqual(uno.writes, [])

    def test_exit_on_disconnect_stops_motor_then_closes_bridge(self):
        uno = FakeUno(scale=1.0)
        bridge = LiftBridge(uno, port=0, exit_on_disconnect=True)
        bridge.start()
        self.addCleanup(bridge.close)
        self.assertFalse(bridge.wait_closed(0.2))  # 還沒有人連線過，不能結束
        client = self.connect(bridge)
        client.read_event()
        client.send({"cmd": "up"})
        self.assertEqual(client.read_event(), {"event": "moving", "dir": "up"})
        client.close()
        self.assertTrue(bridge.wait_closed(2.0))
        self.assertEqual(uno.writes[:2], [b"t\n", b"s"])  # 先停馬達再結束

    def test_default_bridge_keeps_running_after_disconnect(self):
        bridge = self.start_bridge(FakeUno(scale=0.02))
        client = self.connect(bridge)
        client.read_event()
        client.close()
        self.assertFalse(bridge.wait_closed(0.5))

    def test_rejected_second_client_does_not_end_bridge(self):
        bridge = LiftBridge(FakeUno(scale=0.02), port=0, exit_on_disconnect=True)
        bridge.start()
        self.addCleanup(bridge.close)
        first = self.connect(bridge)
        first.read_event()
        second = self.connect(bridge)
        self.assertIsNone(second.read_event())
        self.assertFalse(bridge.wait_closed(0.5))  # 被拒絕的連線不算離線
        first.send({"cmd": "stop"})
        self.assertEqual(first.read_event(), {"event": "stopped", "pos": "unknown"})

    def test_serial_failure_emits_error_event(self):
        broken = BrokenSerial()
        client = self.connect(self.start_bridge(broken))
        first = client.read_event()
        self.assertEqual(first["event"], "error")
        client.send({"cmd": "up"})
        self.assertEqual(client.read_event_name(), "error")
        self.assertEqual(broken.writes, [])  # 壞掉的序列埠不再寫入
        client.send({"cmd": "stop"})
        self.assertEqual(client.read_event_name(), "error")  # 橋接沒有當掉

    def test_second_client_is_rejected(self):
        bridge = self.start_bridge(FakeUno(scale=0.02))
        first = self.connect(bridge)
        self.assertEqual(first.read_event_name(), "ready")
        second = self.connect(bridge)
        self.assertIsNone(second.read_event())  # 被關閉
        first.send({"cmd": "stop"})
        self.assertEqual(first.read_event(), {"event": "stopped", "pos": "unknown"})  # 第一個仍可用


class TestPosition(BridgeCase):
    """位置記憶：每次 t／b 自然跑完就知道在頂或底；被打斷或在途中就是 unknown。"""

    def state_file(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(lambda: [os.remove(os.path.join(folder, f)) for f in os.listdir(folder)] and os.rmdir(folder))
        return os.path.join(folder, "lift_state.json")

    def run_to_end(self, client, cmd):
        client.send({"cmd": cmd})
        self.assertEqual(client.read_event()["event"], "moving")
        return client.read_event()

    def test_natural_finish_reports_top_then_bottom(self):
        client = self.connect(self.start_bridge(FakeUno(scale=0.02)))
        client.read_event()
        self.assertEqual(self.run_to_end(client, "up"), {"event": "stopped", "pos": "top"})
        self.assertEqual(self.run_to_end(client, "down"), {"event": "stopped", "pos": "bottom"})

    def test_interrupted_move_is_unknown_even_after_being_known(self):
        client = self.connect(self.start_bridge(FakeUno(scale=1.0)))
        client.read_event()
        client.send({"cmd": "down"})
        client.read_event()  # moving（Uno 回 DOWN）
        client.send({"cmd": "stop"})
        self.assertEqual(client.read_event(), {"event": "stopped", "pos": "unknown"})

    def test_stop_while_idle_keeps_known_position(self):
        client = self.connect(self.start_bridge(FakeUno(scale=0.02)))
        client.read_event()
        self.run_to_end(client, "down")
        client.send({"cmd": "stop"})
        self.assertEqual(client.read_event(), {"event": "stopped", "pos": "bottom"})

    def test_position_survives_restart_via_state_file(self):
        path = self.state_file()
        bridge = LiftBridge(FakeUno(scale=0.02), port=0, state_path=path)
        bridge.start()
        client = self.connect(bridge)
        client.read_event()
        self.run_to_end(client, "down")
        client.close()
        bridge.close()
        again = LiftBridge(FakeUno(scale=0.02), port=0, state_path=path)
        again.start()
        self.addCleanup(again.close)
        self.assertEqual(self.connect(again).read_event(), {"event": "ready", "pos": "bottom"})

    def test_state_file_says_unknown_while_moving(self):
        """移動一開始就寫成 unknown：橋接中途被殺掉，下次不會誤以為還在原位。"""
        path = self.state_file()
        bridge = LiftBridge(FakeUno(scale=1.0), port=0, state_path=path)
        bridge.start()
        self.addCleanup(bridge.close)
        client = self.connect(bridge)
        client.read_event()
        client.send({"cmd": "down"})
        client.read_event()  # moving
        with open(path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["pos"], "unknown")

    def test_missing_or_corrupt_state_file_means_unknown(self):
        for content in (None, "not json", '{"pos": "sideways"}', "[]"):
            path = self.state_file()
            if content is not None:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(content)
            bridge = LiftBridge(FakeUno(scale=0.02), port=0, state_path=path)
            bridge.start()
            self.addCleanup(bridge.close)
            self.assertEqual(self.connect(bridge).read_event(), {"event": "ready", "pos": "unknown"}, content)

    def test_forget_position_ignores_saved_file(self):
        path = self.state_file()
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"pos": "bottom"}, f)
        bridge = LiftBridge(FakeUno(scale=0.02), port=0, state_path=path, forget_position=True)
        bridge.start()
        self.addCleanup(bridge.close)
        self.assertEqual(self.connect(bridge).read_event(), {"event": "ready", "pos": "unknown"})


if __name__ == "__main__":
    unittest.main()
