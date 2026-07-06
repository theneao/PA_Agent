"""Crypto perpetual contract data provider (Binance USDⓈ-M futures).

Fetches ticker data from Binance public API (no API key required).
Supports sorting by quote volume, price change, last price, etc.
"""
from __future__ import annotations

import logging
from typing import Any

import requests

logger = logging.getLogger(__name__)

# Binance USDⓈ-M futures endpoints (public, no auth needed)
_BINANCE_FAPI_BASE = "https://fapi.binance.com"
_TICKER_24HR = f"{_BINANCE_FAPI_BASE}/fapi/v1/ticker/24hr"
_EXCHANGE_INFO = f"{_BINANCE_FAPI_BASE}/fapi/v1/exchangeInfo"

# Sort criteria for crypto: (api_sort_key, descending_by_default, label)
# api_sort_key is the field name in the 24hr ticker response.
CRYPTO_SORT_CRITERIA_MAP: dict[str, tuple[str, bool, str]] = {
    "quote_volume":  ("quoteVolume",  True,  "交易量(USDT)"),
    "pct_chg_desc":  ("priceChangePercent", True,  "涨幅(24h)"),
    "pct_chg_asc":   ("priceChangePercent", False, "跌幅(24h)"),
    "last_price":    ("lastPrice",    True,  "最新价"),
    "volume":        ("volume",       True,  "成交量(币)"),
    "count":         ("count",        True,  "成交笔数"),
    "high_price":    ("highPrice",    True,  "最高价"),
    "low_price":     ("lowPrice",     True,  "最低价"),
    "price_change":  ("priceChange",  True,  "涨跌额"),
}

# Minimum quote volume threshold (USDT) to filter out illiquid pairs
_MIN_QUOTE_VOLUME = 1_000_000  # $1M

# Known stablecoins / index / non-perpetual pairs to exclude
_EXCLUDED_SYMBOLS: frozenset[str] = frozenset({
    "BUSDUSDT", "TUSDUSDT", "USDCUSDT", "USDPUSDT", "FDUSDUSDT",
    "PAXGUSDT",
})

# Pairs that should always appear in the list regardless of volume
_PINNED_SYMBOLS: list[str] = [
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT",
    "DOGEUSDT", "ADAUSDT", "AVAXUSDT", "LINKUSDT", "DOTUSDT",
    "SUIUSDT", "OPUSDT", "ARBUSDT", "MATICUSDT", "PEPEUSDT",
]


def _fetch_tickers() -> list[dict[str, Any]] | None:
    """Fetch 24hr ticker data from Binance USDⓈ-M futures."""
    try:
        resp = requests.get(_TICKER_24HR, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, list):
            logger.warning("Unexpected Binance ticker response type: %s", type(data))
            return None
        return data
    except requests.RequestException as exc:
        logger.warning("Failed to fetch Binance tickers: %s", exc)
        return None


def _safe_float(val: Any) -> float:
    try:
        return float(val) if val is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


def fetch_crypto_tickers(
    sort_key: str = "quoteVolume",
    top_n: int = 30,
    *,
    sort_desc: bool = True,
    min_volume: float = _MIN_QUOTE_VOLUME,
) -> list[dict[str, Any]]:
    """Fetch top crypto perpetual contract tickers, sorted and filtered.

    Args:
        sort_key: Field to sort by (one of CRYPTO_SORT_CRITERIA_MAP keys or raw field name).
        top_n: Number of tickers to return.
        sort_desc: True for descending (top), False for ascending (bottom).
        min_volume: Minimum 24h quote volume in USDT.

    Returns:
        List of dicts with keys:
            symbol (str): e.g. "BTCUSDT"
            name (str): e.g. "BTC/USDT"
            lastPrice (float)
            priceChange (float) — 涨跌额
            priceChangePercent (float)
            volume (float) — base volume
            quoteVolume (float) — quote volume in USDT
            count (int)
            highPrice (float)
            lowPrice (float)
    """
    raw = _fetch_tickers()
    if raw is None:
        # Fallback: return pinned symbols with minimal info
        return [
            {"symbol": s, "name": f"{s[:3]}/{s[3:]}", "lastPrice": 0,
             "priceChangePercent": 0, "volume": 0, "quoteVolume": 0, "count": 0}
            for s in _PINNED_SYMBOLS
        ][:top_n]

    tickers: list[dict[str, Any]] = []
    seen_pinned = set()

    for item in raw:
        symbol = str(item.get("symbol", "") or "")
        if not symbol.endswith("USDT"):
            continue
        if symbol in _EXCLUDED_SYMBOLS:
            continue
        qv = _safe_float(item.get("quoteVolume"))
        if qv < min_volume and symbol not in _PINNED_SYMBOLS:
            continue

        ticker = {
            "symbol": symbol,
            "name": f"{symbol[:-4]}/{symbol[-4:]}",  # BTC/USDT
            "lastPrice": _safe_float(item.get("lastPrice")),
            "priceChange": _safe_float(item.get("priceChange")),
            "priceChangePercent": _safe_float(item.get("priceChangePercent")),
            "volume": _safe_float(item.get("volume")),
            "quoteVolume": qv,
            "count": int(_safe_float(item.get("count"))),
            "highPrice": _safe_float(item.get("highPrice")),
            "lowPrice": _safe_float(item.get("lowPrice")),
        }
        tickers.append(ticker)
        if symbol in _PINNED_SYMBOLS:
            seen_pinned.add(symbol)

    # Add any missing pinned symbols
    for s in _PINNED_SYMBOLS:
        if s not in seen_pinned:
            tickers.append({
                "symbol": s, "name": f"{s[:-4]}/{s[-4:]}",
                "lastPrice": 0, "priceChange": 0, "priceChangePercent": 0,
                "volume": 0, "quoteVolume": 0, "count": 0,
                "highPrice": 0, "lowPrice": 0,
            })

    # Sort
    tickers.sort(key=lambda t: _safe_float(t.get(sort_key)), reverse=sort_desc)

    return tickers[:top_n]


def crypto_symbol_to_yfinance(symbol: str) -> str:
    """Convert Binance symbol (BTCUSDT) to yfinance format (BTC-USD)."""
    if symbol.endswith("USDT"):
        return f"{symbol[:-4]}-USD"
    if symbol.endswith("USD"):
        return f"{symbol[:-3]}-USD"
    return f"{symbol}-USD"


def get_top_crypto_symbols(
    sort_key: str = "quoteVolume",
    top_n: int = 30,
    *,
    sort_desc: bool = True,
) -> list[dict[str, Any]]:
    """Convenience: get top crypto tickers with reasonable defaults."""
    return fetch_crypto_tickers(
        sort_key=sort_key,
        top_n=top_n,
        sort_desc=sort_desc,
    )
