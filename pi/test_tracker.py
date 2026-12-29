"""停留追蹤的單元測試。執行：python -m unittest test_tracker -v"""

import io
import json
import tempfile
import unittest
from pathlib import Path

from background import Blob
from tracker import DwellTracker, TrackingSession, iter_file, run

DT = 0.1  # 每圈 0.1 秒（10 Hz）


def blob(angle, dist, width=200, points=8):
    return Blob(start=0, end=points - 1, points=points, distance_mm=dist, angle_deg=angle, width_mm=width)


def feed(tracker, t0, t1, make_blobs):
    """從 t0 到 t1（含）每 0.1 秒餵一圈，make_blobs(ts) 回傳該圈的 blob；收集所有事件。"""
    events = []
    k = 0
    while True:
        ts = round(t0 + k * DT, 6)
        if ts > t1 + 1e-9:
            return events
        events += tracker.update(ts, make_blobs(ts))
        k += 1


def alerts(events):
    return [e for e in events if e.kind == "alert"]


class DwellTest(unittest.TestCase):
    def test_static_object_alerts_after_30s(self):
        ev = feed(DwellTracker(), 0, 30.0, lambda ts: [blob(0, 1500)])
        self.assertEqual(len(alerts(ev)), 1)
        self.assertGreaterEqual(alerts(ev)[0].dwell_s, 30)

    def test_no_alert_at_29s(self):
        ev = feed(DwellTracker(), 0, 29.9, lambda ts: [blob(0, 1500)])
        self.assertEqual(ev, [])

    def test_alert_only_once(self):
        ev = feed(DwellTracker(), 0, 60.0, lambda ts: [blob(0, 1500)])
        self.assertEqual(len(alerts(ev)), 1)

    def test_custom_dwell_seconds(self):
        ev = feed(DwellTracker(dwell_s=5), 0, 5.0, lambda ts: [blob(0, 1500)])
        self.assertEqual(len(alerts(ev)), 1)

    def test_moving_object_never_alerts(self):
        # 從 0.5 m 往前走到 9.5 m，每圈 15 mm（1.5 m/s）
        ev = feed(DwellTracker(), 0, 60.0, lambda ts: [blob(0, 500 + ts * 150)])
        self.assertEqual(alerts(ev), [])

    def test_jitter_within_radius_keeps_timer(self):
        # 距離在 1350／1650 mm 之間來回跳（±150 mm），都在錨點半徑 500 mm 內
        ev = feed(DwellTracker(), 0, 30.0,
                  lambda ts: [blob(0, 1350 if round(ts / DT) % 2 else 1650)])
        self.assertEqual(len(alerts(ev)), 1)

    def test_alerted_object_moving_away_emits_cleared(self):
        # 停 35 秒後被拿走（1.5 m/s 往前移），離開錨點半徑就解除，之後一直移動不再警報
        tr = DwellTracker()
        feed(tr, 0, 35.0, lambda ts: [blob(0, 1500)])
        ev = feed(tr, 35.1, 55.0, lambda ts: [blob(0, 1500 + (ts - 35) * 150)])
        self.assertEqual([e.kind for e in ev], ["cleared"])
        self.assertAlmostEqual(ev[0].dwell_s, 38.4, delta=0.3)  # 到超出 500 mm 那一刻為止

    def test_flicker_under_lost_s_keeps_timer(self):
        tr = DwellTracker()
        ev = feed(tr, 0, 30.0, lambda ts: [] if 10 <= ts <= 11 else [blob(0, 1500)])
        self.assertEqual(len(alerts(ev)), 1)
        self.assertEqual(alerts(ev)[0].track_id, tr.tracks[0].id)
        self.assertEqual(len(tr.tracks), 1)

    def test_gone_after_lost_s_emits_cleared(self):
        tr = DwellTracker()
        feed(tr, 0, 35.0, lambda ts: [blob(0, 1500)])
        ev = feed(tr, 35.1, 37.0, lambda ts: [])
        self.assertEqual(ev, [])  # 2 秒內還留著
        ev = feed(tr, 37.1, 38.0, lambda ts: [])
        self.assertEqual([e.kind for e in ev], ["cleared"])
        self.assertAlmostEqual(ev[0].dwell_s, 35.0, delta=0.2)
        self.assertEqual(tr.tracks, [])

    def test_gone_without_alert_is_silent(self):
        tr = DwellTracker()
        feed(tr, 0, 10.0, lambda ts: [blob(0, 1500)])
        ev = feed(tr, 10.1, 15.0, lambda ts: [])
        self.assertEqual(ev, [])
        self.assertEqual(tr.tracks, [])

    def test_two_objects_independent(self):
        ev = feed(DwellTracker(), 0, 45.0,
                  lambda ts: [blob(30, 1500)] + ([blob(-30, 1500)] if ts >= 10 else []))
        a = alerts(ev)
        self.assertEqual(len(a), 2)
        self.assertNotEqual(a[0].track_id, a[1].track_id)
        self.assertAlmostEqual(a[1].ts - a[0].ts, 10.0, delta=0.2)

    def test_two_legs_merge_into_one(self):
        # 1500 mm 處左右各一隻腳，中心相距約 1500 × sin(9.5°) ≈ 250 mm
        ev = feed(DwellTracker(), 0, 30.0, lambda ts: [blob(4.75, 1500, 100), blob(-4.75, 1500, 100)])
        self.assertEqual(len(alerts(ev)), 1)

    def test_far_apart_blobs_not_merged(self):
        ev = feed(DwellTracker(), 0, 30.0, lambda ts: [blob(20, 1500), blob(-20, 1500)])
        self.assertEqual(len(alerts(ev)), 2)

    def test_time_going_backwards_resets(self):
        tr = DwellTracker()
        feed(tr, 0, 20.0, lambda ts: [blob(0, 1500)])
        ev = tr.update(0.0, [blob(0, 1500)])
        self.assertEqual(ev, [])
        self.assertEqual(len(tr.tracks), 1)
        self.assertEqual(tr.tracks[0].dwell(0.0), 0)

    def test_event_to_dict_fields(self):
        ev = feed(DwellTracker(), 0, 30.0, lambda ts: [blob(90, 2000, 300)])
        d = alerts(ev)[0].to_dict()
        self.assertEqual(d["kind"], "alert")
        for key in ("track_id", "ts", "since_ts", "dwell_s", "angle_deg", "distance_mm",
                    "width_mm", "x_mm", "y_mm"):
            self.assertIn(key, d)
        self.assertAlmostEqual(d["angle_deg"], 90, delta=0.5)
        self.assertAlmostEqual(d["distance_mm"], 2000, delta=5)
        self.assertAlmostEqual(d["y_mm"], 2000, delta=5)  # 左方 = +y
        self.assertIn("停留", alerts(ev)[0].describe())


