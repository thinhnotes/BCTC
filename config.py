# config.py — Central configuration for VN Stock Financial Report System

VNDIRECT_BASE = "https://finfo-api.vndirect.com.vn/v4"

# Local SQLite database file
DB_PATH = "vn_stocks.db"

# Number of quarters to fetch per stock (need 5 to calculate same-quarter YoY growth)
NUM_QUARTERS = 8

# Delay between API calls (seconds) to avoid rate limiting
REQUEST_DELAY = 0.3

# HTTP request timeout (seconds)
REQUEST_TIMEOUT = 30

# Scoring thresholds
SCORE_ROE_MIN = 15.0        # ROE >= 15% (after normalizing to %)
SCORE_ROA_MIN = 5.0         # ROA >= 5%
SCORE_PE_MAX = 20.0         # P/E < 20
SCORE_PB_MAX = 3.0          # P/B < 3
SCORE_REVENUE_GROWTH = 10.0 # Revenue YoY growth > 10%
SCORE_PROFIT_GROWTH = 10.0  # Net profit YoY growth > 10%
SCORE_DEBT_EQUITY_MAX = 2.0 # Total Liabilities / Equity < 2
SCORE_ASSET_GROWTH = 5.0    # Total assets YoY growth > 5%
SCORE_EQUITY_GROWTH = 5.0   # Equity YoY growth > 5%
