# e2e_test.py — End-to-end backtest for the scoring model
#
# Logic:
#   For each test stock, take the 2 most recent quarterly "báo cáo tài chính".
#   Score the stock using ONLY data available up to that quarter (point-in-time).
#   Estimate the publication date of each report.
#   Fetch real stock price:
#       - ENTRY : close price on pub_date + 1 trading day
#       - EXIT  : close price 5 trading days after entry (pub_date + ~6 calendar days)
#   PASS        : model says BUY/STRONG BUY  AND  price went UP after 5 trading days
#   CHECK AGAIN : all other cases
#
# Usage:
#   python e2e_test.py                      # run on default test stocks, latest 4 quarters
#   python e2e_test.py --quarters 4 VCB FPT VNM HPG
#   python e2e_test.py --quarters 8 --years 2024,2025 --market-band 2.5
#   python e2e_test.py --quarters 8 --years 2024,2025 --stable-only

import sys
import time
import logging
from datetime import date, timedelta

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)

# Suppress vnstock startup banners in log
logging.getLogger("vnstock").setLevel(logging.WARNING)
logging.getLogger("vnai").setLevel(logging.WARNING)

# ---------- constants ----------

DEFAULT_TEST_STOCKS = ["VCB", "FPT", "VNM", "HPG", "MWG", "REE", "PNJ", "DHG"]

# Seconds to wait between each stock to respect the 20 req/min guest limit
# Each stock needs ~5 API calls (income, balance, cashflow, price×2)
API_DELAY_PER_STOCK = 18  # 5 calls × 3s + buffer → safe under 20/min
MAX_API_RETRIES = 3
RETRY_BACKOFF_SEC = 4

# Days after quarter-end that the company is expected to publish
Q_PUB_OFFSET = {1: 45, 2: 45, 3: 45, 4: 75}  # Q4 takes longer (audited)

# Score threshold to call "BUY" direction
BUY_THRESHOLD = 5  # ≥5/8 → BUY or STRONG BUY

# Market regime filter: treat windows with absolute VNINDEX 5-day move <= band as "stable"
MARKET_STABLE_BAND_DEFAULT = 2.5


# ---------- date helpers ----------

def quarter_end(year: int, quarter: int) -> date:
    ends = {1: date(year, 3, 31), 2: date(year, 6, 30),
            3: date(year, 9, 30), 4: date(year, 12, 31)}
    return ends[quarter]


def estimate_pub_date(year: int, quarter: int) -> date:
    """Estimated date when the quarterly report was published publicly."""
    return quarter_end(year, quarter) + timedelta(days=Q_PUB_OFFSET[quarter])


# ---------- data fetching ----------

def _fetch_df(stock_obj, method_name: str, period: str = "quarter"):
    """Call a vnstock finance method and return DataFrame or None."""
    time.sleep(3)  # respect 20 req/min limit (3s per call = 20/min max)
    try:
        method = getattr(stock_obj.finance, method_name)
        df = method(period=period)
        if df is None or df.empty:
            return None
        return df
    except Exception as e:
        logger.warning("  fetch %s failed: %s", method_name, e)
        return None


def fetch_financial_data(code: str) -> dict | None:
    """
    Fetch income statement, balance sheet, and cash flow for `code` via vnstock.
    Returns dict with keys: 'income', 'balance', 'cashflow' (DataFrames sorted newest-first).
    Returns None on total failure.
    """
    from vnstock import Vnstock

    stock = None
    for attempt in range(1, MAX_API_RETRIES + 1):
        try:
            stock = Vnstock().stock(symbol=code, source="VCI")
            break
        except Exception as e:
            logger.warning("[%s] init attempt %d/%d failed: %s",
                           code, attempt, MAX_API_RETRIES, e)
            if attempt < MAX_API_RETRIES:
                time.sleep(RETRY_BACKOFF_SEC * attempt)
    if stock is None:
        logger.warning("[%s] Unable to initialize stock client after retries.", code)
        return None

    income   = _fetch_df(stock, "income_statement")
    balance  = _fetch_df(stock, "balance_sheet")
    cashflow = _fetch_df(stock, "cash_flow")

    if income is None:
        logger.warning("[%s] No income statement data, skipping.", code)
        return None

    # Sort newest quarter first
    for df in [income, balance, cashflow]:
        if df is not None:
            df.sort_values(["yearReport", "lengthReport"], ascending=[False, False], inplace=True)
            df.reset_index(drop=True, inplace=True)

    return {"income": income, "balance": balance, "cashflow": cashflow}