class CliTest(unittest.TestCase):
    """CLI：重播錄影檔，背景 3 m，index 8–12 有一個 1 m 的物體一直不動。"""

    def setUp(self):
        from background import BackgroundModel
        self.bg = BackgroundModel([3000] * 20, -5.0, 0.5)
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "rec.jsonl"
        ranges = [3000] * 8 + [1000] * 5 + [3000] * 7
        with open(self.path, "w", encoding="utf-8") as f:
            for k in range(351):  # 0～35 秒
                f.write(json.dumps({"ts": 1000 + k * DT, "angle_min": -5.0, "angle_step": 0.5,
                                    "ranges": ranges}) + "\n")

    def tearDown(self):
        self.dir.cleanup()

    def test_run_replays_file_and_prints_alert(self):
        out = io.StringIO()
        n = run(iter_file(self.path), self.bg, DwellTracker(), out=out)
        self.assertEqual(n, 1)
        self.assertIn("停留", out.getvalue())

    def test_run_json_outputs_json_lines(self):
        out = io.StringIO()
        run(iter_file(self.path), self.bg, DwellTracker(), as_json=True, out=out)
        rows = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
        self.assertEqual(rows[0]["kind"], "alert")
        self.assertAlmostEqual(rows[0]["distance_mm"], 1000, delta=5)

    def test_run_size_mismatch_raises_value_error(self):
        from background import BackgroundModel
        bg = BackgroundModel([3000] * 10, -5.0, 0.5)
        with self.assertRaises(ValueError):
            run(iter_file(self.path), bg, DwellTracker(), out=io.StringIO())


