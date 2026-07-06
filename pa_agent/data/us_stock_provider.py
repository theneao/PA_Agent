"""US stock market data provider.

Fetches real-time quotes for US stocks using yfinance.
Organizes stocks by pre-defined sectors for batch scanning.
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

# US stock sectors and their component symbols
US_SECTOR_SYMBOLS: dict[str, list[str]] = {
    "科技": [
        "AAPL", "MSFT", "NVDA", "GOOGL", "AMZN", "META", "TSLA",
        "AVGO", "ORCL", "CRM", "AMD", "INTC", "CSCO", "IBM", "ADBE",
        "NOW", "ACN", "QCOM", "TXN", "ANET", "PLTR", "MU", "ARM",
        "PANW", "CRWD", "SNPS", "CDNS", "MRVL", "KLAC", "LRCX",
    ],
    "科技(中型)": [
        "DDOG", "MDB", "ZS", "NET", "HUBS", "SMCI", "WDAY", "TEAM",
        "DELL", "HPQ", "STX", "WDC", "KEYS", "FSLR", "ENPH", "SEDG",
    ],
    "金融": [
        "JPM", "BAC", "GS", "MS", "V", "MA", "WFC", "C", "AXP",
        "BLK", "SCHW", "USB", "PNC", "TFC", "CB", "MMC", "BK",
        "COF", "MET", "PRU", "AIG", "ALL", "TRV", "SPGI", "MCO",
    ],
    "医疗": [
        "JNJ", "UNH", "LLY", "PFE", "MRK", "ABBV", "TMO", "ABT",
        "MDT", "AMGN", "BMY", "GILD", "REGN", "VRTX", "ISRG",
        "SYK", "BSX", "EW", "HUM", "CI", "ELV", "DHR", "IQV",
        "MRNA", "BIIB", "ILMN",
    ],
    "消费": [
        "AMZN", "TSLA", "HD", "MCD", "DIS", "NKE", "SBUX", "COST",
        "WMT", "LOW", "TGT", "TJX", "ROST", "DG", "DLTR", "CMG",
        "YUM", "DPZ", "MELI", "EBAY", "ETSY", "CVNA", "RIVN",
        "LCID", "F", "GM",
    ],
    "能源": [
        "XOM", "CVX", "COP", "SLB", "EOG", "OXY", "BP", "SHEL",
        "TTE", "HAL", "MPC", "PSX", "VLO", "PXD", "CTRA", "DVN",
        "MRO", "FANG", "WMB", "OKE", "KMI", "TRGP",
    ],
    "通信/媒体": [
        "GOOGL", "META", "NFLX", "DIS", "CMCSA", "T", "VZ",
        "CHTR", "TMUS", "SNAP", "PINS", "RBLX", "TTWO", "EA",
        "SPOT", "ROKU", "DISCA", "WBD", "PARA", "LYV",
    ],
    "工业": [
        "CAT", "GE", "HON", "BA", "MMM", "UPS", "FDX", "RTX",
        "LMT", "NOC", "GD", "DE", "CARR", "TT", "ETN", "EMR",
        "ROK", "ITW", "DHR", "CSX", "UNP", "NSC", "WM", "RSG",
    ],
    "半导体(细分)": [
        "NVDA", "AVGO", "AMD", "INTC", "QCOM", "TXN", "MU",
        "MRVL", "KLAC", "LRCX", "AMAT", "ASML", "STM", "NXPI",
        "MCHP", "SWKS", "QRVO", "ON", "WOLF", "ARM",
    ],
    "生物科技": [
        "AMGN", "GILD", "REGN", "VRTX", "BIIB", "MRNA", "ILMN",
        "ALNY", "BGNE", "EXAS", "NBIX", "SRPT", "UTHR", "INCY",
    ],
    "ETF(宽基)": [
        "SPY", "QQQ", "IWM", "DIA", "VTI", "VOO", "IVV",
    ],
    "ETF(行业)": [
        "XLF", "XLK", "XLV", "XLE", "XLI", "XLP", "XLU", "XLY",
        "XLB", "XLRE", "SMH", "IBB", "ARKK", "TAN", "ICLN",
    ],
    "热门中概": [
        "BABA", "PDD", "JD", "BIDU", "NIO", "LI", "XPEV", "TME",
        "BILI", "NTES", "ZTO", "YUMC", "BEKE", "DIDIY",
    ],
}

# Sort criteria for US stocks: (field_name, descending_by_default, label)
# field_name maps to yfinance info dict key
US_SORT_CRITERIA_MAP: dict[str, tuple[str, bool, str]] = {
    "market_cap":   ("marketCap",       True,  "总市值"),
    "pct_chg_desc": ("regularMarketChangePercent", True,  "涨幅"),
    "pct_chg_asc":  ("regularMarketChangePercent", False, "跌幅"),
    "volume":       ("regularMarketVolume", True,  "成交量"),
    "price":        ("regularMarketPrice",   True,  "最新价"),
    "pe_ratio":     ("trailingPE",      True,  "市盈率"),
    "amplitude":    ("amplitude",       True,  "振幅"),
}

# Available US sectors for the combo box
US_SECTOR_LABELS: dict[str, str] = {s: s for s in US_SECTOR_SYMBOLS}


def fetch_us_stock_quotes(
    symbols: list[str],
) -> dict[str, dict[str, Any]]:
    """Fetch real-time quotes for US stocks via yfinance.

    Args:
        symbols: List of ticker symbols (e.g. ["AAPL", "MSFT"])

    Returns:
        Dict mapping symbol -> {symbol, name, price, change%, volume, marketCap,
        trailingPE, amplitude}
    """
    try:
        import yfinance as yf
    except ImportError:
        logger.error("yfinance not installed — run: pip install yfinance")
        return {}

    results: dict[str, dict[str, Any]] = {}
    batch: list[str] = []
    for s in symbols:
        s_clean = s.strip().upper()
        if s_clean:
            batch.append(s_clean)

    if not batch:
        return results

    # Batch download price data (fast)
    try:
        data = yf.download(
            batch,
            period="2d",
            interval="1d",
            progress=False,
            auto_adjust=True,
            group_by="ticker",
        )
    except Exception as exc:
        logger.warning("yfinance batch download failed: %s", exc)
        data = None

    # Get individual ticker info for market cap etc.
    for sym in batch:
        info = {}
        try:
            tk = yf.Ticker(sym)
            info = tk.info if tk else {}
        except Exception as exc:
            logger.debug("yfinance info failed for %s: %s", sym, exc)

        price = info.get("regularMarketPrice") or info.get("currentPrice") or info.get("previousClose")
        prev_close = info.get("regularMarketPreviousClose") or info.get("previousClose")
        chg_pct = info.get("regularMarketChangePercent")
        if chg_pct is None and price and prev_close and prev_close > 0:
            chg_pct = (price - prev_close) / prev_close * 100

        # 振幅 = (最高 - 最低) / 昨收 × 100
        day_high = info.get("regularMarketDayHigh")
        day_low = info.get("regularMarketDayLow")
        amplitude = None
        if day_high is not None and day_low is not None and prev_close and prev_close > 0:
            amplitude = (float(day_high) - float(day_low)) / float(prev_close) * 100

        results[sym] = {
            "symbol": sym,
            "name": info.get("shortName") or info.get("longName") or sym,
            "price": price or 0,
            "changePercent": chg_pct or 0.0,
            "volume": info.get("regularMarketVolume") or info.get("volume") or 0,
            "marketCap": info.get("marketCap") or 0,
            "trailingPE": info.get("trailingPE"),
            "amplitude": amplitude,
        }

    return results


def fetch_us_stocks_by_sector(
    sector: str,
    sort_key: str = "marketCap",
    top_n: int = 30,
    *,
    sort_desc: bool = True,
) -> list[dict[str, Any]]:
    """Fetch US stocks in a sector, sorted by the given criteria.

    Args:
        sector: Sector name key (e.g. "科技", "金融")
        sort_key: Field to sort by (one of US_SORT_CRITERIA_MAP keys)
        top_n: Max results
        sort_desc: True for descending (top), False for ascending (bottom)

    Returns:
        List of dicts with keys: symbol, name, price, changePercent,
        volume, marketCap, sector
    """
    symbols = US_SECTOR_SYMBOLS.get(sector, [])
    if not symbols:
        logger.warning("Unknown US sector: %s", sector)
        return []

    quotes = fetch_us_stock_quotes(symbols)

    # Determine sort field from criteria map
    criteria_entry = None
    for key, (field, _, label) in US_SORT_CRITERIA_MAP.items():
        if key == sort_key or field == sort_key:
            criteria_entry = (field, label)
            break
    if criteria_entry is None:
        sort_field, sort_label = "marketCap", "总市值"
    else:
        sort_field, sort_label = criteria_entry

    # Build result list
    stocks = []
    for sym in symbols:
        q = quotes.get(sym, {})
        stocks.append({
            "code": sym,
            "name": q.get("name", sym),
            "symbol": sym,
            "market": "us",
            "price": q.get("price", 0),
            "changePercent": q.get("changePercent", 0),
            "volume": q.get("volume", 0),
            "marketCap": q.get("marketCap", 0),
            "sector": sector,
        })

    # Sort
    stocks.sort(
        key=lambda s: s.get(sort_field if sort_field != "regularMarketChangePercent" else "changePercent", 0) or 0,
        reverse=sort_desc,
    )

    return stocks[:top_n]


def get_sector_list() -> list[dict[str, str]]:
    """Get list of available US sectors."""
    return [
        {"code": k, "name": v}
        for k, v in US_SECTOR_LABELS.items()
    ]