def fetch_prices(code: str, start: date, end: date) -> list[tuple[date, float]]:
    """
    Return list of (date, close_price) sorted ascending within [start, end].
    """
    from vnstock import Vnstock

    for attempt in range(1, MAX_API_RETRIES + 1):
        try:
            stock = Vnstock().stock(symbol=code, source="VCI")
            time.sleep(3)  # respect rate limit
            df = stock.quote.history(
                start=start.isoformat(),
                end=end.isoformat(),
                interval="1D",
            )
            break
        except Exception as e:
            logger.warning("[%s] price attempt %d/%d failed: %s",
                           code, attempt, MAX_API_RETRIES, e)
            if attempt < MAX_API_RETRIES:
                time.sleep(RETRY_BACKOFF_SEC * attempt)
            else:
                return []

    if df is None or df.empty:
        return []

    df = df.sort_values("time").reset_index(drop=True)
    result = []
    for _, row in df.iterrows():
        d = row["time"]
        if hasattr(d, "date"):
            d = d.date()
        result.append((d, float(row["close"])))
    return result


def fetch_index_prices(start: date, end: date) -> list[tuple[date, float]]:
    """Return VNINDEX close prices in the window [start, end]."""
    return fetch_prices("VNINDEX", start, end)


def get_first_price_on_or_after(prices: list[tuple[date, float]], target: date) -> float | None:
    """Return the close price of the first trading day on or after `target`."""
    for d, close in prices:
        if d >= target:
            return close
    return None


def get_nth_price_after(prices: list[tuple[date, float]], entry_date: date, n: int = 5) -> float | None:
    """Return the close price of the N-th trading day strictly after `entry_date`."""
    after = [(d, c) for d, c in prices if d > entry_date]
    if len(after) < n:
        return None
    return after[n - 1][1]


# ---------- point-in-time scoring ----------

def _safe(val, default=None):
    try:
        f = float(val)
        return None if (f != f) else f  # NaN check
    except (TypeError, ValueError):
        return default


def _col(df, *names):
    """Return first column in df that matches any of `names` (case-insensitive partial)."""
    if df is None:
        return None
    lower_map = {c.lower(): c for c in df.columns}
    for name in names:
        for key, orig in lower_map.items():
            if name.lower() in key:
                return orig
    return None


