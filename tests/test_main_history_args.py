# -*- coding: utf-8 -*-
"""Tests for the bulk-backfill CLI flags in ``main``."""

from __future__ import annotations

import os
import sys
import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import main


def _parse(argv):
    return main._build_argument_parser().parse_args(argv)


class ParseHistoryDateTest(unittest.TestCase):
    def test_compact_iso_and_today(self):
        self.assertEqual(main._parse_history_date("20250101", field_name="--start"), date(2025, 1, 1))
        self.assertEqual(main._parse_history_date("2025-01-01", field_name="--start"), date(2025, 1, 1))
        self.assertEqual(main._parse_history_date("today", field_name="--end"), date.today())

    def test_invalid_date_raises(self):
        with self.assertRaises(ValueError):
            main._parse_history_date("2025-13-01", field_name="--start")


class ResolveHistoryWindowTest(unittest.TestCase):
    def test_returns_none_without_start_or_end(self):
        args = _parse(["--dry-run"])
        self.assertIsNone(main._resolve_history_window(args))

    def test_simple_window(self):
        args = _parse(["--dry-run", "--start", "20250101", "--end", "20250630"])
        window = main._resolve_history_window(args)
        self.assertEqual(window, (date(2025, 1, 1), date(2025, 6, 30)))

    def test_end_defaults_to_today(self):
        args = _parse(["--dry-run", "--start", "20250101"])
        window = main._resolve_history_window(args)
        self.assertEqual(window[0], date(2025, 1, 1))
        self.assertLessEqual(window[1], date.today())

    def test_start_requires_dry_run(self):
        args = _parse(["--start", "20250101"])
        with self.assertRaises(SystemExit) as ctx:
            main._resolve_history_window(args)
        self.assertEqual(ctx.exception.code, 2)

    def test_mainboard_requires_dry_run(self):
        args = _parse(["--mainboard"])
        with self.assertRaises(SystemExit) as ctx:
            main._resolve_history_window(args)
        self.assertEqual(ctx.exception.code, 2)

    def test_mainboard_conflicts_with_stocks(self):
        args = _parse(["--dry-run", "--mainboard", "--stocks", "600519"])
        with self.assertRaises(SystemExit) as ctx:
            main._resolve_history_window(args)
        self.assertEqual(ctx.exception.code, 2)

    def test_mainboard_conflicts_with_portfolio(self):
        args = _parse(["--dry-run", "--mainboard", "--portfolio", "futu"])
        with self.assertRaises(SystemExit) as ctx:
            main._resolve_history_window(args)
        self.assertEqual(ctx.exception.code, 2)

    def test_limit_requires_mainboard(self):
        args = _parse(["--dry-run", "--limit", "5"])
        with self.assertRaises(SystemExit) as ctx:
            main._resolve_history_window(args)
        self.assertEqual(ctx.exception.code, 2)

    def test_min_mktcap_requires_mainboard(self):
        args = _parse(["--dry-run", "--min-mktcap", "5e9"])
        with self.assertRaises(SystemExit) as ctx:
            main._resolve_history_window(args)
        self.assertEqual(ctx.exception.code, 2)

    def test_start_after_end_rejected(self):
        args = _parse(["--dry-run", "--start", "20250630", "--end", "20250101"])
        with self.assertRaises(SystemExit) as ctx:
            main._resolve_history_window(args)
        self.assertEqual(ctx.exception.code, 2)

    def test_end_without_start_rejected(self):
        args = _parse(["--dry-run", "--end", "20250630"])
        with self.assertRaises(SystemExit) as ctx:
            main._resolve_history_window(args)
        self.assertEqual(ctx.exception.code, 2)

    def test_end_clamped_to_latest_closed_session(self):
        args = _parse(["--dry-run", "--start", "20250101", "--end", "today"])
        with patch.object(main, "_latest_closed_cn_session", return_value=date(2026, 12, 4)):
            window = main._resolve_history_window(args)
        self.assertEqual(window[1], date(2026, 12, 4))


class ResolveMainboardStockCodesTest(unittest.TestCase):
    def test_parses_caps_and_delegates(self):
        args = _parse(["--dry-run", "--mainboard", "--min-mktcap", "50亿", "--limit", "3"])
        with patch(
            "src.services.mainboard_universe.build_mainboard_codes",
            return_value=["000001", "000002", "000006"],
        ) as builder:
            codes = main._resolve_mainboard_stock_codes(args)

        self.assertEqual(codes, ["000001", "000002", "000006"])
        builder.assert_called_once_with(min_mktcap=5e9, max_mktcap=None, limit=3)

    def test_inverted_cap_bounds_rejected(self):
        args = _parse(["--dry-run", "--mainboard", "--min-mktcap", "50亿", "--max-mktcap", "10亿"])
        with self.assertRaises(SystemExit) as ctx:
            main._resolve_mainboard_stock_codes(args)
        self.assertEqual(ctx.exception.code, 2)

    def test_builder_error_becomes_parser_error(self):
        args = _parse(["--dry-run", "--mainboard"])
        with patch(
            "src.services.mainboard_universe.build_mainboard_codes",
            side_effect=RuntimeError("empty pool"),
        ):
            with self.assertRaises(SystemExit) as ctx:
                main._resolve_mainboard_stock_codes(args)
        self.assertEqual(ctx.exception.code, 2)


class TradingDayFilterBackfillExemptionTest(unittest.TestCase):
    def test_start_flag_bypasses_closed_market_filter(self):
        config = SimpleNamespace(trading_day_check_enabled=True)
        args = SimpleNamespace(force_run=False, start="20250101")
        codes, region, skip = main._compute_trading_day_filter(config, args, ["600519"])
        self.assertEqual(codes, ["600519"])
        self.assertIsNone(region)
        self.assertFalse(skip)


if __name__ == "__main__":
    unittest.main()
