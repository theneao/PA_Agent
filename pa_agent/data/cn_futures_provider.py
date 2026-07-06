"""Chinese futures (国内期货) market data provider.

Fetches futures quotes via public APIs (East Money / Sina).
Organizes contracts by pre-defined categories.
"""
from __future__ import annotations

import logging
from typing import Any

import requests

logger = logging.getLogger(__name__)

# Chinese futures categories with contract codes (主力合约 suffix)
CN_FUTURES_SECTORS: dict[str, list[str]] = {
    "贵金属": ["AU", "AG"],
    "有色金属": ["CU", "AL", "ZN", "PB", "NI", "SN"],
    "黑色系": ["RB", "HC", "I", "JM", "J", "SF", "SM"],
    "能源化工": ["SC", "FU", "LU", "BU", "MA", "TA", "EG", "PP", "L", "V",
                 "EB", "PG", "UR", "SA", "PF", "PK"],
    "农产品": ["A", "B", "M", "Y", "P", "C", "CS", "RM", "OI", "RS",
               "SR", "CF", "CY", "AP", "CJ", "JD", "LH", "JQ"],
    "股指国债": ["IF", "IC", "IH", "IM", "TS", "TF", "T"],
    "软商品": ["RU", "NR", "BB", "WR", "SP"],
}

SORT_CRITERIA_MAP: dict[str, tuple[str, bool, str]] = {
    "volume":     ("volume",      True,  "成交量"),
    "open_interest": ("openInterest", True,  "持仓量"),
    "pct_chg_desc": ("changePercent", True,  "涨幅"),
    "pct_chg_asc":  ("changePercent", False, "跌幅"),
    "price":      ("price",       True,  "最新价"),
    "amplitude":  ("amplitude",   True,  "振幅"),
}

# Sina Finance futures quote URL
_SINA_FUTURES_URL = "https://hq.sinajs.cn/list={}"

# Map our contract code to Sina symbol prefix
_SINA_PREFIX_MAP: dict[str, str] = {
    # 上海期货交易所
    "AU": "nf_au", "AG": "nf_ag", "CU": "nf_cu", "AL": "nf_al",
    "ZN": "nf_zn", "PB": "nf_pb", "NI": "nf_ni", "SN": "nf_sn",
    "RU": "nf_ru", "NR": "nf_nr", "RB": "nf_rb", "HC": "nf_hc",
    "BU": "nf_bu", "FU": "nf_fu", "LU": "nf_lu", "SP": "nf_sp",
    "WR": "nf_wr", "BB": "nf_bb",
    # 大连商品交易所
    "A": "nf_a", "B": "nf_b", "M": "nf_m", "Y": "nf_y", "P": "nf_p",
    "C": "nf_c", "CS": "nf_cs", "L": "nf_l", "V": "nf_v", "PP": "nf_pp",
    "EG": "nf_eg", "EB": "nf_eb", "PG": "nf_pg", "JM": "nf_jm", "J": "nf_j",
    "I": "nf_i", "JD": "nf_jd", "LH": "nf_lh", "RR": "nf_rr",
    # 郑州商品交易所
    "MA": "nf_ma", "TA": "nf_ta", "RM": "nf_rm", "OI": "nf_oi",
    "SR": "nf_sr", "CF": "nf_cf", "CY": "nf_cy", "AP": "nf_ap",
    "CJ": "nf_cj", "PK": "nf_pk", "PF": "nf_pf", "SA": "nf_sa",
    "UR": "nf_ur", "SF": "nf_sf", "SM": "nf_sm", "RS": "nf_rs",
    "JQ": "nf_jq",
    # 中金所
    "IF": "nf_if", "IC": "nf_ic", "IH": "nf_ih", "IM": "nf_im",
    "TS": "nf_ts", "TF": "nf_tf", "T": "nf_t",
}


