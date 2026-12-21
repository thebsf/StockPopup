from __future__ import annotations

import json
import unittest
from datetime import date, datetime
from unittest.mock import patch

from ticker import sina_api
from ticker.models import Quote, build_quote_defs


class SinaApiTests(unittest.TestCase):
    def test_normalize_sina_code_variants(self) -> None:
        cases = {
            "NKY": "znb_NKY",
            "HSKTECH": "rt_hkHSTECH",
            "HSTECH": "rt_hkHSTECH",
            "US.AAPL": "gb_aapl",
            "US.$IXIC": "gb_ixic",
            "HK.00700": "rt_hk00700",
            "SGE.AU9999": "SGE_AU9999",
            "AU9999": "SGE_AU9999",
            "HF.GC": "hf_GC",
            "NF.RB0": "nf_RB0",
            "FX.USDCNY": "fx_usdcny",
            "600519": "sh600519",
            "000001": "sz000001",
            "300750": "sz300750",
            "920001": "bj920001",
            "CN.688981": "sh688981",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(sina_api.normalize_sina_code(raw), expected)

    def test_parse_sina_assignments(self) -> None:
        text = (
            'var hq_str_hf_GC="3350.50, ,3350.0,3351.0,3360.0,3340.0,10:00:00,3340.50,3345.0,0,0,0,2026-05-27,COMEX黄金";\n'
            'var hq_str_sh000001="上证指数,3380.00,3370.00,3390.50,3395.00,3375.00";\n'
        )
        parsed = sina_api.parse_sina_assignments(text)
        self.assertIn("hf_GC", parsed)
        self.assertIn("sh000001", parsed)
        self.assertEqual(parsed["hf_GC"][0], "3350.50")
        self.assertEqual(parsed["sh000001"][3], "3390.50")

    def test_invalid_custom_codes_cannot_corrupt_batch_url(self) -> None:
        invalid = ["US.苹果", "gb_苹果", "fx_x&list=bad", "hf_GC,sh000001", "US.$", "hk#", "gb_"]
        for code in invalid:
            self.assertEqual(sina_api.normalize_sina_code(code), "", code)
        payload = 'var hq_str_sh000001="上证指数,3300,3300,3320";var hq_str_gb_aapl="苹果,200,0";'
        with patch.object(sina_api, "http_get", return_value=payload) as request:
            quotes = sina_api.fetch_sina_quotes([*invalid, "US.AAPL"])
        url = request.call_args.args[0]
        self.assertTrue(url.isascii())
        self.assertNotIn("&", url)
        self.assertEqual(quotes["sh"].price, 3320)
        self.assertEqual(quotes["custom:gb_aapl"].price, 200)

    def test_resolution_rejects_empty_assignments_and_keeps_valid_suggestions(self) -> None:
        def response(url, *args):
            symbol = url.split("=")[-1]
            body = "苹果,200,0" if symbol == "gb_aapl" else ""
            return f'var hq_str_{symbol}="{body}";'

        with patch.object(sina_api, "http_get", side_effect=response), \
             patch.object(sina_api, "fetch_sina_suggestions", return_value=[]):
            self.assertEqual(sina_api.resolve_sina_codes("US.苹果,UNKNOWN123,US.AAPL"), ["gb_aapl"])
            self.assertFalse(sina_api.quote_symbol_has_data("znb_UNKNOWN123"))
            self.assertEqual(sina_api.resolve_sina_code("US.UNKNOWN123"), "")

    def test_preset_names_and_spot_forex_alias(self) -> None:
        with patch.object(sina_api, "quote_symbol_has_data", side_effect=lambda code: code == "fx_susdcny"):
            self.assertEqual(sina_api.resolve_sina_codes("沪金99,沪金 99,FX.USDCNY"),
                             ["SGE_AU9999", "fx_susdcny"])

    def test_single_malformed_trend_is_isolated(self) -> None:
        with patch.object(sina_api, "http_get", return_value='{"result":null}'):
            self.assertEqual(sina_api.fetch_sina_trends(["sh"], build_quote_defs()), {})

    def test_other_markets_reject_previous_close_at_open(self) -> None:
        stamp = datetime(2026, 6, 1, 9, 31)
        payloads = {
            "rt_hkHSTECH": 'var _data=([{"m":"16:00:00","p":100}]);',
            "gb_ixic": 'var _data=({"minline_1":[{"first_min":["2026-05-29","09:30:00",0,100]}]});',
            "nf_RB0": 'var _data=([["09:30",100,0,0,0,0,"2026-05-29"]]);',
            "hf_GC": 'var _data=({"minLine_1d":[["09:30",100,"2026-05-29 09:30:00"]]});',
            "znb_NKY": '{"result":{"data":[["08:00",100,0,0,"2026-05-29"]]}}',
        }
        for symbol, payload in payloads.items():
            key = "custom:" + symbol
            with self.subTest(symbol=symbol), patch.object(sina_api, "http_get", return_value=payload):
                self.assertEqual(sina_api.fetch_sina_trends([key], build_quote_defs([symbol]), {key: stamp}), {})

    def test_us_market_uses_regular_session_date_across_new_year(self) -> None:
        values = [""] * 26
        values[1], values[3], values[25] = "200", "2027-01-01 05:05:00", "Dec 31 04:00PM EST"
        quote = sina_api.parse_sina_us(values, "gb_aapl")
        self.assertEqual(quote.observed_at, datetime(2026, 12, 31, 16))

    def test_fx_and_sge_read_source_times_and_fx_rejects_previous_day(self) -> None:
        fx = ["10:04:00"] + [""] * 7 + ["7.1"] + [""] * 8 + ["2026-06-01"]
        observed = sina_api.parse_sina_fx(fx, "汇率", "fx_susdcny").observed_at
        self.assertEqual(observed, datetime(2026, 6, 1, 10, 4))
        sge = [""] * 18
        sge[3], sge[16] = "780", "2026-06-01 09:00:30"
        self.assertEqual(sina_api.parse_sina_sge(sge, "", "SGE_AU9999").observed_at,
                         datetime(2026, 6, 1, 9, 0, 30))
        previous = 'var _data=([{"d":"2026-05-29 23:59:00","c":7.21}]);'
        with patch.object(sina_api, "http_get", return_value=previous):
            self.assertEqual(sina_api.fetch_sina_forex_intraday_trend("fx_susdcny", observed.date()), ([], 0))
            series, progress = sina_api.fetch_sina_forex_intraday_trend("fx_susdcny", date(2026, 5, 29))
            self.assertEqual(series, [7.21])
            self.assertGreater(progress, 0.99)

    def test_parsers_and_direction_consistency(self) -> None:
        # Global future
        gc_vals = ["3350.50", "", "", "", "", "", "10:00:00", "3340.50", "", "", "", "", "2026-05-27", "COMEX黄金"]
        gc = sina_api.parse_sina_global_future(gc_vals, "纽约金", "hf_GC", "USD/oz")
        self.assertAlmostEqual(gc.price, 3350.50)
        self.assertAlmostEqual(gc.change, 10.0)
        self.assertEqual(gc.direction, "up")

        # SGE: direction follows percent (displayed value) when percent is present
        sge_vals = [""] * 18
        sge_vals[1] = "Au99.99"
        sge_vals[3] = "785.20"
        sge_vals[9] = "780.00"
        sge_vals[17] = "-0.12%"
        sge = sina_api.parse_sina_sge(sge_vals, "沪金99", "SGE_AU9999")
        self.assertAlmostEqual(sge.price, 785.20)
        self.assertAlmostEqual(sge.percent, -0.12)
        self.assertEqual(sge.direction, "down")

        # FX preserves 4 decimals
        fx_vals = ["10:00:00", "7.2400", "7.2410", "7.2500", "0", "7.2450", "7.2520", "7.2380", "7.2435", "美元人民币", "-0.09"]
        fx = sina_api.parse_sina_fx(fx_vals, "美元汇率", "fx_susdcny")
        self.assertEqual(fx.decimals, 4)
        self.assertAlmostEqual(fx.price, 7.2435)
        self.assertEqual(fx.direction, "down")

        # Index, A-stock, HK, US, Inner future, Global index
        idx = sina_api.parse_sina_index(["上证指数", "3380", "3370", "3390"], "上证指数", "sh000001")
        self.assertAlmostEqual(idx.change, 20.0)

        a_stk = sina_api.parse_sina_a_stock(["贵州茅台", "1500", "1490", "1510"], "sh600519")
        self.assertEqual(a_stk.name, "贵州茅台")
        self.assertEqual(a_stk.direction, "up")

        hk = sina_api.parse_sina_hk(["TENCENT", "腾讯控股", "500", "495", "505", "490", "502.5", "7.5", "1.52"], "rt_hk00700")
        self.assertEqual(hk.name, "腾讯控股")
        self.assertAlmostEqual(hk.price, 502.5)

        us = sina_api.parse_sina_us(["苹果", "210.50", "-1.20", "", "-2.56"], "gb_aapl")
        self.assertEqual(us.direction, "down")

        nf = sina_api.parse_sina_inner_future(["螺纹钢", "", "", "", "", "", "3200", "", "", "", "3180"], "nf_RB0", "nf_RB0")
        self.assertAlmostEqual(nf.change, 20.0)

        gi = sina_api.parse_sina_global_index(["日经225", "38500.0", "250.0", "0.65"], "znb_NKY")
        self.assertEqual(gi.direction, "up")

    def test_quote_trend_type_skips_sge(self) -> None:
        self.assertIsNone(sina_api.quote_trend_type("SGE_AU9999"))
        self.assertEqual(sina_api.quote_trend_type("sh000001"), ("cn", "sh000001"))
        self.assertEqual(sina_api.quote_trend_type("hf_GC"), ("global", "GC"))
        self.assertEqual(sina_api.quote_trend_type("gb_ixic"), ("us", ".IXIC"))
        self.assertEqual(sina_api.quote_trend_type("gb_aapl"), ("us", "AAPL"))
        self.assertEqual(sina_api.quote_trend_type("fx_susdcny"), ("forex", "fx_susdcny"))
        self.assertEqual(sina_api.quote_trend_type("rt_hkHSTECH"), ("hk", "rt_hkHSTECH"))
        self.assertEqual(sina_api.quote_trend_type("znb_NKY"), ("global_index", "znb_NKY"))

    def test_trading_progress_calculations(self) -> None:
        self.assertAlmostEqual(sina_api.china_trading_progress(datetime(2026, 5, 27, 9, 30)), 0.0)
        self.assertAlmostEqual(sina_api.china_trading_progress(datetime(2026, 5, 27, 11, 30)), 0.5)
        self.assertAlmostEqual(sina_api.china_trading_progress(datetime(2026, 5, 27, 12, 15)), 0.5)
        self.assertAlmostEqual(sina_api.china_trading_progress(datetime(2026, 5, 27, 15, 0)), 1.0)
        self.assertAlmostEqual(
            sina_api.trading_session_progress("16:00", [["09:30", "11:59"], ["13:00", "16:00"]]),
            1.0,
        )

    def test_intraday_trend_uses_latest_trading_day_not_local_today(self) -> None:
        # Simulate weekend/holiday response where latest data is from a prior Friday.
        payload = {
            "result": {
                "data": [
                    {"day": "2020-01-02 14:55:00", "close": "3000.0"},
                    {"day": "2020-01-03 09:35:00", "close": "3010.0"},
                    {"day": "2020-01-03 11:30:00", "close": "3020.0"},
                ]
            }
        }
        with patch.object(sina_api, "http_get", return_value=json.dumps(payload)):
            trend, progress = sina_api.fetch_sina_intraday_trend("sh000001")
        self.assertEqual(trend, [3010.0, 3020.0])
        self.assertAlmostEqual(progress, 0.5)

    def test_fetch_sina_quotes_skips_removed_presets(self) -> None:
        captured_urls: list[str] = []

        def fake_http_get(url: str, *_args, **_kwargs) -> str:
            captured_urls.append(url)
            return 'var hq_str_hf_GC="3350.5,0,0,0,0,0,10:00:00,3340.5,0,0,0,0,2026-05-27,Gold";'

        with patch.object(sina_api, "http_get", side_effect=fake_http_get):
            quotes = sina_api.fetch_sina_quotes(
                sina_codes=[],
                removed_preset_keys=["cn", "nq", "sh", "star", "oil", "usd", "jpy"],
            )
        self.assertEqual(len(captured_urls), 1)
        self.assertIn("hf_GC", captured_urls[0])
        self.assertNotIn("hf_CL", captured_urls[0])
        self.assertEqual(list(quotes.keys()), ["xau"])
        self.assertIsInstance(quotes["xau"], Quote)

    def test_fetch_sina_trends_concurrent_returns_only_valid(self) -> None:
        quote_defs = build_quote_defs(["sh600519"])

        def fake_cn(symbol: str, expected_day=None):
            if symbol == "sh000001":
                return [3300.0, 3310.0], 0.5
            raise RuntimeError("network error")

        with patch.object(sina_api, "fetch_sina_intraday_trend", side_effect=fake_cn):
            trends = sina_api.fetch_sina_trends(["sh", "custom:sh600519", "cn"], quote_defs)
        self.assertEqual(trends, {"sh": ([3300.0, 3310.0], 0.5)})


if __name__ == "__main__":
    unittest.main()
