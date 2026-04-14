# main.py — Daily orchestrator for VN Stock Financial Report System
#
# Usage:
#   python main.py                  # full run: fetch + score + report
#   python main.py --limit 20       # test with first 20 stocks
#   python main.py --debug VCB      # print raw API response for VCB
#   python main.py --analyze-only   # skip fetching, re-score from existing DB data
#   python main.py --report-only    # only print today's report (no fetch/score)
#   python main.py --save-csv       # also export report_{date}.csv

import sys
import logging
import json
from datetime import datetime

import db
import fetcher
import scorer
import report

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)


def parse_args(argv: list[str]) -> dict:
    args = {
        "limit":        None,
        "debug":        None,
        "analyze_only": False,
        "report_only":  False,
        "save_csv":     False,
    }
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok == "--limit" and i + 1 < len(argv):
            args["limit"] = int(argv[i + 1])
            i += 2
        elif tok == "--debug" and i + 1 < len(argv):
            args["debug"] = argv[i + 1]
            i += 2
        elif tok == "--analyze-only":
            args["analyze_only"] = True
            i += 1
        elif tok == "--report-only":
            args["report_only"] = True
            i += 1
        elif tok == "--save-csv":
            args["save_csv"] = True
            i += 1
        else:
            i += 1
    return args


def step_fetch(limit: int | None):
    """Step 1 — fetch all stock lists and financial data from VNDirect."""
    logger.info("=== STEP 1: Fetching stock list ===")
    stocks = fetcher.fetch_all_stocks()
    if not stocks:
        logger.error("No stocks returned from API. Check network / API availability.")
        return []

    db.upsert_stocks(stocks)
    logger.info("Fetched %d stocks.", len(stocks))

    codes = [s["code"] for s in stocks]
    if limit:
        codes = codes[:limit]
        logger.info("Limited to first %d stocks for this run.", limit)

    logger.info("=== STEP 2: Fetching financial data (%d stocks) ===", len(codes))
    total = len(codes)
    for i, code in enumerate(codes, 1):
        if i % 50 == 0 or i == total:
            logger.info("  Progress: %d / %d", i, total)
        try:
            ind_rows = fetcher.fetch_financial_indicators(code)
            if ind_rows:
                db.upsert_financial_indicators(ind_rows)

            stm_rows = fetcher.fetch_financial_statements(code)
            if stm_rows:
                db.upsert_financial_statements(stm_rows)
        except Exception as e:
            logger.warning("  [%s] fetch failed: %s", code, e)

    return codes


def step_score(codes: list[str]):
    """Step 3 — score every stock and persist to DB."""
    logger.info("=== STEP 3: Scoring %d stocks ===", len(codes))
    results = scorer.score_all_stocks(codes)
    buy_count = sum(1 for r in results if r["recommendation"] in ("BUY", "STRONG BUY"))
    logger.info("Scoring done. Buy candidates: %d", buy_count)
    return results


def run_debug(code: str):
    """Print raw API responses for a single stock (field-name inspection)."""
    print(f"\n=== DEBUG: raw API response for [{code}] ===\n")
    raw = fetcher.fetch_raw(code)
    print("--- financialIndicator ---")
    data_ind = raw["indicators"].get("data", [])
    if data_ind:
        print(json.dumps(data_ind[0], indent=2, ensure_ascii=False))
    else:
        print("(no data)")
    print("\n--- financialStatements ---")
    data_stm = raw["statements"].get("data", [])
    if data_stm:
        print(json.dumps(data_stm[0], indent=2, ensure_ascii=False))
    else:
        print("(no data)")
    print()


def main():
    args = parse_args(sys.argv[1:])

    # Debug mode — just print raw API and exit
    if args["debug"]:
        run_debug(args["debug"].upper())
        return

    # Init DB (idempotent)
    db.init_db()

    if args["report_only"]:
        report.print_report()
        if args["save_csv"]:
            report.save_csv()
        return

    start = datetime.now()
    logger.info("VN Stock Financial Report — %s", start.strftime("%Y-%m-%d %H:%M"))

    if args["analyze_only"]:
        codes = db.get_all_stock_codes()
        if not codes:
            logger.error("No stocks in DB. Run without --analyze-only first.")
            return
    else:
        codes = step_fetch(args["limit"])
        if not codes:
            return

    step_score(codes)

    elapsed = (datetime.now() - start).total_seconds()
    logger.info("Done in %.0f seconds.", elapsed)

    report.print_report()
    if args["save_csv"]:
        report.save_csv()


if __name__ == "__main__":
    main()
