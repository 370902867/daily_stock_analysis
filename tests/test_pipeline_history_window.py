# -*- coding: utf-8 -*-
"""Tests for the ``history_window`` bulk-backfill path in StockAnalysisPipeline."""

from __future__ import annotations

import os
import sys
import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pandas as pd

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import main
from src.core.pipeline import StockAnalysisPipeline


def _daily_frame() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "date": ["2025-01-02", "2025-01-03", "2025-01-06"],
            "open": [1.0, 1.1, 1.2],
            "high": [1.0, 1.1, 1.2],
            "low": [1.0, 1.1, 1.2],
            "close": [1.0, 1.1, 1.2],
            "volume": [100, 110, 120],
        }
    )


class HistoryWindowFetchTest(unittest.TestCase):
    def _build_pipeline(self) -> StockAnalysisPipeline:
        pipeline = StockAnalysisPipeline.__new__(StockAnalysisPipeline)
        pipeline.fetcher_manager = MagicMock()
        pipeline.db = MagicMock()
        pipeline.fetcher_manager.get_stock_name.return_value = "TestCo"
        pipeline.fetcher_manager.get_daily_data.return_value = (_daily_frame(), "AkshareFetcher")
        pipeline.db.save_daily_data.return_value = 3
        pipeline.config = SimpleNamespace()
        return pipeline

    def test_history_window_uses_start_and_end_without_days(self):
        pipeline = self._build_pipeline()
        pipeline.db.daily_row_count.return_value = 0
        pipeline._expected_trading_days = MagicMock(return_value=3)

        with patch("src.core.pipeline._is_current_stock_cancelled", return_value=False):
            ok, error = pipeline.fetch_and_save_stock_data(
                "600519",
                history_window=(date(2025, 1, 1), date(2025, 6, 30)),
            )

        self.assertTrue(ok)
        self.assertIsNone(error)
        pipeline.fetcher_manager.get_daily_data.assert_called_once_with(
            "600519",
            start_date="2025-01-01",
            end_date="2025-06-30",
        )
        self.assertEqual(pipeline.db.save_daily_data.call_count, 1)

    def test_covered_window_skips_network_fetch(self):
        pipeline = self._build_pipeline()
        pipeline.db.daily_row_count.return_value = 117
        pipeline._expected_trading_days = MagicMock(return_value=117)

        with patch("src.core.pipeline._is_current_stock_cancelled", return_value=False):
            ok, error = pipeline.fetch_and_save_stock_data(
                "600519",
                history_window=(date(2025, 1, 1), date(2025, 6, 30)),
            )

        self.assertTrue(ok)
        self.assertIsNone(error)
        pipeline.fetcher_manager.get_daily_data.assert_not_called()
        pipeline.db.save_daily_data.assert_not_called()

    def test_partial_window_refetches(self):
        pipeline = self._build_pipeline()
        # Only 40 of ~117 sessions stored -> resume must not skip.
        pipeline.db.daily_row_count.return_value = 40
        pipeline._expected_trading_days = MagicMock(return_value=117)

        with patch("src.core.pipeline._is_current_stock_cancelled", return_value=False):
            ok, _ = pipeline.fetch_and_save_stock_data(
                "600519",
                history_window=(date(2025, 1, 1), date(2025, 6, 30)),
            )

        self.assertTrue(ok)
        pipeline.fetcher_manager.get_daily_data.assert_called_once()

    def test_empty_fetch_returns_failure(self):
        pipeline = self._build_pipeline()
        pipeline.db.daily_row_count.return_value = 0
        pipeline._expected_trading_days = MagicMock(return_value=3)
        pipeline.fetcher_manager.get_daily_data.return_value = (pd.DataFrame(), "AkshareFetcher")

        with patch("src.core.pipeline._is_current_stock_cancelled", return_value=False):
            ok, error = pipeline.fetch_and_save_stock_data(
                "600519",
                history_window=(date(2025, 1, 1), date(2025, 6, 30)),
            )

        self.assertFalse(ok)
        self.assertEqual(error, "获取数据为空")