def _fetch_sina_quotes(symbols: list[str]) -> list[str]:
    """Fetch raw quote lines from Sina Finance."""
    if not _SINA_PREFIX_MAP:
        return []

    sina_symbols = []
    for s in symbols:
        prefix = _SINA_PREFIX_MAP.get(s.upper())
        if prefix:
            sina_symbols.append(prefix)
        else:
            logger.debug("No Sina mapping for contract: %s", s)

    if not sina_symbols:
        return []

    url = _SINA_FUTURES_URL.format(",".join(sina_symbols))
    try:
        resp = requests.get(url, timeout=10,
                            headers={"Referer": "https://finance.sina.com.cn"})
        resp.encoding = "gbk"
        return resp.text.strip().split("\n")
    except requests.RequestException as exc:
        logger.warning("Sina futures quote fetch failed: %s", exc)
        return []


def _parse_sina_line(line: str) -> dict[str, Any] | None:
    """Parse a single Sina quote line into a dict."""
    if not line or "=" not in line:
        return None
    try:
        # Format: var hq_str_nf_au="code,....";
        data_part = line.split('"')[1] if '"' in line else ""
        fields = data_part.split(",")
        if len(fields) < 20:
            return None
        # Fields: 0=name, 1=code, 2=price, 3=change, ...
        name = fields[0]
        price = float(fields[3]) if fields[3] else 0.0
        open_ = float(fields[15]) if fields[15] else 0.0
        high = float(fields[4]) if fields[4] else 0.0
        low = float(fields[5]) if fields[5] else 0.0
        prev_close = float(fields[6]) if fields[6] else 0.0
        volume = float(fields[10]) if fields[10] else 0.0
        open_interest = float(fields[12]) if fields[12] else 0.0
        change = price - prev_close if prev_close else 0.0
        change_pct = (change / prev_close * 100) if prev_close else 0.0
        amplitude = ((high - low) / prev_close * 100) if prev_close and high and low else 0.0

        # Extract base contract code from name
        import re
        code_match = re.match(r"([A-Za-z]+)\d+", name)
        base_code = code_match.group(1) if code_match else name

        return {
            "symbol": name,
            "code": base_code,
            "name": f"{name} ({base_code})",
            "price": price,
            "change": change,
            "changePercent": round(change_pct, 2),
            "volume": volume,
            "openInterest": open_interest,
            "high": high,
            "low": low,
            "prevClose": prev_close,
            "amplitude": round(amplitude, 2),
        }
    except (IndexError, ValueError, TypeError) as exc:
        logger.debug("Failed to parse Sina line: %s", exc)
        return None


def fetch_futures_by_sector(
    sector: str,
    sort_key: str = "volume",
    top_n: int = 30,
    *,
    sort_desc: bool = True,
) -> list[dict[str, Any]]:
    """Fetch Chinese futures quotes for a sector, sorted by criteria.

    Args:
        sector: Sector name (e.g. "贵金属", "黑色系")
        sort_key: Sort field key from SORT_CRITERIA_MAP
        top_n: Max results
        sort_desc: True for descending (top), False for ascending (bottom)

    Returns:
        List of dicts with keys: symbol, code, name, price, changePercent,
        volume, openInterest, sector
    """
    contracts = CN_FUTURES_SECTORS.get(sector, [])
    if not contracts:
        logger.warning("Unknown Chinese futures sector: %s", sector)
        return []

    raw_lines = _fetch_sina_quotes(contracts)

    results: list[dict[str, Any]] = []
    parsed_codes: set[str] = set()

    for line in raw_lines:
        parsed = _parse_sina_line(line)
        if parsed and parsed["code"] not in parsed_codes:
            parsed["sector"] = sector
            parsed["market"] = "cn_futures"
            results.append(parsed)
            parsed_codes.add(parsed["code"])

    # Determine sort field
    sort_field = "volume"
    for key, (field, _, _) in SORT_CRITERIA_MAP.items():
        if key == sort_key or field == sort_key:
            sort_field = field
            break

    results.sort(
        key=lambda x: x.get(sort_field, 0) or 0,
        reverse=sort_desc,
    )

    return results[:top_n]


def get_cn_futures_sectors() -> list[dict[str, str]]:
    """Get list of available Chinese futures sectors."""
    return [
        {"code": k, "name": k}
        for k in CN_FUTURES_SECTORS
    ]
