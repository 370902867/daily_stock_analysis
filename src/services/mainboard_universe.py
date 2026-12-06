# -*- coding: utf-8 -*-
"""A-share mainboard universe builder for bulk history backfill.

Resolves the mainboard stock pool from the existing full-market screening
snapshot and applies an optional total-market-cap filter. No new data source
implementation is introduced: the snapshot acquisition, source priority and
fallback semantics are reused from ``src.services.screening``.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Optional, Sequence

import pandas as pd

from src.services.screening.config import (
    DEFAULT_SNAPSHOT_SOURCE_PRIORITY,
    TUSHARE_FIRST_SOURCE_PRIORITY,
)
from src.services.screening.snapshot import fetch_snapshot_with_fallback

logger = logging.getLogger(__name__)

# Shanghai mainboard (600/601/603/605) + Shenzhen mainboard (000/001/002/003).
# GEM (300), STAR (688) and BSE (8xx/920) are intentionally excluded.
MAINBOARD_PREFIXES: tuple[str, ...] = (
    "600",
    "601",
    "603",
    "605",
    "000",
    "001",
    "002",
    "003",
)

_UNIT_MULTIPLIERS = (
    ("万亿", 1e12),
    ("亿", 1e8),
    ("万", 1e4),
)
_INFINITY_TOKENS = {"+inf", "inf", "+infinity", "infinity", "none", ""}


def _has_tushare_token() -> bool:
    return bool(
        os.getenv("TUSHARE_TOKEN", "").strip()
        or os.getenv("TUSHARE_API_TOKEN", "").strip()
    )


def resolve_snapshot_sources() -> list[str]:
    """Snapshot source order, honouring ``SNAPSHOT_SOURCE_PRIORITY`` when set."""
    explicit = os.getenv("SNAPSHOT_SOURCE_PRIORITY")
    if explicit is not None:
        return [s.strip() for s in explicit.split(",") if s.strip()]
    if _has_tushare_token():
        return list(TUSHARE_FIRST_SOURCE_PRIORITY)
    return list(DEFAULT_SNAPSHOT_SOURCE_PRIORITY)


def parse_market_cap(value: Optional[str]) -> Optional[float]:
    """Parse a market-cap threshold in yuan.

    Accepts a plain number, scientific notation (``5e9``) and Chinese unit
    suffixes (``50亿`` / ``5000万`` / ``0.1万亿``). ``None``, ``+inf`` and an
    empty string mean "no bound" and return ``None``.
    """
    if value is None:
        return None
    text = str(value).strip().lower().replace("_", "").replace(",", "")
    if text in _INFINITY_TOKENS:
        return None

    multiplier = 1.0
    for suffix, factor in _UNIT_MULTIPLIERS:
        if text.endswith(suffix):
            multiplier = factor
            text = text[: -len(suffix)].strip()
            break

    try:
        parsed = float(text)
    except ValueError as exc:
        raise ValueError(
            f"Invalid market cap value {value!r}; expected a number, "
            "scientific notation (5e9) or a unit suffix (50亿 / 5000万)."
        ) from exc
    return parsed * multiplier


def is_mainboard_code(code: str) -> bool:
    """Return True for 6-digit mainboard codes (SH 600/601/603/605, SZ 000-003)."""
    text = str(code or "").strip()
    if len(text) != 6 or not text.isdigit():
        return False
    return text.startswith(MAINBOARD_PREFIXES)


def _fallback_snapshot_path() -> Optional[Path]:
    raw = os.getenv("SCREENING_FALLBACK_SNAPSHOT_PATH")
    if raw is not None:
        value = raw.strip()
        if value.lower() in {"", "0", "false", "none", "off"}:
            return None
        return Path(value)
    return Path("data") / "screening" / "snapshot.last_good.json"


def fetch_market_snapshot() -> pd.DataFrame:
    """Fetch the A-share full-market snapshot (code / name / total_mv)."""
    sources: Sequence[str] = resolve_snapshot_sources()
    snapshot = fetch_snapshot_with_fallback(
        list(sources),
        required_columns=["code", "total_mv"],
        fallback_snapshot_path=_fallback_snapshot_path(),
        market="cn",
    )
    if snapshot is None or snapshot.empty:
        raise RuntimeError("Market snapshot is empty; cannot build mainboard universe.")
    return snapshot


def build_mainboard_codes(
    *,
    min_mktcap: Optional[float] = None,
    max_mktcap: Optional[float] = None,
    limit: Optional[int] = None,
) -> list[str]:
    """Build the mainboard code list filtered by total market cap (yuan).

    Codes are deduplicated and sorted ascending so repeated runs are stable.
    Raises ``RuntimeError`` when the resulting pool is empty rather than
    silently running zero stocks.
    """
    snapshot = fetch_market_snapshot()

    codes = snapshot["code"].astype(str).str.strip()
    frame = pd.DataFrame({"code": codes})

    if "total_mv" in snapshot.columns:
        frame["total_mv"] = pd.to_numeric(snapshot["total_mv"], errors="coerce")
    else:
        logger.warning("Snapshot has no total_mv column; market-cap filter is skipped")
        frame["total_mv"] = float("nan")

    frame = frame[frame["code"].map(is_mainboard_code)]
    frame = frame.drop_duplicates(subset=["code"])

    need_cap_filter = min_mktcap is not None or max_mktcap is not None
    if need_cap_filter:
        missing_cap = frame["total_mv"].isna()
        if missing_cap.any():
            logger.warning(
                "Excluding %d mainboard stocks with unknown total market cap",
                int(missing_cap.sum()),
            )
        frame = frame[~missing_cap]
        if min_mktcap is not None:
            frame = frame[frame["total_mv"] >= float(min_mktcap)]
        if max_mktcap is not None:
            frame = frame[frame["total_mv"] <= float(max_mktcap)]

    ordered = sorted(frame["code"].tolist())
    if limit is not None:
        ordered = ordered[: max(0, int(limit))]

    if not ordered:
        raise RuntimeError(
            "Mainboard universe resolved to zero stocks; "
            "check --min-mktcap/--max-mktcap bounds or snapshot availability."
        )

    logger.info(
        "Mainboard universe resolved: %d codes (min_mktcap=%s, max_mktcap=%s, limit=%s)",
        len(ordered),
        min_mktcap,
        max_mktcap,
        limit,
    )
    return ordered