class SessionTest(unittest.TestCase):
    """TrackingSession：伺服器每圈呼叫，產生 tracks／events 欄位。背景 3 m，index 8–12 有 1 m 物體。"""

    OBJ = [3000] * 8 + [1000] * 5 + [3000] * 7
    EMPTY = [3000] * 20

    def setUp(self):
        from background import BackgroundModel
        self.dir = tempfile.TemporaryDirectory()
        self.bg_path = Path(self.dir.name) / "background.json"
        BackgroundModel([3000] * 20, -5.0, 0.5).save(self.bg_path)
        self.logs = []

    def tearDown(self):
        self.dir.cleanup()

    def session(self, path=None, **kw):
        return TrackingSession(path or self.bg_path, log=self.logs.append, **kw)

    def run_frames(self, s, t0, t1, ranges):
        out = None
        k = 0
        while round(t0 + k * DT, 6) <= t1 + 1e-9:
            out = s.fields(round(t0 + k * DT, 6), ranges)
            k += 1
        return out

    def test_missing_background_disables_and_logs_once(self):
        s = self.session(Path(self.dir.name) / "nope.json")
        self.assertEqual(self.run_frames(s, 0, 1.0, self.OBJ), {})
        self.assertEqual(len(self.logs), 1)
        self.assertIn("背景", self.logs[0])

    def test_reports_track_with_dwell(self):
        f = self.run_frames(self.session(), 0, 5.0, self.OBJ)
        self.assertEqual(f["dwell_limit"], 30.0)
        self.assertEqual(len(f["tracks"]), 1)
        t = f["tracks"][0]
        for key in ("id", "angle_deg", "distance_mm", "width_mm", "dwell_s", "alerted"):
            self.assertIn(key, t)
        self.assertAlmostEqual(t["dwell_s"], 5.0, delta=0.15)
        self.assertAlmostEqual(t["distance_mm"], 1000, delta=5)
        self.assertFalse(t["alerted"])
        self.assertEqual(f["events"], [])

    def test_alert_event_repeated_in_later_messages(self):
        s = self.session(dwell_s=1.0)
        self.run_frames(s, 0, 1.0, self.OBJ)
        for f in [s.fields(1.1 + k * DT, self.OBJ) for k in range(5)]:
            self.assertEqual([e["kind"] for e in f["events"]], ["alert"])
            self.assertTrue(f["tracks"][0]["alerted"])

    def test_events_capped(self):
        s = self.session(dwell_s=0.2, keep_events=3)
        ts = 0.0
        for _ in range(5):  # 停 0.5 秒（警報）→ 消失 2.5 秒（解除），重複 5 次 = 10 個事件
            self.run_frames(s, ts, ts + 0.5, self.OBJ)
            self.run_frames(s, ts + 0.6, ts + 3.0, self.EMPTY)
            ts += 3.1
        f = s.fields(ts, self.EMPTY)
        self.assertEqual(len(f["events"]), 3)
        self.assertEqual(f["events"][-1]["kind"], "cleared")  # 舊的在前、新的在後

    def test_size_mismatch_disables_without_raising(self):
        s = self.session()
        self.assertEqual(self.run_frames(s, 0, 1.0, [3000] * 30), {})
        self.assertEqual(sum("點數" in m for m in self.logs), 1)

    def test_reloads_when_background_file_changes(self):
        import os
        from background import BackgroundModel
        s = self.session()
        f = self.run_frames(s, 0, 3.0, self.OBJ)
        self.assertEqual(len(f["tracks"]), 1)
        # 新背景把 1 m 物體當成背景的一部分 → 重新載入後不再有追蹤
        BackgroundModel(self.OBJ, -5.0, 0.5).save(self.bg_path)
        st = os.stat(self.bg_path)
        os.utime(self.bg_path, (st.st_atime, st.st_mtime + 10))
        f = self.run_frames(s, 3.1, 6.0, self.OBJ)
        self.assertEqual(f["tracks"], [])
        self.assertTrue(any("重新載入" in m for m in self.logs))


if __name__ == "__main__":
    unittest.main()
