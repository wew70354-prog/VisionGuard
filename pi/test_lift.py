"""升降台簡易控制的測試。執行：python -m unittest test_lift -v

電腦上用假馬達；讀實際腳位的測試只在樹莓派上跑（需要 pinctrl），不會驅動馬達。
"""

import os
import shutil
import signal
import subprocess
import sys
import unittest

from lift import DOWN, UP, move, parse


class FakeMotor:
    """記錄每一段「方向、duty、持續秒數」。"""

    def __init__(self, interrupt_after=None):
        self.segments = []
        self.running = None
        self.interrupt_after = interrupt_after

    def drive(self, direction, duty):
        self.running = (direction, duty)

    def stop(self):
        self.running = None

    def sleep(self, seconds):
        self.segments.append((*self.running, round(seconds, 3)))
        if self.interrupt_after == len(self.segments):
            raise KeyboardInterrupt


class TestMove(unittest.TestCase):
    def test_up_runs_continuously_then_stops(self):
        m = FakeMotor()
        move(m, UP, 2, sleep=m.sleep)
        self.assertEqual(m.segments, [(UP, 0.3, 2.0)])
        self.assertIsNone(m.running)

    def test_down_moves_in_small_steps_for_the_given_time(self):
        m = FakeMotor()
        move(m, DOWN, 1, sleep=m.sleep)
        self.assertEqual(m.segments, [(DOWN, 0.4, 0.1), (DOWN, 0, 0.4)] * 2)
        self.assertIsNone(m.running)

    def test_down_never_runs_longer_than_asked(self):
        m = FakeMotor()
        move(m, DOWN, 0.25, sleep=m.sleep)
        self.assertEqual(m.segments, [(DOWN, 0.4, 0.1), (DOWN, 0, 0.15)])

    def test_interrupt_stops_motor(self):
        m = FakeMotor(interrupt_after=1)
        with self.assertRaises(KeyboardInterrupt):
            move(m, UP, 2, sleep=m.sleep)
        self.assertIsNone(m.running)


class TestParse(unittest.TestCase):
    def test_commands(self):
        self.assertEqual(parse("u 1"), (UP, 1.0))
        self.assertEqual(parse("  D 0.5 \n"), (DOWN, 0.5))
        self.assertEqual(parse("d 5"), (DOWN, 5.0))
        self.assertIsNone(parse("q"))

    def test_bad_commands_are_rejected(self):
        for bad in ("", "u", "x 1", "u abc", "u 0", "u -1", "u 5.1", "u nan", "u inf", "u 1 2"):
            with self.subTest(bad), self.assertRaises(ValueError):
                parse(bad)


@unittest.skipUnless(shutil.which("pinctrl"), "要在樹莓派上跑（需要 pinctrl 讀實際腳位）")
class TestPinsAfterExit(unittest.TestCase):
    """程式結束後，馬達三支腳要回到開機預設（輸入＋下拉、低電位）。不會驅動馬達。"""

    HERE = os.path.dirname(os.path.abspath(__file__))

    def setUp(self):
        subprocess.run(["pinctrl", "set", "12,23,24", "ip", "pd"], check=True)

    def assert_pins_safe(self):
        out = subprocess.run(["pinctrl", "get", "12,23,24"], capture_output=True, text=True, check=True).stdout
        lines = out.strip().splitlines()
        self.assertEqual(len(lines), 3, out)
        for line in lines:
            self.assertRegex(line, r"ip\s+pd \| lo")

    def start(self):
        proc = subprocess.Popen([sys.executable, "lift.py"], cwd=self.HERE, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, text=True)
        self.addCleanup(proc.communicate)
        self.addCleanup(proc.kill)
        self.assertIn("READY", proc.stdout.readline())
        return proc

    def test_pins_safe_after_quit(self):
        proc = self.start()
        proc.communicate("q\n", timeout=10)
        self.assertEqual(proc.returncode, 0)
        self.assert_pins_safe()

    def test_pins_safe_after_hangup(self):
        """SSH 斷線時收到 SIGHUP。"""
        proc = self.start()
        proc.send_signal(signal.SIGHUP)
        proc.wait(timeout=10)
        self.assert_pins_safe()


if __name__ == "__main__":
    unittest.main()
