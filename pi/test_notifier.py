"""LLM 通報的單元測試（不需要 Ollama、不需要光達）。執行：python -m unittest test_notifier -v"""

import io
import json
import tempfile
import time
import unittest
from pathlib import Path

from notifier import (EventFilter, Notifier, TelegramSender, build_context, build_messages, direction_label,
                      format_telegram, has_simplified, load_env, run_events, run_frames, size_hint,
                      template_message, zone_of)

T0 = time.mktime((2026, 12, 8, 15, 30, 37, 0, 0, -1))  # 本地時間 2026-12-08 15:30:37


def alert(track_id=10, ts=T0, angle=0.2, dist=1930, width=401, dwell=30.0, kind="alert"):
    return {"kind": kind, "track_id": track_id, "ts": ts, "since_ts": ts - dwell, "dwell_s": dwell,
            "angle_deg": angle, "distance_mm": dist, "width_mm": width, "x_mm": 0, "y_mm": 0}


class FakeOllama:
    """記下送出的請求，回傳設定好的文字；reply 是 Exception 就丟出去。"""

    def __init__(self, reply: "str | Exception" = "【警報】正前方約 1.9 公尺有接近人體寬度的物體停留 30 秒，請留意。"):
        self.reply = reply
        self.calls = []

    def __call__(self, url, payload, timeout):
        self.calls.append((url, payload))
        if isinstance(self.reply, Exception):
            raise self.reply
        return {"message": {"role": "assistant", "content": self.reply}, "done": True}


class TestLabels(unittest.TestCase):
    def test_direction_front_left_right(self):
        self.assertEqual(direction_label(0.2), "正前方")
        self.assertEqual(direction_label(-14), "正前方")
        self.assertEqual(direction_label(45), "左前方")
        self.assertEqual(direction_label(-45), "右前方")
        self.assertEqual(direction_label(90), "左側")
        self.assertEqual(direction_label(-90), "右側")
        self.assertEqual(direction_label(115), "左後方")
        self.assertEqual(direction_label(-111), "右後方")

    def test_size_hint_person_width(self):
        self.assertIn("人", size_hint(401))
        self.assertIn("小", size_hint(100))
        self.assertIn("大", size_hint(1200))

    def test_zone_by_angle_and_distance(self):
        zones = [{"name": "門口", "from_deg": -20, "to_deg": 20, "max_mm": 2500},
                 {"name": "置物櫃前", "from_deg": 30, "to_deg": 80}]
        self.assertEqual(zone_of(0.2, 1930, zones), "門口")
        self.assertIsNone(zone_of(0.2, 3000, zones))     # 超出 max_mm
        self.assertEqual(zone_of(60, 4000, zones), "置物櫃前")  # 沒設 max_mm 不限距離
        self.assertIsNone(zone_of(-60, 1000, zones))
        self.assertIsNone(zone_of(0, 1000, None))


class TestEventFilter(unittest.TestCase):
    def test_first_frame_events_are_old(self):
        """剛連上時帶的 events 是之前發生的，不重報。"""
        f = EventFilter()
        self.assertEqual(f.new_events({"events": [alert(1)]}), [])

    def test_new_event_reported_once(self):
        f = EventFilter()
        f.new_events({"events": [alert(1)]})
        e2 = alert(2, ts=T0 + 5)
        self.assertEqual(f.new_events({"events": [alert(1), e2]}), [e2])
        self.assertEqual(f.new_events({"events": [alert(1), e2]}), [])  # 每筆都帶最近 10 個，不能重報

    def test_cleared_same_track_is_new(self):
        f = EventFilter()
        f.new_events({"events": [alert(1)]})
        c = alert(1, ts=T0 + 40, kind="cleared", dwell=70)
        self.assertEqual(f.new_events({"events": [alert(1), c]}), [c])

    def test_frame_without_tracking(self):
        """樹莓派沒載入背景時不帶 events 欄位。"""
        f = EventFilter()
        f.new_events({"ranges": []})
        self.assertEqual(f.new_events({"ranges": []}), [])


