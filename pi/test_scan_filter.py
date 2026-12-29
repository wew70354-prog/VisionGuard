"""時間中位數濾波的單元測試。執行：python -m unittest test_scan_filter -v"""

import unittest

from scan_filter import TemporalMedianFilter


class TemporalMedianFilterTest(unittest.TestCase):
    def test_removes_single_frame_spike(self):
        f = TemporalMedianFilter(3)
        f([1000, 2000])
        f([1010, 2000])
        self.assertEqual(f([4000, 2000]), [1010, 2000])  # 單圈跳到 4000 被濾掉

    def test_fills_single_dropout(self):
        f = TemporalMedianFilter(3)
        f([1000])
        f([1000])
        self.assertEqual(f([0]), [1000])  # 單圈掉點補回

    def test_persistent_no_echo_stays_invalid(self):
        f = TemporalMedianFilter(3)
        f([1000])
        f([0])
        self.assertEqual(f([0]), [0])  # 多數圈都沒回波 → 真的沒東西

    def test_even_valid_count_picks_nearer(self):
        f = TemporalMedianFilter(3)
        f([3000])
        f([1000])
        self.assertEqual(f([0]), [1000])  # 兩個有效值取較近的，不生出 2000 的假點

    def test_follows_moved_obstacle_after_two_frames(self):
        f = TemporalMedianFilter(3)
        for _ in range(3):
            f([3000])
        self.assertEqual(f([800]), [3000])  # 第 1 圈還看不到
        self.assertEqual(f([800]), [800])   # 第 2 圈跟上（延遲 1 圈）

    def test_first_frame_passes_through(self):
        self.assertEqual(TemporalMedianFilter(3)([1234, 0]), [1234, 0])

    def test_window_one_is_passthrough(self):
        f = TemporalMedianFilter(1)
        f([1000])
        self.assertEqual(f([4000, 0]), [4000, 0])

    def test_size_change_resets_history(self):
        f = TemporalMedianFilter(3)
        f([1000] * 683)
        self.assertEqual(f([500] * 682), [500] * 682)

    def test_reset(self):
        f = TemporalMedianFilter(3)
        f([1000])
        f([1000])
        f.reset()
        self.assertEqual(f([4000]), [4000])


if __name__ == "__main__":
    unittest.main()
