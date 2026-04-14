# scorer.py — Score each stock and persist to DB

import json
import logging
import db
import analyzer
from config import (
    SCORE_ROE_MIN, SCORE_ROA_MIN, SCORE_PE_MAX, SCORE_PB_MAX,
    SCORE_REVENUE_GROWTH, SCORE_PROFIT_GROWTH, SCORE_DEBT_EQUITY_MAX,
    SCORE_ASSET_GROWTH, SCORE_EQUITY_GROWTH,
)

logger = logging.getLogger(__name__)

# Each criterion is (label, function(data) -> bool)
# `data` is a merged dict of indicator + growth metrics
CRITERIA = [
    (
        f"ROE >= {SCORE_ROE_MIN}%",
        lambda d: d.get("roe") is not None and d["roe"] >= SCORE_ROE_MIN,
    ),
    (
        f"ROA >= {SCORE_ROA_MIN}%",
        lambda d: d.get("roa") is not None and d["roa"] >= SCORE_ROA_MIN,
    ),
    (
        f"0 < P/E < {SCORE_PE_MAX}",
        lambda d: d.get("pe") is not None and 0 < d["pe"] < SCORE_PE_MAX,
    ),
    (
        f"0 < P/B < {SCORE_PB_MAX}",
        lambda d: d.get("pb") is not None and 0 < d["pb"] < SCORE_PB_MAX,
    ),
    (
        f"Revenue YoY growth > {SCORE_REVENUE_GROWTH}%",
        lambda d: d.get("revenue_growth") is not None and d["revenue_growth"] > SCORE_REVENUE_GROWTH,
    ),
    (
        f"Net profit YoY growth > {SCORE_PROFIT_GROWTH}%",
        lambda d: d.get("profit_growth") is not None and d["profit_growth"] > SCORE_PROFIT_GROWTH,
    ),
    (
        "Positive operating cash flow",
        lambda d: d.get("operating_cf") is not None and d["operating_cf"] > 0,
    ),
    (
        f"Debt/Equity < {SCORE_DEBT_EQUITY_MAX}",
        lambda d: (
            d.get("total_liabilities") is not None
            and d.get("equity") is not None
            and d["equity"] != 0
            and (d["total_liabilities"] / abs(d["equity"])) < SCORE_DEBT_EQUITY_MAX
        ),
    ),
    (
        f"Total assets YoY growth > {SCORE_ASSET_GROWTH}%",
        lambda d: d.get("assets_growth") is not None and d["assets_growth"] > SCORE_ASSET_GROWTH,
    ),
    (
        f"Equity YoY growth > {SCORE_EQUITY_GROWTH}%",
        lambda d: d.get("equity_growth") is not None and d["equity_growth"] > SCORE_EQUITY_GROWTH,
    ),
]

MAX_SCORE = len(CRITERIA)


def _recommendation(score: int) -> str:
    if score >= 8:
        return "STRONG BUY"
    if score >= 6:
        return "BUY"
    if score >= 4:
        return "HOLD"
    return "SKIP"


def score_stock(code: str) -> dict:
    """
    Score a single stock. Returns dict with:
      score, max_score, recommendation, details (per-criterion pass/fail)
    Also persists the result to the DB.
    """
    ind     = db.get_latest_indicators(code) or {}
    growth  = analyzer.get_growth_metrics(code)
    data    = {**ind, **growth}

    score   = 0
    details = {}
    for label, criterion in CRITERIA:
        passed = False
        try:
            passed = criterion(data)
        except Exception:
            pass
        details[label] = passed
        if passed:
            score += 1

    rec = _recommendation(score)
    db.upsert_score(code, score, MAX_SCORE, rec, json.dumps(details))

    return {
        "code":            code,
        "score":           score,
        "max_score":       MAX_SCORE,
        "recommendation":  rec,
        "details":         details,
        **{k: data.get(k) for k in ("pe", "pb", "roe", "roa", "eps",
                                     "revenue_growth", "profit_growth",
                                     "assets_growth", "equity_growth",
                                     "operating_cf")},
    }


def score_all_stocks(codes: list[str]) -> list[dict]:
    """Score every stock in `codes` and return results sorted by score desc."""
    results = []
    total = len(codes)
    for i, code in enumerate(codes, 1):
        if i % 100 == 0 or i == total:
            logger.info("Scoring %d/%d ...", i, total)
        try:
            results.append(score_stock(code))
        except Exception as e:
            logger.warning("Failed to score %s: %s", code, e)
    results.sort(key=lambda r: r["score"], reverse=True)
    return results