class TestContext(unittest.TestCase):
    def test_alert_context(self):
        ctx = build_context(alert())
        self.assertEqual(ctx["kind"], "alert")
        self.assertEqual(ctx["time"], "15:30:37")
        self.assertEqual(ctx["period"], "下午")
        self.assertEqual(ctx["direction"], "正前方")
        self.assertEqual(ctx["distance_m"], 1.93)
        self.assertEqual(ctx["width_cm"], 40)
        self.assertEqual(ctx["dwell_s"], 30)
        self.assertIsNone(ctx["zone"])
        self.assertEqual(ctx["repeat"], 1)

    def test_repeat_counts_same_place(self):
        """同一個區域（沒設區域就用方位）先前已有警報，repeat 累加。"""
        history = [build_context(alert(1, ts=T0 - 600)), build_context(alert(2, ts=T0 - 300, angle=-90))]
        ctx = build_context(alert(3), history=history)
        self.assertEqual(ctx["repeat"], 2)

    def test_template_alert_and_cleared(self):
        a = template_message(build_context(alert()))
        self.assertIn("正前方", a)
        self.assertIn("1.93", a)
        self.assertIn("30 秒", a)
        c = template_message(build_context(alert(kind="cleared", dwell=75)))
        self.assertIn("解除", c)
        self.assertIn("75 秒", c)

    def test_messages_contain_facts_and_rules(self):
        msgs = build_messages(build_context(alert()))
        self.assertEqual(msgs[0]["role"], "system")
        self.assertIn("繁體中文", msgs[0]["content"])
        user = msgs[-1]["content"]
        for fact in ("正前方", "1.93", "30", "15:30:37"):
            self.assertIn(fact, user)

    def test_repeat_only_mentioned_after_first(self):
        """第 1 次不給「第幾次」，LLM 才不會寫出「同一地點第 1 次」。"""
        first = build_messages(build_context(alert()))[-1]["content"]
        self.assertNotIn("第幾次", first)
        second = build_messages(build_context(alert(2), history=[build_context(alert(1, ts=T0 - 60))]))[-1]["content"]
        self.assertIn("同地點第幾次警報：2", second)

    def test_zone_replaces_direction_in_messages(self):
        """有區域就不給方位，避免 LLM 寫出「左側走道左前方」。"""
        user = build_messages(build_context(alert(), zones=[{"name": "門口", "from_deg": -20, "to_deg": 20}]))[-1]["content"]
        self.assertIn("門口", user)
        self.assertNotIn("正前方", user)
        self.assertNotIn("°", user)


class TestSimplified(unittest.TestCase):
    def test_detects_simplified(self):
        self.assertTrue(has_simplified("正前方有物体停留，请注意"))
        self.assertFalse(has_simplified("正前方有物體停留，請注意"))


