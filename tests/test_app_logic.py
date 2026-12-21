from __future__ import annotations

import unittest
from datetime import date, datetime
from unittest.mock import Mock, patch

from ticker.config import normalize_settings
from ticker.models import Quote, build_quote_defs
from ticker.ui.main_window import TREND_RETRY_BACKOFF_SECONDS, TickerApp


class _FakeLabel:
    def __init__(self) -> None:
        self.config_calls: list[dict] = []

    def config(self, **kwargs) -> None:
        self.config_calls.append(kwargs)

    @property
    def last_text(self) -> str | None:
        for call in reversed(self.config_calls):
            if "text" in call:
                return call["text"]
        return None


class _FakeRoot:
    def __init__(self) -> None:
        self.after_calls: list[tuple] = []

    def after(self, delay, callback) -> str:
        self.after_calls.append((delay, callback))
        return "job-1"

    def after_cancel(self, job) -> None:
        self.after_calls.clear()


class _FakeWidget:
    def __init__(self) -> None:
        self.destroyed = False

    def winfo_exists(self) -> bool:
        return not self.destroyed

    def destroy(self) -> None:
        self.destroyed = True


class TickerAppLogicTests(unittest.TestCase):
    def _make_stub_app(self) -> TickerApp:
        app = TickerApp.__new__(TickerApp)
        app.settings = normalize_settings({})
        app.quote_defs = build_quote_defs(app.settings["sina_codes"])
        app.root = _FakeRoot()  # type: ignore[assignment]
        app.rows = {}
        app.bg_widgets = []
        app.text_widgets = []
        app.muted_widgets = []
        app.latest_quotes = []
        app.sina_trends = {}
        app.trend_due = {}
        app.trend_days = {}
        app.quote_revision = 0
        app.local_trends = {}
        app.local_trend_starts = {}
        app.last_observations = {}
        app.refreshing = True
        app.refresh_pending = False
        app.refresh_job = None
        app.locked = False
        app.closing = False
        app.status_label = _FakeLabel()  # type: ignore[assignment]
        app.updated_label = _FakeLabel()  # type: ignore[assignment]
        app.latency_label = _FakeLabel()  # type: ignore[assignment]
        return app

    def test_apply_quotes_preserves_elapsed_ms_with_local_fallback_trend(self) -> None:
        app = self._make_stub_app()
        sge_quote = Quote("沪金99", "SGE_AU9999", price=785.5, change=1.2, percent=0.15)
        app.apply_quotes({"cn": sge_quote}, {}, [], {}, 0, 142)
        # Must show actual HTTP latency in ms, never overwritten by local fallback seconds.
        self.assertEqual(app.latency_label.last_text, "142ms")
        self.assertEqual(sge_quote.trend, [785.5])
        self.assertGreaterEqual(sge_quote.trend_progress, 0.04)

    def test_apply_quotes_keeps_cached_trend_on_transient_failure_with_short_backoff(self) -> None:
        app = self._make_stub_app()
        app.sina_trends["sh"] = ([3300.0, 3310.0], 0.5)
        app.settings.update(quote_visible=["sh"], refresh_seconds=600)
        today = date(2026, 5, 29)
        app.trend_days["sh"] = today
        quote = Quote("上证指数", "sh000001", price=3320, observed_at=datetime(2026, 5, 29, 13, 2))
        with patch("ticker.ui.main_window.time.monotonic", return_value=5000):
            app.apply_quotes({"sh": quote}, {}, ["sh"], {"sh": today}, 0, 80)
        # Existing cached trend must remain intact.
        self.assertEqual(app.sina_trends["sh"], ([3300.0, 3310.0], 0.5))
        self.assertEqual(quote.trend, [3300, 3310, 3320])
        self.assertEqual(app.root.after_calls[-1][0], TREND_RETRY_BACKOFF_SECONDS * 1000)

    def _run_fetch(self, app):
        app._schedule_ui = lambda callback: callback()
        app.fetch_in_background([], set(), ["sh"], app.quote_defs, app.trend_days.copy(),
                                app.trend_due.copy(), app.quote_revision)

    def test_new_trading_day_invalidates_cache_before_first_new_kline(self) -> None:
        app = self._make_stub_app()
        app.settings["quote_visible"] = ["sh"]
        app.sina_trends["sh"] = ([3300, 3310], 1.0)
        app.trend_days["sh"] = date(2026, 5, 29)
        app.trend_due["sh"] = float("inf")
        app.local_trends["sh"] = [3310]
        app.local_trend_starts["sh"] = datetime(2026, 5, 29, 15)
        fields = ["上证指数", "3322", "3310", "3325"] + [""] * 26 + ["2026-06-01", "09:31:00"]
        ticks = 'var hq_str_sh000001="' + ",".join(fields) + '";'
        previous = '{"result":{"data":[{"day":"2026-05-29 15:00:00","close":3310}]}}'
        with patch("ticker.sina_api.http_get", side_effect=[ticks, previous]) as request:
            self._run_fetch(app)
        self.assertEqual(request.call_count, 2)
        self.assertNotIn("sh", app.sina_trends)
        quote = dict(app.latest_quotes)["sh"]
        self.assertEqual(quote.trend, [3325])
        self.assertLess(quote.trend_progress, 0.05)

    def test_trend_exception_preserves_price_and_allows_manual_retry(self) -> None:
        app = self._make_stub_app()
        app.settings["quote_visible"] = ["sh"]
        quote = Quote("指数", "sh000001", price=3320)
        with patch("ticker.ui.main_window.fetch_sina_quotes", return_value={"sh": quote}), \
             patch("ticker.ui.main_window.fetch_sina_trends", side_effect=ValueError("malformed")):
            self._run_fetch(app)
        self.assertFalse(app.refreshing)
        self.assertEqual(quote.trend, [3320])
        self.assertTrue(app.root.after_calls)
        with patch("ticker.ui.main_window.threading.Thread") as thread:
            app.refresh()
            thread.return_value.start.assert_called_once()

    def test_render_exception_does_not_lock_refresh(self) -> None:
        app = self._make_stub_app()
        app.update_row = Mock(side_effect=RuntimeError("failed to draw"))
        with self.assertRaises(RuntimeError):
            app.apply_quotes({"sh": Quote("指数", "sh000001", 3310)}, {}, [], {}, 0, 10)
        self.assertFalse(app.refreshing)
        self.assertTrue(app.root.after_calls)

    def test_sge_time_uses_separate_sessions_and_freezes_on_repeated_quotes(self) -> None:
        app = self._make_stub_app()

        def tick(stamp, price):
            quote = Quote("沪金99", "SGE_AU9999", price, observed_at=datetime.fromisoformat(stamp))
            app.attach_trend("cn", quote)
            return quote

        tick("2026-05-28 23:59", 780)
        self.assertEqual(tick("2026-05-29 00:05", 781).trend, [780, 781])
        self.assertEqual(tick("2026-05-29 02:30", 782).trend_progress, 1)
        self.assertEqual(tick("2026-05-29 02:30", 782).trend, [780, 781, 782])
        opened = tick("2026-05-29 09:00", 783)
        self.assertEqual(opened.trend, [783])
        self.assertLess(opened.trend_progress, 0.05)
        self.assertAlmostEqual(tick("2026-05-29 11:00", 784).trend_progress, 120 / 390)
        self.assertEqual(tick("2026-05-29 15:30", 785).trend_progress, 1)
        self.assertEqual(tick("2026-05-29 20:00", 786).trend, [786])

    def test_fx_quote_uses_fx_decimals_separately_from_price_decimals(self) -> None:
        app = self._make_stub_app()
        fx_quote = Quote("日元汇率", "fx_sjpycny", price=0.0468, decimals=4)
        gold_quote = Quote("纽约金", "hf_GC", price=3350.5, decimals=2)
        self.assertEqual(app._quote_decimals(fx_quote), 4)
        self.assertEqual(app._quote_decimals(gold_quote), 2)

    def test_sync_quote_rows_destroys_removed_quote_widgets_and_caches(self) -> None:
        app = self._make_stub_app()
        fake_row = _FakeWidget()
        fake_name = _FakeWidget()
        app.rows["custom:sh600519"] = {"row": fake_row, "name": fake_name}  # type: ignore[dict-item]
        app.bg_widgets.append(fake_row)  # type: ignore[arg-type]
        app.text_widgets.append(fake_name)  # type: ignore[arg-type]
        app.sina_trends["custom:sh600519"] = ([1500.0], 0.5)
        app.local_trends["custom:sh600519"] = [1500.0]
        app.local_trend_starts["custom:sh600519"] = datetime.now()
        # Simulate custom quote deleted from quote_defs, and avoid creating real Tk widgets for presets.
        app.quote_defs = {}
        app.sync_quote_rows()

        self.assertTrue(fake_row.destroyed)
        self.assertNotIn("custom:sh600519", app.rows)
        self.assertNotIn(fake_row, app.bg_widgets)
        self.assertNotIn(fake_name, app.text_widgets)
        self.assertNotIn("custom:sh600519", app.sina_trends)
        self.assertNotIn("custom:sh600519", app.local_trends)

    def test_old_request_cannot_recreate_removed_preset(self) -> None:
        app = self._make_stub_app()
        app.quote_defs = {"sh": app.quote_defs["sh"]}
        app.settings["removed_preset_keys"] = ["sh"]
        app.rows["sh"] = {"row": _FakeWidget()}
        old = Quote("上证指数", "sh000001", 3330)
        app.latest_quotes = [("sh", old)]
        app.trend_days["sh"] = date.today()
        app.trend_due["sh"] = 123
        app.sync_quote_rows()
        app.refresh = Mock()
        app.apply_quotes({"sh": old}, {"sh": ([3330], 1)}, ["sh"], {"sh": date.today()}, 0, 20)
        app.refresh.assert_called_once()
        for cache in (app.trend_days, app.trend_due, app.local_trends, app.sina_trends):
            self.assertNotIn("sh", cache)
        self.assertEqual(app.latest_quotes, [])

    def test_request_close_respects_lock_state(self) -> None:
        app = self._make_stub_app()
        closed = []
        app.close = lambda: closed.append(True)  # type: ignore[method-assign]
        app.locked = True
        app.request_close()
        self.assertEqual(closed, [])
        app.locked = False
        app.request_close()
        self.assertEqual(closed, [True])

    def test_write_failure_still_cancels_callbacks_and_closes_both_layers(self) -> None:
        app = self._make_stub_app()
        app.root = Mock()
        app.bg_root = Mock()
        app.settings_dialog = Mock()
        app.refresh_job = "refresh"
        app.layer_sync_job = "layer"
        with patch("ticker.ui.main_window.save_settings", side_effect=PermissionError("read only")):
            self.assertFalse(app.persist_settings())
            self.assertEqual(app.latency_label.last_text, "设置未保存")
            app.close()
            app.close()
        app.root.destroy.assert_called_once()
        app.bg_root.destroy.assert_called_once()
        app.settings_dialog.close_if_open.assert_called_once()
        self.assertEqual(app.root.after_cancel.call_count, 2)


if __name__ == "__main__":
    unittest.main()