def score_at_quarter(
    code: str,
    year: int,
    quarter: int,
    data: dict,
) -> dict:
    """
    Score a stock using ONLY rows from `year/quarter` and earlier.

    Returns dict with: score, max_score, recommendation, details, raw metrics.
    """
    inc = data["income"]
    bal = data["balance"]
    cf  = data["cashflow"]

    # Filter to rows up to and including this quarter
    def _up_to(df):
        if df is None:
            return None
        mask = (df["yearReport"] < year) | (
            (df["yearReport"] == year) & (df["lengthReport"] <= quarter)
        )
        sub = df[mask].copy()
        return sub if not sub.empty else None

    inc_sub = _up_to(inc)
    bal_sub = _up_to(bal)
    cf_sub  = _up_to(cf)

    metrics = _extract_metrics(inc_sub, bal_sub, cf_sub)

    # --- Scoring criteria ---
    criteria = [
        ("ROE >= 15%",                   lambda m: m["roe"] is not None and m["roe"] >= 15),
        ("Revenue YoY growth > 10%",     lambda m: m["rev_yoy"] is not None and m["rev_yoy"] > 10),
        ("Net profit YoY growth > 10%",  lambda m: m["profit_yoy"] is not None and m["profit_yoy"] > 10),
        ("Positive operating cash flow", lambda m: m["op_cf"] is not None and m["op_cf"] > 0),
        ("Debt/Equity < 2",              lambda m: (
            m["liabilities"] is not None and m["equity"] is not None
            and m["equity"] != 0
            and abs(m["liabilities"] / m["equity"]) < 2
        )),
        ("Gross margin > 0",             lambda m: m["gross_profit"] is not None and m["gross_profit"] > 0),
        ("Net profit > 0",               lambda m: m["net_profit"] is not None and m["net_profit"] > 0),
        ("Profit > 5% of Revenue",       lambda m: (
            m["net_profit"] is not None and m["revenue"] is not None
            and m["revenue"] > 0
            and m["net_profit"] / m["revenue"] > 0.05
        )),
        ("Total assets YoY growth > 5%", lambda m: m["assets_yoy"] is not None and m["assets_yoy"] > 5),
        ("Equity YoY growth > 5%",       lambda m: m["equity_yoy"] is not None and m["equity_yoy"] > 5),
    ]

    max_score = len(criteria)
    score = 0
    details = {}
    for label, fn in criteria:
        passed = False
        try:
            passed = bool(fn(metrics))
        except Exception:
            pass
        details[label] = passed
        if passed:
            score += 1

    if score >= 8:
        rec = "STRONG BUY"
    elif score >= 6:
        rec = "BUY"
    elif score >= 4:
        rec = "HOLD"
    else:
        rec = "SKIP"

    return {
        "score":           score,
        "max_score":       max_score,
        "recommendation":  rec,
        "details":         details,
        "metrics":         metrics,
    }


def _extract_metrics(inc, bal, cf) -> dict:
    """Pull key numbers from point-in-time DataFrames."""
    m = {k: None for k in ["roe", "rev_yoy", "profit_yoy", "op_cf",
                            "liabilities", "equity", "gross_profit",
                            "net_profit", "revenue", "assets_yoy", "equity_yoy"]}

    if inc is not None and len(inc) > 0:
        rev_col     = _col(inc, "revenue (bn")
        rev_yoy_col = _col(inc, "revenue yoy")
        prof_col    = _col(inc, "net profit for the year", "attributable to parent")
        gp_col      = _col(inc, "gross profit")

        m["revenue"]     = _safe(inc.iloc[0].get(rev_col) if rev_col else None)
        m["rev_yoy"]     = _safe(inc.iloc[0].get(rev_yoy_col) if rev_yoy_col else None)
        m["gross_profit"]= _safe(inc.iloc[0].get(gp_col) if gp_col else None)
        m["net_profit"]  = _safe(inc.iloc[0].get(prof_col) if prof_col else None)

        # If rev_yoy is a fraction (0.15) convert to percent (15)
        if m["rev_yoy"] is not None and abs(m["rev_yoy"]) <= 2.0:
            m["rev_yoy"] = round(m["rev_yoy"] * 100, 2)

        # YoY net profit: compare quarter N vs quarter N-4
        if prof_col and len(inc) >= 5:
            latest     = _safe(inc.iloc[0][prof_col])
            year_ago   = _safe(inc.iloc[4][prof_col])
            if latest is not None and year_ago is not None and year_ago != 0:
                m["profit_yoy"] = round((latest - year_ago) / abs(year_ago) * 100, 2)

    if bal is not None and len(bal) > 0:
        assets_col = _col(bal, "total assets")
        eq_col  = _col(bal, "owner's equity", "equity(bn", "equity (bn")
        lib_col = _col(bal, "liabilities (bn")
        total_assets = _safe(bal.iloc[0].get(assets_col) if assets_col else None)
        m["equity"]     = _safe(bal.iloc[0].get(eq_col) if eq_col else None)
        m["liabilities"]= _safe(bal.iloc[0].get(lib_col) if lib_col else None)

        # ROE = (Net Profit × 4) / Equity   (annualised quarterly)
        if m["net_profit"] is not None and m["equity"] and m["equity"] > 0:
            m["roe"] = round((m["net_profit"] * 4) / m["equity"] * 100, 2)

        if len(bal) >= 5:
            year_ago_assets = _safe(bal.iloc[4].get(assets_col) if assets_col else None)
            year_ago_equity = _safe(bal.iloc[4].get(eq_col) if eq_col else None)
            if total_assets is not None and year_ago_assets not in (None, 0):
                m["assets_yoy"] = round((total_assets - year_ago_assets) / abs(year_ago_assets) * 100, 2)
            if m["equity"] is not None and year_ago_equity not in (None, 0):
                m["equity_yoy"] = round((m["equity"] - year_ago_equity) / abs(year_ago_equity) * 100, 2)

    if cf is not None and len(cf) > 0:
        cf_col = _col(cf, "net cash inflows/outflows from operating",
                      "net cash flows from operating", "cfo")
        m["op_cf"] = _safe(cf.iloc[0].get(cf_col) if cf_col else None)

    return m


