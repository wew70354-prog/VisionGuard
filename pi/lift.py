"""升降台簡易控制（樹莓派 GPIO → L298N → 升降台 12V 馬達）。

用法（樹莓派上）：python3 lift.py
    u 1     往上 1 秒
    d 1     往下 1 秒（轉一下、停一下，放慢下降）
    q       結束
單次最多 5 秒。Ctrl+C 或 SSH 斷線會立刻停馬達並結束。

接線（BCM 編號，括號是實體腳位）：
    L298N ENA → GPIO12（32）  拔掉 ENA 跳帽
    L298N IN1 → GPIO23（16）  往下
    L298N IN2 → GPIO24（18）  往上
    L298N GND → 樹莓派 GND（34），一定要共地；L298N 的 5V 腳不要接樹莓派
"""

import signal
import subprocess
import time

UP, DOWN = "u", "d"
PIN_ENA, PIN_IN1, PIN_IN2 = 12, 23, 24
MAX_SECONDS = 5.0
UP_DUTY = 0.3                       # 往上實測 30% 才會動
DOWN_DUTY = 0.4                     # 下降速度不受 duty 影響，取一個確定能啟動的值
DOWN_ON_S, DOWN_OFF_S = 0.1, 0.4    # 下降太快就把停的時間拉長


def parse(line):
    """回傳 (方向, 秒數)；q 回傳 None；看不懂或超出範圍丟 ValueError。"""
    parts = line.lower().split()
    if parts == ["q"]:
        return None
    if len(parts) != 2 or parts[0] not in (UP, DOWN):
        raise ValueError(line)
    seconds = float(parts[1])
    if not 0 < seconds <= MAX_SECONDS:      # nan、inf 也會被擋掉
        raise ValueError(line)
    return parts[0], seconds


def move(motor, direction, seconds, sleep=time.sleep):
    """動 seconds 秒後停；不管怎麼離開（含 Ctrl+C）都會停馬達。"""
    try:
        if direction == UP:
            motor.drive(UP, UP_DUTY)
            sleep(seconds)
            return
        left = seconds
        while left > 1e-9:
            for duty, length in ((DOWN_DUTY, DOWN_ON_S), (0, DOWN_OFF_S)):
                length = min(length, left)
                if length > 1e-9:
                    motor.drive(DOWN, duty)
                    sleep(length)
                    left -= length
    finally:
        motor.stop()


class Motor:
    def __init__(self):
        from gpiozero import DigitalOutputDevice, PWMOutputDevice
        self.ena = PWMOutputDevice(PIN_ENA, frequency=1000, initial_value=0)
        self.in1 = DigitalOutputDevice(PIN_IN1, initial_value=False)
        self.in2 = DigitalOutputDevice(PIN_IN2, initial_value=False)

    def drive(self, direction, duty):
        self.in1.value = direction == DOWN
        self.in2.value = direction == UP
        self.ena.value = duty

    def stop(self):
        self.ena.value = 0
        self.in1.off()
        self.in2.off()

    def close(self):
        self.stop()
        factory = self.ena.pin_factory
        for dev in (self.ena, self.in1, self.in2):
            dev.close()
        # gpiozero 關腳位時會拿掉上下拉（腳位浮接、讀到高），收尾完再設回開機預設的下拉
        factory.close()
        subprocess.run(["pinctrl", "set", f"{PIN_ENA},{PIN_IN1},{PIN_IN2}", "ip", "pd"], check=True)


def interrupt(*_):
    raise KeyboardInterrupt


def main():
    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGHUP, interrupt)      # SSH 斷線／關終端機
    motor = Motor()
    try:
        print("READY  u 秒數＝往上、d 秒數＝往下、q＝結束（單次最多 5 秒，Ctrl+C 立刻停）", flush=True)
        while True:
            try:
                command = parse(input("> "))
            except ValueError:
                print("看不懂。例如：u 1、d 0.5、q（秒數 0～5）", flush=True)
                continue
            if command is None:
                break
            move(motor, *command)
            print("停", flush=True)
    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        motor.close()


if __name__ == "__main__":
    main()