class HistoryWindowCoverageTest(unittest.TestCase):
    def _build_pipeline(self) -> StockAnalysisPipeline:
        pipeline = StockAnalysisPipeline.__new__(StockAnalysisPipeline)
        pipeline.db = MagicMock()
        return pipeline

    def test_no_rows_is_not_covered(self):
        pipeline = self._build_pipeline()
        pipeline.db.daily_row_count.return_value = 0
        self.assertFalse(
            pipeline._history_window_is_covered("600519", date(2025, 1, 1), date(2025, 6, 30))
        )

    def test_calendar_unavailable_degrades_to_end_date_check(self):
        pipeline = self._build_pipeline()
        pipeline.db.daily_row_count.return_value = 10
        pipeline.db.has_today_data.return_value = True
        with patch.object(pipeline, "_expected_trading_days", return_value=None):
            self.assertTrue(
                pipeline._history_window_is_covered(
                    "600519", date(2025, 1, 1), date(2025, 6, 30)
                )
            )

    def test_tolerance_covers_suspended_stocks(self):
        pipeline = self._build_pipeline()
        pipeline.db.daily_row_count.return_value = 112
        with patch.object(pipeline, "_expected_trading_days", return_value=117):
            self.assertTrue(
                pipeline._history_window_is_covered(
                    "600519", date(2025, 1, 1), date(2025, 6, 30)
                )
            )


class HistoryWindowPrefetchTest(unittest.TestCase):
    def test_prefetch_skipped_for_history_window(self):
        pipeline = StockAnalysisPipeline.__new__(StockAnalysisPipeline)
        pipeline.fetcher_manager = MagicMock()

        pipeline._prefetch_batch_data(
            ["600519", "000001"], dry_run=True,
            history_window=(date(2025, 1, 1), date(2025, 6, 30)),
        )

        pipeline.fetcher_manager.prefetch_daily_klines.assert_not_called()


class HistoryWindowDryRunStatsTest(unittest.TestCase):
    def test_dry_run_counts_rows_inside_window(self):
        pipeline = StockAnalysisPipeline.__new__(StockAnalysisPipeline)
        pipeline.max_workers = 1
        pipeline.fetcher_manager = MagicMock()
        pipeline.db = MagicMock()
        pipeline.db.daily_row_count.side_effect = [117, 0]
        pipeline.db.has_today_data.return_value = False
        pipeline.process_single_stock = MagicMock(return_value=None)
        pipeline.config = SimpleNamespace(
            stock_list=["600519"],
            refresh_stock_list=lambda: None,
            single_stock_notify=False,
            report_type="simple",
            analysis_delay=0,
        )

        window = (date(2025, 1, 1), date(2025, 6, 30))
        pipeline.run(
            stock_codes=["600519", "000001"],
            dry_run=True,
            send_notification=False,
            history_window=window,
        )

        pipeline.db.daily_row_count.assert_any_call("600519", window[0], window[1])
        pipeline.db.has_today_data.assert_not_called()


class HistoryWindowSkipsMarketReviewTest(unittest.TestCase):
    def test_backfill_window_never_runs_market_review(self):
        """A bulk backfill must not spend LLM calls or push a market review."""
        args = SimpleNamespace(
            dry_run=True,
            no_market_review=False,
            no_notify=True,
            single_notify=False,
            no_context_snapshot=False,
            portfolio=None,
            workers=2,
            stocks=None,
        )
        config = SimpleNamespace(
            market_review_enabled=True,
            market_review_region="cn",
            analysis_delay=0,
            single_stock_notify=False,
            merge_email_notification=False,
            trading_day_check_enabled=True,
            stock_list=["600519"],
            refresh_stock_list=lambda: None,
        )
        pipeline = MagicMock()
        pipeline.run.return_value = []
        pipeline.notifier = MagicMock()

        with patch.object(main, "_refresh_stock_index_cache_for_analysis"), \
             patch.object(main, "_compute_trading_day_filter", return_value=(["600519"], None, False)), \
             patch("src.core.pipeline.StockAnalysisPipeline", return_value=pipeline), \
             patch("main._run_market_review_with_shared_lock") as run_with_lock, \
             patch("src.core.market_review.run_market_review"):
            main.run_full_analysis(
                config,
                args,
                ["600519"],
                history_window=(date(2026, 1, 1), date(2026, 12, 4)),
            )

        run_with_lock.assert_not_called()
        self.assertEqual(
            pipeline.run.call_args.kwargs["history_window"],
            (date(2026, 1, 1), date(2026, 12, 4)),
        )


if __name__ == "__main__":
    unittest.main()