# ---------- E2E test runner ----------

def run_test(
    codes: list[str],
    num_quarters: int = 4,
    years_filter: set[int] | None = None,
    phase_filter: set[int] | None = None,
    market_band: float = MARKET_STABLE_BAND_DEFAULT,
):
    results = []
    for idx, code in enumerate(codes):
        if idx > 0:
            logger.info("Waiting %ds before next stock (rate limit)...", API_DELAY_PER_STOCK)
            time.sleep(API_DELAY_PER_STOCK)
        logger.info("=== Testing %s ===", code)
        data = fetch_financial_data(code)
        if data is None:
            continue

        inc = data["income"]
        available_quarters = list(
            zip(inc["yearReport"].tolist(), inc["lengthReport"].tolist())
        )

        if len(available_quarters) < 5:
            logger.warning("[%s] Not enough quarters (%d). Need ≥5 for YoY. Skipping.",
                           code, len(available_quarters))
            continue

        filtered_quarters = []
        for y, q in available_quarters:
            y, q = int(y), int(q)
            if years_filter and y not in years_filter:
                continue
            if phase_filter and q not in phase_filter:
                continue
            filtered_quarters.append((y, q))

        # Take latest N after filter
        test_quarters = filtered_quarters[:num_quarters]
        if not test_quarters:
            logger.warning("[%s] No quarter matches filters. Skipping.", code)
            continue

        for year, quarter in test_quarters:
            year, quarter = int(year), int(quarter)
            pub_date  = estimate_pub_date(year, quarter)
            entry_date = pub_date + timedelta(days=1)   # day after publication
            price_start = pub_date
            price_end   = pub_date + timedelta(days=20)  # window to collect 6 trading days

            logger.info("  Q%d/%d  pub≈%s  entry≈%s", quarter, year, pub_date, entry_date)

            try:
                prices = fetch_prices(code, price_start, price_end)
                entry_price = get_first_price_on_or_after(prices, entry_date)
                exit_price  = get_nth_price_after(prices, entry_date, n=5) if entry_price else None

                idx_prices = fetch_index_prices(price_start, price_end)
                idx_entry = get_first_price_on_or_after(idx_prices, entry_date)
                idx_exit  = get_nth_price_after(idx_prices, entry_date, n=5) if idx_entry else None

                if entry_price is None or exit_price is None:
                    logger.warning("  [%s Q%d/%d] price data unavailable in window %s→%s",
                                   code, quarter, year, price_start, price_end)
                    result_row = _make_row(code, year, quarter, pub_date,
                                           None, None, None, None, None)
                    results.append(result_row)
                    continue

                pct_change = round((exit_price - entry_price) / entry_price * 100, 2)
                price_up   = pct_change > 0

                market_change = None
                alpha_change = None
                stable_market = None
                if idx_entry is not None and idx_exit is not None and idx_entry != 0:
                    market_change = round((idx_exit - idx_entry) / idx_entry * 100, 2)
                    alpha_change = round(pct_change - market_change, 2)
                    stable_market = abs(market_change) <= market_band

                score_result = score_at_quarter(code, year, quarter, data)
                rec = score_result["recommendation"]
                score = score_result["score"]
                max_score = score_result["max_score"]

                model_buys = rec in ("BUY", "STRONG BUY")
                passed = model_buys and price_up

                result_row = _make_row(
                    code, year, quarter, pub_date,
                    entry_price, exit_price, pct_change,
                    score_result, passed, price_up,
                    market_change, alpha_change, stable_market,
                )
                results.append(result_row)

                status = "PASS ✓" if passed else "CHECK AGAIN"
                logger.info("  → Score %d/%d (%s)  price %+.2f%%  %s",
                            score, max_score, rec, pct_change, status)
            except Exception as e:
                logger.warning("  [%s Q%d/%d] processing failed: %s", code, quarter, year, e)
                results.append(_make_row(code, year, quarter, pub_date,
                                         None, None, None, None, None))

    return results


