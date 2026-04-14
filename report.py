# report.py — Print and save the daily stock report

import csv
import logging
from datetime import datetime
import db

logger = logging.getLogger(__name__)

DIVIDER = "-" * 110

REC_LABELS = {
    "STRONG BUY": "★★★ STRONG BUY",
    "BUY":        "★★  BUY       ",
    "HOLD":       "★   HOLD      ",
    "SKIP":       "    SKIP      ",
}


def print_report(top_n: int = 30):
    """Print today's top `top_n` scored stocks to console."""
    rows = db.get_today_scores()
    today = datetime.utcnow().date().isoformat()

    print(f"\n{'='*110}")
    print(f"  VN STOCK FINANCIAL REPORT  —  {today}  (total scored: {len(rows)})")
    print(f"{'='*110}")

    if not rows:
        print("  No scores found for today. Run main.py first.")
        print(f"{'='*110}\n")
        return

    # Header
    print(f"{'RANK':<5} {'CODE':<8} {'NAME':<30} {'FLOOR':<6} "
          f"{'SCORE':<8} {'RECOMMENDATION':<16} "
          f"{'P/E':>6} {'P/B':>6} {'ROE%':>7} {'ROA%':>7}")
    print(DIVIDER)

    displayed = 0
    for rank, row in enumerate(rows, 1):
        if row["recommendation"] == "SKIP" and displayed >= top_n:
            break
        rec_label = REC_LABELS.get(row["recommendation"], row["recommendation"])
        name = (row.get("name") or "")[:29]
        print(
            f"{rank:<5} {row['code']:<8} {name:<30} {row.get('floor',''):<6} "
            f"{row['score']}/{row['max_score']:<5} {rec_label:<16} "
            f"{_fmt(row.get('pe')):>6} {_fmt(row.get('pb')):>6} "
            f"{_fmt(row.get('roe')):>7} {_fmt(row.get('roa')):>7}"
        )
        displayed += 1

    # Summary breakdown
    print(DIVIDER)
    for label in ("STRONG BUY", "BUY", "HOLD", "SKIP"):
        count = sum(1 for r in rows if r["recommendation"] == label)
        print(f"  {REC_LABELS[label]}  :  {count} stocks")
    print(f"{'='*110}\n")


def save_csv(filepath: str | None = None):
    """Save today's scores to a CSV file."""
    rows = db.get_today_scores()
    if not rows:
        logger.warning("No scores to save.")
        return

    today = datetime.utcnow().date().isoformat()
    filepath = filepath or f"report_{today}.csv"

    fieldnames = ["rank", "code", "name", "floor", "industry",
                  "score", "max_score", "recommendation",
                  "pe", "pb", "roe", "roa", "eps",
                  "revenue_growth", "profit_growth", "score_details"]

    # Enrich with per-stock indicator data
    import db as _db
    with open(filepath, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for rank, row in enumerate(rows, 1):
            ind = _db.get_latest_indicators(row["code"]) or {}
            growth_data = _get_growth(row["code"])
            writer.writerow({
                "rank":            rank,
                "code":            row["code"],
                "name":            row.get("name", ""),
                "floor":           row.get("floor", ""),
                "industry":        row.get("industry", ""),
                "score":           row["score"],
                "max_score":       row["max_score"],
                "recommendation":  row["recommendation"],
                "pe":              ind.get("pe"),
                "pb":              ind.get("pb"),
                "roe":             ind.get("roe"),
                "roa":             ind.get("roa"),
                "eps":             ind.get("eps"),
                "revenue_growth":  growth_data.get("revenue_growth"),
                "profit_growth":   growth_data.get("profit_growth"),
                "score_details":   row.get("score_details", ""),
            })

    logger.info("Report saved: %s", filepath)
    print(f"CSV saved → {filepath}")


# ---------- helpers ----------

def _fmt(val) -> str:
    if val is None:
        return "N/A"
    try:
        return f"{float(val):.1f}"
    except (TypeError, ValueError):
        return str(val)


def _get_growth(code: str) -> dict:
    """Lazy import to avoid circular dependency at module load time."""
    import analyzer
    return analyzer.get_growth_metrics(code)
