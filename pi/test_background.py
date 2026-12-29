"""背景建模與新物體偵測的單元測試。執行：python -m unittest test_background -v"""

import tempfile
import unittest
from pathlib import Path

from background import BackgroundModel, find_blobs

A0, STEP = -120.0, 0.5  # 測試用：-120° 起，每點 0.5°


class LearnTest(unittest.TestCase):
    def test_median_per_angle(self):
        bg = BackgroundModel.learn([[1000, 2000], [1100, 2000], [1050, 4000]], A0, STEP)
        self.assertEqual(bg.ranges, [1050, 2000])

    def test_mostly_no_echo_becomes_open(self):
        bg = BackgroundModel.learn([[0, 2000], [0, 2000], [1000, 2000]], A0, STEP)
        self.assertEqual(bg.ranges[0], 0)  # 多數圈沒回波 → 視為開放空間

    def test_single_dropout_ignored(self):
        bg = BackgroundModel.learn([[1000], [0], [1000]], A0, STEP)
        self.assertEqual(bg.ranges, [1000])

    def test_rejects_inconsistent_scan_sizes(self):
        with self.assertRaises(ValueError):
            BackgroundModel.learn([[1000, 1000], [1000]], A0, STEP)

    def test_save_load_roundtrip(self):
        bg = BackgroundModel.learn([[1000, 0, 3000]] * 3, A0, STEP)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "bg.json"
            bg.save(path)
            loaded = BackgroundModel.load(path)
        self.assertEqual((loaded.ranges, loaded.angle_min, loaded.angle_step), (bg.ranges, A0, STEP))


class ForegroundTest(unittest.TestCase):
    def test_nearer_than_margin_is_foreground(self):
        bg = BackgroundModel([2000] * 3, A0, STEP, margin_mm=150, rel_margin=0)
        self.assertEqual(bg.foreground([1840, 1860, 2000]), [True, False, False])

    def test_farther_is_not_foreground(self):
        # 原本的東西被移走（變遠）不算新物體
        bg = BackgroundModel([1000] * 3, A0, STEP)
        self.assertEqual(bg.foreground([3000, 3000, 3000]), [False] * 3)

    def test_invalid_reading_is_not_foreground(self):
        bg = BackgroundModel([1000], A0, STEP)
        self.assertEqual(bg.foreground([0]), [False])

    def test_object_in_open_space_is_foreground(self):
        bg = BackgroundModel([0, 0], A0, STEP)
        self.assertEqual(bg.foreground([1500, 0]), [True, False])

    def test_relative_margin_grows_with_distance(self):
        # 5 m 處 3% = 150 mm；margin_mm 設 50，實際門檻要用較大的 150
        bg = BackgroundModel([5000], A0, STEP, margin_mm=50, rel_margin=0.03)
        self.assertEqual(bg.foreground([4900]), [False])
        self.assertEqual(bg.foreground([4800]), [True])

    def test_edge_jitter_not_foreground(self):
        # 背景在 index 2 有深度斷層（近 1000／遠 3000），讀值在兩者間跳動不能誤報
        bg = BackgroundModel([1000, 1000, 3000, 3000], A0, STEP)
        self.assertEqual(bg.foreground([1000, 1000, 1000, 3000]), [False] * 4)

    def test_too_close_is_not_foreground(self):
        # 光達外殼、線材附近的雜點（實測 0.07 m、單圈出現）不算新物體
        bg = BackgroundModel([0, 2000], A0, STEP, min_range_mm=100)
        self.assertEqual(bg.foreground([70, 90]), [False, False])

    def test_size_mismatch_raises(self):
        with self.assertRaises(ValueError):
            BackgroundModel([1000], A0, STEP).foreground([1000, 1000])


class FindBlobsTest(unittest.TestCase):
    def test_groups_consecutive_points(self):
        ranges = [0, 1000, 1000, 1010, 1000, 0, 0]
        mask = [r > 0 for r in ranges]
        blobs = find_blobs(ranges, mask, A0, STEP, min_points=3)
        self.assertEqual(len(blobs), 1)
        b = blobs[0]
        self.assertEqual((b.start, b.end, b.points), (1, 4, 4))
        self.assertEqual(b.distance_mm, 1000)
        self.assertAlmostEqual(b.angle_deg, A0 + STEP * 2.5)
        # 1 m 處跨 3 個間隔（1.5°）的弦長約 26 mm
        self.assertAlmostEqual(b.width_mm, 26, delta=1)

    def test_drops_small_blobs(self):
        ranges = [1000, 1000, 0, 0, 0]
        self.assertEqual(find_blobs(ranges, [True, True, False, False, False], A0, STEP, min_points=3), [])

    def test_bridges_single_gap(self):
        ranges = [1000, 1000, 0, 1000, 1000]
        mask = [True, True, False, True, True]
        blobs = find_blobs(ranges, mask, A0, STEP, min_points=3, max_gap=1)
        self.assertEqual([(b.start, b.end, b.points) for b in blobs], [(0, 4, 4)])

    def test_splits_on_depth_jump(self):
        # 角度相鄰但一個在 1 m、一個在 2 m，是兩個不同物體
        ranges = [1000, 1000, 1000, 2000, 2000, 2000]
        blobs = find_blobs(ranges, [True] * 6, A0, STEP, min_points=3, max_jump_mm=200)
        self.assertEqual([(b.start, b.end) for b in blobs], [(0, 2), (3, 5)])

    def test_detect_end_to_end(self):
        bg = BackgroundModel.learn([[3000] * 20] * 5, A0, STEP)
        scan = [3000] * 20
        scan[8:13] = [1200] * 5  # 正中間放一個 1.2 m 的物體
        blobs = bg.detect(scan)
        self.assertEqual([(b.start, b.end, b.distance_mm) for b in blobs], [(8, 12, 1200)])

    def test_empty_scene_has_no_blobs(self):
        bg = BackgroundModel.learn([[3000] * 20] * 5, A0, STEP)
        self.assertEqual(bg.detect([3000] * 20), [])


if __name__ == "__main__":
    unittest.main()