def _make_row(code, year, quarter, pub_date,
              entry, exit_, pct, score_result, passed, price_up=None,
              market_change=None, alpha_change=None, stable_market=None):
    row = {
        "code":           code,
        "year":           year,
        "quarter":        quarter,
        "pub_date":       pub_date,
        "entry_price":    entry,
        "exit_price":     exit_,
        "pct_change":     pct,
        "passed":         passed,
        "price_up":       price_up,
        "market_change":  market_change,
        "alpha_change":   alpha_change,
        "stable_market":  stable_market,
    }
    if score_result:
        row.update({
            "score":          score_result["score"],
            "max_score":      score_result["max_score"],
            "recommendation": score_result["recommendation"],
            "metrics":        score_result["metrics"],
            "details":        score_result["details"],
        })
    else:
        row.update({"score": None, "max_score": None,
                    "recommendation": None, "metrics": {}, "details": {}})
    return row


# ---------- report ----------

def print_results(results: list[dict]):
    print()
    print("=" * 100)
    print("  E2E BACKTEST RESULTS")
    print("=" * 100)
    print(f"  {'CODE':<6} {'QTR':<8} {'PUB DATE':<12} {'REC':<12} "
          f"{'SCORE':<8} {'ENTRY':>8} {'EXIT':>8} {'CHG%':>7} {'MKT%':>7} {'ALPHA%':>8}  {'RESULT'}")
    print("-" * 100)

    passed_count = 0
    check_again_count = 0
    no_data_count = 0

    buy_correct = 0
    buy_check_again = 0
    skip_check_again = 0

    for r in results:
        if r["passed"] is None:
            status = "NO DATA"
            no_data_count += 1
        elif r["passed"]:
            status = "PASS ✓"
            passed_count += 1
        else:
            status = "CHECK AGAIN"
            check_again_count += 1

        qtr_str = f"Q{r['quarter']}/{r['year']}"
        entry   = f"{r['entry_price']:.2f}" if r["entry_price"] else "N/A"
        exit_   = f"{r['exit_price']:.2f}"  if r["exit_price"]  else "N/A"
        pct     = f"{r['pct_change']:+.2f}%" if r["pct_change"] is not None else "N/A"
        mkt     = f"{r['market_change']:+.2f}%" if r.get("market_change") is not None else "N/A"
        alpha   = f"{r['alpha_change']:+.2f}%" if r.get("alpha_change") is not None else "N/A"
        rec     = r["recommendation"] or "N/A"
        score   = f"{r['score']}/{r['max_score']}" if r["score"] is not None else "N/A"

        print(f"  {r['code']:<6} {qtr_str:<8} {str(r['pub_date']):<12} {rec:<12} "
              f"{score:<8} {entry:>8} {exit_:>8} {pct:>7} {mkt:>7} {alpha:>8}  {status}")

        # Detailed criteria breakdown
        if r["details"]:
            passed_criteria = [k for k, v in r["details"].items() if v]
            failed_criteria = [k for k, v in r["details"].items() if not v]
            if failed_criteria:
                print(f"          {'':6} FAIL criteria: {', '.join(failed_criteria)}")

        # Match user rule: only BUY+UP is PASS; others are CHECK AGAIN.
        if r["passed"] is not None and r["recommendation"]:
            model_buys = r["recommendation"] in ("BUY", "STRONG BUY")
            price_up   = r["pct_change"] is not None and r["pct_change"] > 0
            if model_buys and price_up:
                buy_correct += 1
            elif model_buys and not price_up:
                buy_check_again += 1
            else:
                skip_check_again += 1

    print("=" * 100)
    total_evaluated = passed_count + check_again_count
    accuracy = (passed_count / total_evaluated * 100) if total_evaluated else 0
    print(f"\n  OVERALL ACCURACY : {passed_count}/{total_evaluated} = {accuracy:.1f}%")
    print(f"  CHECK AGAIN      : {check_again_count} case(s)")
    print(f"  No price data    : {no_data_count} case(s)")
    print()
    print("  Signal Outcome Breakdown:")
    print(f"    BUY signal & price UP            (PASS)        : {buy_correct}")
    print(f"    BUY signal & price not UP        (CHECK AGAIN) : {buy_check_again}")
    print(f"    HOLD/SKIP signal (any price move)(CHECK AGAIN) : {skip_check_again}")
    print()
    if total_evaluated > 0:
        verdict = "PASS" if accuracy >= 60 else "CHECK AGAIN"
        print(f"  VERDICT: {verdict}  (threshold = 60%)")
    print("=" * 100)
    print()


