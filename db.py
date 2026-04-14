# db.py — SQLite database setup and helpers

import sqlite3
import logging
from datetime import datetime
from config import DB_PATH

logger = logging.getLogger(__name__)


def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    """Create all tables if they don't exist."""
    conn = get_connection()
    cur = conn.cursor()

    cur.executescript("""
        CREATE TABLE IF NOT EXISTS stocks (
            code        TEXT PRIMARY KEY,
            floor       TEXT,
            name        TEXT,
            industry    TEXT,
            updated_at  TEXT
        );

        CREATE TABLE IF NOT EXISTS financial_indicators (
            code        TEXT,
            year        INTEGER,
            quarter     INTEGER,
            pe          REAL,
            pb          REAL,
            roe         REAL,
            roa         REAL,
            eps         REAL,
            fetched_at  TEXT,
            PRIMARY KEY (code, year, quarter)
        );

        CREATE TABLE IF NOT EXISTS financial_statements (
            code              TEXT,
            year              INTEGER,
            quarter           INTEGER,
            revenue           REAL,
            gross_profit      REAL,
            net_profit        REAL,
            total_assets      REAL,
            total_liabilities REAL,
            equity            REAL,
            cash              REAL,
            operating_cf      REAL,
            fetched_at        TEXT,
            PRIMARY KEY (code, year, quarter)
        );

        CREATE TABLE IF NOT EXISTS stock_scores (
            code           TEXT,
            score          INTEGER,
            max_score      INTEGER,
            recommendation TEXT,
            score_details  TEXT,
            scored_at      TEXT,
            PRIMARY KEY (code, scored_at)
        );
    """)

    conn.commit()
    conn.close()
    logger.info("Database initialized: %s", DB_PATH)


# ---------- stocks ----------

def upsert_stocks(stocks: list[dict]):
    now = datetime.utcnow().isoformat()
    conn = get_connection()
    conn.executemany(
        """INSERT INTO stocks (code, floor, name, industry, updated_at)
           VALUES (:code, :floor, :name, :industry, :updated_at)
           ON CONFLICT(code) DO UPDATE SET
               floor=excluded.floor, name=excluded.name,
               industry=excluded.industry, updated_at=excluded.updated_at""",
        [{**s, "updated_at": now} for s in stocks],
    )
    conn.commit()
    conn.close()


def get_all_stock_codes() -> list[str]:
    conn = get_connection()
    rows = conn.execute("SELECT code FROM stocks ORDER BY code").fetchall()
    conn.close()
    return [r["code"] for r in rows]


# ---------- financial_indicators ----------

def upsert_financial_indicators(rows: list[dict]):
    now = datetime.utcnow().isoformat()
    conn = get_connection()
    conn.executemany(
        """INSERT INTO financial_indicators
               (code, year, quarter, pe, pb, roe, roa, eps, fetched_at)
           VALUES (:code, :year, :quarter, :pe, :pb, :roe, :roa, :eps, :fetched_at)
           ON CONFLICT(code, year, quarter) DO UPDATE SET
               pe=excluded.pe, pb=excluded.pb, roe=excluded.roe,
               roa=excluded.roa, eps=excluded.eps, fetched_at=excluded.fetched_at""",
        [{**r, "fetched_at": now} for r in rows],
    )
    conn.commit()
    conn.close()


def get_latest_indicators(code: str) -> dict | None:
    """Return the most recent quarterly indicator row for a stock."""
    conn = get_connection()
    row = conn.execute(
        """SELECT * FROM financial_indicators
           WHERE code = ?
           ORDER BY year DESC, quarter DESC
           LIMIT 1""",
        (code,),
    ).fetchone()
    conn.close()
    return dict(row) if row else None


# ---------- financial_statements ----------

def upsert_financial_statements(rows: list[dict]):
    now = datetime.utcnow().isoformat()
    conn = get_connection()
    conn.executemany(
        """INSERT INTO financial_statements
               (code, year, quarter, revenue, gross_profit, net_profit,
                total_assets, total_liabilities, equity, cash, operating_cf, fetched_at)
           VALUES (:code, :year, :quarter, :revenue, :gross_profit, :net_profit,
                   :total_assets, :total_liabilities, :equity, :cash, :operating_cf, :fetched_at)
           ON CONFLICT(code, year, quarter) DO UPDATE SET
               revenue=excluded.revenue, gross_profit=excluded.gross_profit,
               net_profit=excluded.net_profit, total_assets=excluded.total_assets,
               total_liabilities=excluded.total_liabilities, equity=excluded.equity,
               cash=excluded.cash, operating_cf=excluded.operating_cf,
               fetched_at=excluded.fetched_at""",
        [{**r, "fetched_at": now} for r in rows],
    )
    conn.commit()
    conn.close()


def get_statements_history(code: str, limit: int = 8) -> list[dict]:
    """Return up to `limit` quarters of statements, newest first."""
    conn = get_connection()
    rows = conn.execute(
        """SELECT * FROM financial_statements
           WHERE code = ?
           ORDER BY year DESC, quarter DESC
           LIMIT ?""",
        (code, limit),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ---------- stock_scores ----------

def upsert_score(code: str, score: int, max_score: int, recommendation: str, details: str):
    now = datetime.utcnow().date().isoformat()  # one record per day
    conn = get_connection()
    conn.execute(
        """INSERT INTO stock_scores (code, score, max_score, recommendation, score_details, scored_at)
           VALUES (?, ?, ?, ?, ?, ?)
           ON CONFLICT(code, scored_at) DO UPDATE SET
               score=excluded.score, max_score=excluded.max_score,
               recommendation=excluded.recommendation, score_details=excluded.score_details""",
        (code, score, max_score, recommendation, details, now),
    )
    conn.commit()
    conn.close()


def get_today_scores() -> list[dict]:
    today = datetime.utcnow().date().isoformat()
    conn = get_connection()
    rows = conn.execute(
        """SELECT s.*, st.name, st.floor, st.industry
           FROM stock_scores s
           LEFT JOIN stocks st ON s.code = st.code
           WHERE scored_at = ?
           ORDER BY score DESC, s.code""",
        (today,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]
