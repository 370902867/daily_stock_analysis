# -*- coding: utf-8 -*-
"""Tests for the mainboard universe builder used by bulk history backfill."""

from __future__ import annotations

import os
import sys
import unittest
from unittest.mock import patch

import pandas as pd

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.services import mainboard_universe
from src.services.mainboard_universe import (
    build_mainboard_codes,
    is_mainboard_code,
    parse_market_cap,
)


def _snapshot(rows):
    return pd.DataFrame(rows, columns=["code", "name", "total_mv"])


class ParseMarketCapTest(unittest.TestCase):
    def test_plain_number(self):
        self.assertEqual(parse_market_cap("5000000000"), 5e9)

    def test_scientific_notation(self):
        self.assertEqual(parse_market_cap("5e9"), 5e9)

    def test_chinese_units(self):
        self.assertEqual(parse_market_cap("50亿"), 5e9)
        self.assertEqual(parse_market_cap("5000万"), 5e7)
        self.assertEqual(parse_market_cap("0.1万亿"), 1e11)

    def test_infinity_tokens_mean_no_bound(self):
        for token in ("+inf", "inf", "Infinity", "none", "", None):
            self.assertIsNone(parse_market_cap(token))

    def test_invalid_value_raises(self):
        with self.assertRaises(ValueError):
            parse_market_cap("not-a-number")


class IsMainboardCodeTest(unittest.TestCase):
    def test_accepts_all_mainboard_prefixes(self):
        for code in ("600519", "601318", "603288", "605499", "000001", "001979", "002594", "003816"):
            self.assertTrue(is_mainboard_code(code), code)

    def test_rejects_gem_star_bse_and_malformed(self):
        for code in ("300750", "688981", "830799", "920001", "60051", "6005199", "SH600519", "", None):
            self.assertFalse(is_mainboard_code(code), code)


class BuildMainboardCodesTest(unittest.TestCase):
    SNAPSHOT = _snapshot(
        [
            ("600519", "贵州茅台", 2.1e12),
            ("000001", "平安银行", 2.4e11),
            ("300750", "宁德时代", 1.0e12),  # GEM: excluded
            ("688981", "中芯国际", 4.0e11),  # STAR: excluded
            ("002594", "比亚迪", 8.0e11),
            ("600000", "浦发银行", None),    # unknown cap
            ("600519", "贵州茅台", 2.1e12),  # duplicate
        ]
    )

    def test_prefix_filter_only_keeps_mainboard(self):
        with patch.object(mainboard_universe, "fetch_market_snapshot", return_value=self.SNAPSHOT):
            codes = build_mainboard_codes()

        self.assertEqual(codes, ["000001", "002594", "600000", "600519"])

    def test_market_cap_range_excludes_missing_caps(self):
        with patch.object(mainboard_universe, "fetch_market_snapshot", return_value=self.SNAPSHOT):
            codes = build_mainboard_codes(min_mktcap=3e11)

        self.assertEqual(codes, ["002594", "600519"])

    def test_max_mktcap_bound(self):
        with patch.object(mainboard_universe, "fetch_market_snapshot", return_value=self.SNAPSHOT):
            codes = build_mainboard_codes(max_mktcap=3e11)

        self.assertEqual(codes, ["000001"])

    def test_limit_truncates_after_sorting(self):
        with patch.object(mainboard_universe, "fetch_market_snapshot", return_value=self.SNAPSHOT):
            codes = build_mainboard_codes(limit=2)

        self.assertEqual(codes, ["000001", "002594"])

    def test_empty_pool_raises(self):
        with patch.object(mainboard_universe, "fetch_market_snapshot", return_value=self.SNAPSHOT):
            with self.assertRaises(RuntimeError):
                build_mainboard_codes(min_mktcap=1e15)

    def test_empty_snapshot_raises(self):
        with patch.object(
            mainboard_universe,
            "fetch_snapshot_with_fallback",
            return_value=pd.DataFrame(),
        ):
            with self.assertRaises(RuntimeError):
                build_mainboard_codes()


if __name__ == "__main__":
    unittest.main()