def print_quarter_phase_analysis(results: list[dict]):
    """Show performance by quarter-phase (Q1-Q4) across the tested year."""
    eval_rows = [r for r in results if r.get("pct_change") is not None]
    if not eval_rows:
        return

    print("=" * 100)
    print("  QUARTER-PHASE ANALYSIS (PAST YEAR)")
    print("=" * 100)
    print(f"  {'PHASE':<8} {'CASES':<6} {'AVG CHG%':>9} {'AVG MKT%':>9} {'AVG ALPHA%':>11} {'UP RATE%':>9} {'PASS':>6} {'CHECK':>7}")
    print("-" * 100)

    for q in (1, 2, 3, 4):
        rows = [r for r in eval_rows if int(r.get("quarter", 0)) == q]
        if not rows:
            continue
        avg_chg = sum(r["pct_change"] for r in rows) / len(rows)
        market_vals = [r["market_change"] for r in rows if r.get("market_change") is not None]
        alpha_vals = [r["alpha_change"] for r in rows if r.get("alpha_change") is not None]
        avg_mkt = (sum(market_vals) / len(market_vals)) if market_vals else 0.0
        avg_alpha = (sum(alpha_vals) / len(alpha_vals)) if alpha_vals else 0.0
        up_rate = sum(1 for r in rows if r["pct_change"] > 0) / len(rows) * 100
        pass_count = sum(1 for r in rows if r.get("passed") is True)
        check_count = sum(1 for r in rows if r.get("passed") is False)
        print(f"  Q{q:<7} {len(rows):<6} {avg_chg:>9.2f} {avg_mkt:>9.2f} {avg_alpha:>11.2f} {up_rate:>9.1f} {pass_count:>6} {check_count:>7}")
    print("=" * 100)
    print()