class TestNotifier(unittest.TestCase):
    def test_llm_text_used(self):
        fake = FakeOllama()
        n = Notifier(model="qwen2.5:7b", post=fake)
        rec = n.notify(alert())
        self.assertEqual(rec["source"], "llm")
        self.assertEqual(rec["text"], fake.reply)
        url, payload = fake.calls[0]
        self.assertTrue(url.endswith("/api/chat"))
        self.assertEqual(payload["model"], "qwen2.5:7b")
        self.assertFalse(payload["stream"])

    def test_cleared_uses_template_without_llm(self):
        """解除只要一句固定句型，不呼叫 LLM，也不算錯誤。"""
        fake = FakeOllama()
        rec = Notifier(post=fake).notify(alert(kind="cleared", dwell=75))
        self.assertEqual(fake.calls, [])
        self.assertEqual(rec["source"], "template")
        self.assertNotIn("error", rec)
        self.assertIn("75 秒", rec["text"])

    def test_cleared_uses_alert_place(self):
        """實機 12-08：人在左前方停留後往右走掉，解除事件的最後位置在右前方；解除要講當初停留的地方。"""
        n = Notifier(post=FakeOllama())
        n.notify(alert(1, angle=18.3, dist=700))
        rec = n.notify(alert(1, ts=T0 + 10, kind="cleared", angle=-30, dist=900, dwell=40))
        self.assertIn("左前方", rec["text"])
        self.assertNotIn("右前方", rec["text"])

    def test_first_time_phrase_removed(self):
        """資料沒給「第幾次」，7B 仍會寫「同一地點第 1 次」，程式直接刪掉。"""
        rec = Notifier(post=FakeOllama("正前方 1.93 公尺處停留 30 秒，建議前往確認。同一地點第 1 次。")).notify(alert())
        self.assertEqual(rec["text"], "正前方 1.93 公尺處停留 30 秒，建議前往確認。")
        rec = Notifier(post=FakeOllama("入口停留 30 秒，這是同一地點第一次警報，請確認。")).notify(alert())
        self.assertEqual(rec["text"], "入口停留 30 秒，請確認。")
        # 實機 12-08：服務剛重啟、其實是第 1 次，LLM 卻寫「第二次」
        rec = Notifier(post=FakeOllama("左側，距離光達0.83公尺，停留30秒。建議前往確認。同一地點第二次。")).notify(alert())
        self.assertEqual(rec["text"], "左側，距離光達0.83公尺，停留30秒。建議前往確認。")

    def test_real_repeat_phrase_kept(self):
        n = Notifier(post=FakeOllama("入口停留 30 秒，請確認。同一地點第 2 次。"))
        n.notify(alert(1, ts=T0 - 60))
        self.assertIn("第 2 次", n.notify(alert(2))["text"])

    def test_llm_text_collapsed_to_one_line(self):
        rec = Notifier(post=FakeOllama("左側走道停留 30 秒。\n\n建議前往確認。")).notify(alert())
        self.assertEqual(rec["text"], "左側走道停留 30 秒。建議前往確認。")

    def test_fallback_when_ollama_down(self):
        n = Notifier(post=FakeOllama(OSError("connection refused")))
        rec = n.notify(alert())
        self.assertEqual(rec["source"], "template")
        self.assertIn("正前方", rec["text"])
        self.assertIn("connection refused", rec["error"])

    def test_fallback_when_simplified(self):
        n = Notifier(post=FakeOllama("正前方有物体停留 30 秒，请注意。"))
        rec = n.notify(alert())
        self.assertEqual(rec["source"], "template")
        self.assertIn("簡體", rec["error"])

    def test_fallback_when_empty_or_too_long(self):
        self.assertEqual(Notifier(post=FakeOllama("  ")).notify(alert())["source"], "template")
        self.assertEqual(Notifier(post=FakeOllama("警" * 300)).notify(alert())["source"], "template")

    def test_history_feeds_repeat(self):
        fake = FakeOllama()
        n = Notifier(post=fake)
        n.notify(alert(1, ts=T0 - 600))
        rec = n.notify(alert(2))
        self.assertEqual(rec["context"]["repeat"], 2)
        n.notify(alert(2, ts=T0 + 10, kind="cleared"))  # 解除不算一次警報
        self.assertEqual(len(fake.calls), 2)              # 解除不呼叫 LLM
        self.assertEqual(n.notify(alert(3, ts=T0 + 20))["context"]["repeat"], 3)


class FakeClock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


class TestOllamaBackoff(unittest.TestCase):
    def test_skip_llm_after_failure_then_retry(self):
        """電腦關機時不要每則都等逾時：失敗後 retry_s 秒內直接用固定句型，之後再試。"""
        fake, clock = FakeOllama(OSError("No route to host")), FakeClock()
        n = Notifier(post=fake, clock=clock, retry_s=60)
        n.notify(alert(1))
        self.assertEqual(len(fake.calls), 1)
        clock.t += 30
        rec = n.notify(alert(2, ts=T0 + 30))
        self.assertEqual(len(fake.calls), 1)          # 沒有再呼叫
        self.assertEqual(rec["source"], "template")
        self.assertIn("不重試", rec["error"])
        fake.reply = "正前方停留 30 秒，請確認。"       # 電腦開機了
        clock.t += 31
        rec = n.notify(alert(3, ts=T0 + 61))
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual(rec["source"], "llm")

    def test_probe_failure_skips_llm(self):
        """電腦關機時防火牆不回應，chat 要等到逾時；先用短探測，探不到就直接用固定句型。"""
        fake = FakeOllama()
        n = Notifier(post=fake, probe=lambda: False)
        rec = n.notify(alert())
        self.assertEqual(fake.calls, [])
        self.assertEqual(rec["source"], "template")
        self.assertIn("連不上", rec["error"])
        self.assertFalse(n.warmup())
        self.assertEqual(fake.calls, [])

    def test_probe_ok_calls_llm(self):
        fake = FakeOllama()
        self.assertEqual(Notifier(post=fake, probe=lambda: True).notify(alert())["source"], "llm")

    def test_warmup_failure_starts_backoff(self):
        fake, clock = FakeOllama(OSError("refused")), FakeClock()
        n = Notifier(post=fake, clock=clock)
        self.assertFalse(n.warmup())
        n.notify(alert())
        self.assertEqual(len(fake.calls), 1)          # 只有 warmup 那次


