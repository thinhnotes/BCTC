# fetcher.py — VNDirect finfo API calls

import time
import logging
import requests
from config import VNDIRECT_BASE, REQUEST_DELAY, REQUEST_TIMEOUT, NUM_QUARTERS

logger = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "application/json",
}


def _get(url: str, params: dict) -> dict:
    """Shared GET helper with timeout and error logging."""
    time.sleep(REQUEST_DELAY)
    try:
        resp = requests.get(url, params=params, headers=HEADERS, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        return resp.json()
    except requests.RequestException as e:
        logger.warning("API error %s params=%s: %s", url, params, e)
        return {}


# ---------- stock list ----------

def fetch_all_stocks() -> list[dict]:
    """
    Return list of dicts with keys: code, floor, name, industry.
    Fetches all STOCK-type instruments listed on HOSE, HNX, UPCOM.
    """
    data = _get(
        f"{VNDIRECT_BASE}/stocks",
        {"q": "type:STOCK", "size": 3000, "sort": "code"},
    )
    raw = data.get("data", [])
    result = []
    for item in raw:
        result.append({
            "code":     item.get("code", ""),
            "floor":    item.get("floor", ""),
            "name":     item.get("shortName") or item.get("companyName") or "",
            "industry": item.get("industryName") or item.get("icbName3") or "",
        })
    return [s for s in result if s["code"]]


# ---------- financial indicators ----------

def fetch_financial_indicators(code: str) -> list[dict]:
    """
    Return list of quarterly financial indicator rows for `code`.
    Each row: code, year, quarter, pe, pb, roe, roa, eps
    """
    data = _get(
        f"{VNDIRECT_BASE}/financialIndicator",
        {
            "q": f"code:{code}~reportType:QUARTERLY",
            "size": NUM_QUARTERS,
            "sort": "yearReport:desc,lengthReport:desc",
        },
    )
    rows = []
    for item in data.get("data", []):
        roe = _to_pct(item.get("roe"))
        roa = _to_pct(item.get("roa"))
        rows.append({
            "code":    code,
            "year":    item.get("yearReport"),
            "quarter": item.get("lengthReport"),
            "pe":      _safe_float(item.get("pe")),
            "pb":      _safe_float(item.get("pb")),
            "roe":     roe,
            "roa":     roa,
            "eps":     _safe_float(item.get("eps")),
        })
    return rows


# ---------- financial statements ----------

def fetch_financial_statements(code: str) -> list[dict]:
    """
    Return list of quarterly financial statement rows for `code`.
    Each row: code, year, quarter, revenue, gross_profit, net_profit,
              total_assets, total_liabilities, equity, cash, operating_cf
    """
    data = _get(
        f"{VNDIRECT_BASE}/financialStatements",
        {
            "q": f"code:{code}~reportType:QUARTERLY",
            "size": NUM_QUARTERS,
            "sort": "yearReport:desc,lengthReport:desc",
        },
    )
    rows = []
    for item in data.get("data", []):
        rows.append({
            "code":              code,
            "year":              item.get("yearReport"),
            "quarter":           item.get("lengthReport"),
            # Income statement — try common field-name variants
            "revenue":           _first(item, ["revenue", "netRevenue", "totalRevenue"]),
            "gross_profit":      _first(item, ["grossProfit", "grossProfitLoss"]),
            "net_profit":        _first(item, ["netProfit", "profitAfterTax", "netIncome"]),
            # Balance sheet
            "total_assets":      _first(item, ["totalAssets", "asset"]),
            "total_liabilities": _first(item, ["liabilities", "totalLiabilities", "totalDebt"]),
            "equity":            _first(item, ["equity", "ownerEquity", "equityAttributable"]),
            "cash":              _first(item, ["cash", "cashAndEquivalents"]),
            # Cash flow
            "operating_cf":      _first(item, ["operatingCF", "cfoNormal", "netCFOperating",
                                               "cashFlowFromOperating"]),
        })
    return rows


# ---------- debug helper ----------

def fetch_raw(code: str) -> dict:
    """Return raw API response for both endpoints — used for field-name inspection."""
    ind = _get(
        f"{VNDIRECT_BASE}/financialIndicator",
        {"q": f"code:{code}~reportType:QUARTERLY", "size": 1},
    )
    stm = _get(
        f"{VNDIRECT_BASE}/financialStatements",
        {"q": f"code:{code}~reportType:QUARTERLY", "size": 1},
    )
    return {"indicators": ind, "statements": stm}


# ---------- internal helpers ----------

def _safe_float(val) -> float | None:
    try:
        return float(val) if val is not None else None
    except (TypeError, ValueError):
        return None


def _to_pct(val) -> float | None:
    """Normalise a ratio to percentage. If |val| < 1 assume it's decimal (e.g. 0.15 → 15)."""
    f = _safe_float(val)
    if f is None:
        return None
    if abs(f) <= 1.0:
        return round(f * 100, 4)
    return f


def _first(item: dict, keys: list[str]) -> float | None:
    """Return the first non-None float found among the given keys."""
    for k in keys:
        v = _safe_float(item.get(k))
        if v is not None:
            return v
    return None