def print_factor_importance(results: list[dict]):
    """
    Diagnose which financial-statement criteria are associated with price increases.
    """
    eval_rows = [r for r in results if r.get("pct_change") is not None and r.get("details")]
    if not eval_rows:
        return

    criteria_order = list(eval_rows[0]["details"].keys())

    print("=" * 120)
    print("  FACTOR IMPORTANCE FROM BCTC (WHAT MATTERS FOR PRICE INCREASE)")
    print("=" * 120)
    print(f"  {'CRITERION':<40} {'N(PASS)':>8} {'UP%|PASS':>10} {'UP%|FAIL':>10} {'LIFT':>8} {'AVG%|PASS':>11} {'AVG%|FAIL':>11}")
    print("-" * 120)

    rows_out = []
    for crit in criteria_order:
        rows_pass = [r for r in eval_rows if r["details"].get(crit) is True]
        rows_fail = [r for r in eval_rows if r["details"].get(crit) is False]
        if not rows_pass or not rows_fail:
            continue

        up_pass = sum(1 for r in rows_pass if r["pct_change"] > 0) / len(rows_pass) * 100
        up_fail = sum(1 for r in rows_fail if r["pct_change"] > 0) / len(rows_fail) * 100
        avg_pass = sum(r["pct_change"] for r in rows_pass) / len(rows_pass)
        avg_fail = sum(r["pct_change"] for r in rows_fail) / len(rows_fail)
        lift = up_pass - up_fail

        rows_out.append((crit, len(rows_pass), up_pass, up_fail, lift, avg_pass, avg_fail))

    rows_out.sort(key=lambda x: x[4], reverse=True)
    for crit, n_pass, up_pass, up_fail, lift, avg_pass, avg_fail in rows_out:
        print(f"  {crit:<40} {n_pass:>8} {up_pass:>10.1f} {up_fail:>10.1f} {lift:>8.1f} {avg_pass:>11.2f} {avg_fail:>11.2f}")

    print("-" * 120)
    print("  Notes:")
    print("  - LIFT > 0 means this criterion is associated with higher chance of stock increasing.")
    print("  - AVG%|PASS vs AVG%|FAIL compares average 5-day return when criterion passes/fails.")
    print("=" * 120)
    print()


def print_stable_market_factor_importance(results: list[dict], market_band: float):
    """
    Factor importance on stable market windows only to reduce macro-event noise.
    """
    stable_rows = [
        r for r in results
        if r.get("pct_change") is not None
        and r.get("details")
        and r.get("stable_market") is True
    ]

    print("=" * 120)
    print(f"  STABLE-MARKET FACTOR IMPORTANCE (|VNINDEX 5D| <= {market_band:.2f}%)")
    print("=" * 120)
    if not stable_rows:
        print("  No stable-market samples found with current filter.")
        print("=" * 120)
        print()
        return

    print(f"  Stable samples: {len(stable_rows)}")

    criteria_order = list(stable_rows[0]["details"].keys())
    print(f"  {'CRITERION':<40} {'N(PASS)':>8} {'UP%|PASS':>10} {'UP%|FAIL':>10} {'LIFT':>8} {'ALPHA|P':>9} {'ALPHA|F':>9}")
    print("-" * 120)

    out = []
    for crit in criteria_order:
        rows_pass = [r for r in stable_rows if r["details"].get(crit) is True]
        rows_fail = [r for r in stable_rows if r["details"].get(crit) is False]
        if not rows_pass or not rows_fail:
            continue

        up_pass = sum(1 for r in rows_pass if r["pct_change"] > 0) / len(rows_pass) * 100
        up_fail = sum(1 for r in rows_fail if r["pct_change"] > 0) / len(rows_fail) * 100
        lift = up_pass - up_fail

        alpha_p_vals = [r["alpha_change"] for r in rows_pass if r.get("alpha_change") is not None]
        alpha_f_vals = [r["alpha_change"] for r in rows_fail if r.get("alpha_change") is not None]
        alpha_p = (sum(alpha_p_vals) / len(alpha_p_vals)) if alpha_p_vals else 0.0
        alpha_f = (sum(alpha_f_vals) / len(alpha_f_vals)) if alpha_f_vals else 0.0

        out.append((crit, len(rows_pass), up_pass, up_fail, lift, alpha_p, alpha_f))

    out.sort(key=lambda x: (x[4], x[5] - x[6]), reverse=True)
    for crit, n_pass, up_pass, up_fail, lift, alpha_p, alpha_f in out:
        print(f"  {crit:<40} {n_pass:>8} {up_pass:>10.1f} {up_fail:>10.1f} {lift:>8.1f} {alpha_p:>9.2f} {alpha_f:>9.2f}")

    print("-" * 120)
    print("  Notes:")
    print("  - This table is designed for non-crisis windows, to focus on BCTC signal quality.")
    print("  - ALPHA|P and ALPHA|F are stock return minus VNINDEX return averages.")
    print("=" * 120)
    print()