class FakeTelegramPost:
    def __init__(self, fail=None):
        self.fail = fail
        self.calls = []

    def __call__(self, url, data, timeout):
        self.calls.append((url, data))
        if self.fail:
            raise self.fail
        return {"ok": True}


class TestTelegram(unittest.TestCase):
    def test_load_env(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "telegram.env"
            p.write_text("# 註解\nTELEGRAM_TOKEN=123:abc\n\nTELEGRAM_CHAT_ID=1, 2\n", encoding="utf-8")
            self.assertEqual(load_env(p), {"TELEGRAM_TOKEN": "123:abc", "TELEGRAM_CHAT_ID": "1, 2"})

    def test_format_alert_and_cleared(self):
        n = Notifier(post=FakeOllama())
        a = format_telegram(n.notify(alert()))
        self.assertTrue(a.startswith("🚨"))
        self.assertIn("15:30:37", a)
        self.assertIn("正前方約 1.9 公尺", a)
        c = format_telegram(n.notify(alert(kind="cleared", dwell=75)))
        self.assertTrue(c.startswith("✅"))
        self.assertNotIn("【解除】", c)                 # 標題已經寫了，不重複
        self.assertIn("75 秒", c)

    def test_send_to_every_chat(self):
        post = FakeTelegramPost()
        tg = TelegramSender("123:abc", ["11", "22"], post=post)
        self.assertEqual(tg.send("hi"), [])
        self.assertEqual([c[0] for c in post.calls], ["https://api.telegram.org/bot123:abc/sendMessage"] * 2)
        self.assertEqual([c[1]["chat_id"] for c in post.calls], ["11", "22"])
        self.assertEqual(post.calls[0][1]["text"], "hi")

    def test_send_failure_does_not_raise(self):
        tg = TelegramSender("123:abc", ["11"], post=FakeTelegramPost(OSError("network down")))
        errors = tg.send("hi")
        self.assertEqual(len(errors), 1)
        self.assertIn("network down", errors[0])
        self.assertNotIn("123:abc", errors[0])        # 錯誤訊息不能洩漏 token

    def test_from_env(self):
        tg = TelegramSender.from_env({"TELEGRAM_TOKEN": "123:abc", "TELEGRAM_CHAT_ID": "1, 2"})
        self.assertEqual(tg.chat_ids, ["1", "2"])

    def test_run_events_pushes_to_telegram(self):
        post = FakeTelegramPost()
        lines = [json.dumps(alert(1)), json.dumps(alert(1, ts=T0 + 45, kind="cleared", dwell=75))]
        run_events(lines, Notifier(post=FakeOllama()), out=io.StringIO(), telegram=TelegramSender("t:k", ["1"], post=post))
        self.assertEqual(len(post.calls), 2)


class TestWarmup(unittest.TestCase):
    def test_warmup_ok_and_fail(self):
        self.assertTrue(Notifier(post=FakeOllama("好")).warmup())
        self.assertFalse(Notifier(post=FakeOllama(OSError("refused"))).warmup())


class TestRunFrames(unittest.TestCase):
    def test_only_new_events_notified(self):
        e1, e2 = alert(1), alert(2, ts=T0 + 5)
        frames = [{"events": [e1]}, {"events": [e1, e2]}, {"events": [e1, e2]}, {"ranges": []}]
        fake = FakeOllama()
        out, log = io.StringIO(), io.StringIO()
        n = run_frames(frames, Notifier(post=fake), out=out, log=log)
        self.assertEqual(n, 1)
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(json.loads(log.getvalue())["track_id"], 2)


class TestRunEvents(unittest.TestCase):
    def test_reads_jsonl_prints_and_logs(self):
        lines = [json.dumps(alert(1)), "", "not json", json.dumps(alert(1, ts=T0 + 45, kind="cleared", dwell=75))]
        out, log = io.StringIO(), io.StringIO()
        n = run_events(lines, Notifier(post=FakeOllama()), out=out, log=log)
        self.assertEqual(n, 2)
        self.assertEqual(out.getvalue().count("[通報]"), 2)
        recs = [json.loads(l) for l in log.getvalue().splitlines()]
        self.assertEqual([r["kind"] for r in recs], ["alert", "cleared"])


if __name__ == "__main__":
    unittest.main()
