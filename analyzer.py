# analyzer.py — Compute YoY financial growth from stored DB data

import logging
import db

logger = logging.getLogger(__name__)


def _yoy_growth(history: list[dict], field: str) -> float | None:
    """
    Compute same-quarter year-over-year growth for `field`.

    `history` must be sorted newest-first (year DESC, quarter DESC).
    Latest quarter is index 0; the same quarter one year ago is index 4.
    Returns growth as a percentage, or None if data is insufficient.
    """
    if len(history) < 5:
        return None
    latest   = history[0].get(field)
    year_ago = history[4].get(field)
    if latest is None or year_ago is None or year_ago == 0:
        return None
    return round((latest - year_ago) / abs(year_ago) * 100, 2)


def get_growth_metrics(code: str) -> dict:
    """
    Return a dict with keys:
      revenue_growth  — YoY % change in revenue
      profit_growth   — YoY % change in net_profit
            assets_growth   — YoY % change in total_assets
            equity_growth   — YoY % change in equity
      operating_cf    — latest quarter operating cash flow
      total_liabilities, equity — latest quarter values (for debt/equity check)
    Returns empty dict keys (None values) when data is missing.
    """
    history = db.get_statements_history(code, limit=8)

    result = {
        "revenue_growth":     None,
        "profit_growth":      None,
        "assets_growth":      None,
        "equity_growth":      None,
        "operating_cf":       None,
        "total_liabilities":  None,
        "equity":             None,
    }

    if not history:
        return result

    # Latest quarter values
    latest = history[0]
    result["operating_cf"]      = latest.get("operating_cf")
    result["total_liabilities"] = latest.get("total_liabilities")
    result["equity"]            = latest.get("equity")

    # YoY growth (need at least 5 quarters)
    result["revenue_growth"] = _yoy_growth(history, "revenue")
    result["profit_growth"]  = _yoy_growth(history, "net_profit")
    result["assets_growth"]  = _yoy_growth(history, "total_assets")
    result["equity_growth"]  = _yoy_growth(history, "equity")

    return result