def parse_args(argv: list[str]) -> tuple[list[str], int, set[int] | None, set[int] | None, float, bool]:
    """Parse CLI args.

    Supported:
      --quarters N
      --years 2024,2025
      --phases 1,2,3,4
      --market-band 2.5
      --stable-only
    """
    quarters = 4
    years_filter = None
    phase_filter = None
    market_band = MARKET_STABLE_BAND_DEFAULT
    stable_only = False
    codes = []
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok == "--quarters" and i + 1 < len(argv):
            try:
                quarters = int(argv[i + 1])
            except ValueError:
                pass
            i += 2
            continue
        if tok == "--years" and i + 1 < len(argv):
            vals = set()
            for x in argv[i + 1].split(","):
                x = x.strip()
                if x.isdigit():
                    vals.add(int(x))
            years_filter = vals or None
            i += 2
            continue
        if tok == "--phases" and i + 1 < len(argv):
            vals = set()
            for x in argv[i + 1].split(","):
                x = x.strip()
                if x.isdigit():
                    q = int(x)
                    if 1 <= q <= 4:
                        vals.add(q)
            phase_filter = vals or None
            i += 2
            continue
        if tok == "--market-band" and i + 1 < len(argv):
            try:
                market_band = float(argv[i + 1])
            except ValueError:
                pass
            i += 2
            continue
        if tok == "--stable-only":
            stable_only = True
            i += 1
            continue
        codes.append(tok)
        i += 1

    if quarters < 1:
        quarters = 1
    if quarters > 8:
        quarters = 8

    if not codes:
        codes = DEFAULT_TEST_STOCKS
    codes = [c.upper() for c in codes]
    return codes, quarters, years_filter, phase_filter, market_band, stable_only


# ---------- main ----------

if __name__ == "__main__":
    codes, quarters, years_filter, phase_filter, market_band, stable_only = parse_args(sys.argv[1:])
    print(f"\nRunning E2E backtest on: {', '.join(codes)}")
    print(f"Using latest quarters: {quarters}\n")
    if years_filter:
        print(f"Filter years: {sorted(years_filter)}")
    if phase_filter:
        print(f"Filter phases: {sorted(phase_filter)}")
    print(f"Stable market band (VNINDEX 5D): +/-{market_band}%")
    if stable_only:
        print("Stable-only insight: ON")
    print()

    results = run_test(
        codes,
        num_quarters=quarters,
        years_filter=years_filter,
        phase_filter=phase_filter,
        market_band=market_band,
    )

    if stable_only:
        results = [r for r in results if r.get("stable_market") is True or r.get("passed") is None]

    print_results(results)
    print_quarter_phase_analysis(results)
    print_factor_importance(results)
    print_stable_market_factor_importance(results, market_band)
