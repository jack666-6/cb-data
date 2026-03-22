"""
db_manager.py - SQLite 資料庫管理模組
負責建立/維護所有資料表，提供統一的讀寫介面。

資料表結構：
  cb_list        - 市場上所有可轉債 (CB) 清單
  stock_price    - 各 CB 股每日 OHLCV
  institutional  - 三大法人每日買賣超（張）
  shareholding   - 集保大戶/散戶持股%（週度）
  margin         - 融資融券餘額
  sync_log       - 每日更新記錄（方便 debug）
"""

import sqlite3
import os
from contextlib import contextmanager
import config

DB_PATH = os.path.join(os.path.dirname(__file__), "market_data.db")


# ======================================================
# 連線管理
# ======================================================
@contextmanager
def get_conn():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row       # 讓 fetchall 可以用 key 存取
    conn.execute("PRAGMA journal_mode=WAL")   # 允許讀寫同時進行
    conn.execute("PRAGMA synchronous=NORMAL") # 速度與安全性平衡
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ======================================================
# 建立資料表（如不存在才建）
# ======================================================
DDL = """
-- 可轉債清單（每日從 TaiwanStockConvertibleBondDailyOverview 更新）
CREATE TABLE IF NOT EXISTS cb_list (
    cb_id           TEXT NOT NULL,          -- 可轉債代號（5碼，如 37023）
    stock_id        TEXT NOT NULL,          -- 對應股票代號（4碼，如 3702）
    cb_name         TEXT,
    reference_price REAL,
    conversion_price REAL,
    due_date        TEXT,
    updated_date    TEXT NOT NULL,          -- 此筆資料的日期
    PRIMARY KEY (cb_id, updated_date)
);

-- 日 K 股價
CREATE TABLE IF NOT EXISTS stock_price (
    stock_id  TEXT NOT NULL,
    date      TEXT NOT NULL,
    open      REAL,
    high      REAL,
    low       REAL,
    close     REAL,
    volume    REAL,           -- 張
    PRIMARY KEY (stock_id, date)
);

-- 三大法人（外資/投信/自營）每日淨買超（張）
CREATE TABLE IF NOT EXISTS institutional (
    stock_id  TEXT NOT NULL,
    date      TEXT NOT NULL,
    foreign_net  REAL DEFAULT 0,
    trust_net    REAL DEFAULT 0,
    dealer_net   REAL DEFAULT 0,
    inst_total   REAL DEFAULT 0,
    PRIMARY KEY (stock_id, date)
);

-- 集保持股分布（週度，每週約更新一次）
CREATE TABLE IF NOT EXISTS shareholding (
    stock_id        TEXT NOT NULL,
    date            TEXT NOT NULL,
    big_holder_pct  REAL,    -- 400張以上大戶持股%
    retail_pct      REAL,    -- 30張以下散戶(排1張以下)持股%
    shareholders    INTEGER, -- 總股東人數
    PRIMARY KEY (stock_id, date)
);

-- 融資融券
CREATE TABLE IF NOT EXISTS margin (
    stock_id        TEXT NOT NULL,
    date            TEXT NOT NULL,
    margin_balance  REAL,    -- 融資餘額（張）
    short_balance   REAL,    -- 融券餘額（張）
    PRIMARY KEY (stock_id, date)
);

-- 更新日誌
CREATE TABLE IF NOT EXISTS sync_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    run_at      TEXT NOT NULL,          -- 執行時間 ISO8601
    stock_id    TEXT,                   -- NULL 表示全局操作
    table_name  TEXT NOT NULL,
    rows_upserted INTEGER DEFAULT 0,
    status      TEXT DEFAULT 'ok',
    message     TEXT
);

-- 可轉債每日市場報價（從 TaiwanStockConvertibleBondDailyOverview 的 ReferencePrice 欄位取得）
CREATE TABLE IF NOT EXISTS cb_price (
    cb_id           TEXT NOT NULL,
    stock_id        TEXT NOT NULL,
    date            TEXT NOT NULL,
    reference_price REAL,           -- CB 每日參考收盤價（市場報價，以100為面額）
    conversion_price REAL,          -- 轉換價格（元/股）
    coupon_rate     REAL DEFAULT 0, -- 票面利率（%）
    PRIMARY KEY (cb_id, date)
);

-- 索引加速回測查詢
CREATE INDEX IF NOT EXISTS idx_price_stock_date  ON stock_price   (stock_id, date);
CREATE INDEX IF NOT EXISTS idx_inst_stock_date   ON institutional  (stock_id, date);
CREATE INDEX IF NOT EXISTS idx_share_stock_date  ON shareholding   (stock_id, date);
CREATE INDEX IF NOT EXISTS idx_margin_stock_date ON margin         (stock_id, date);
CREATE INDEX IF NOT EXISTS idx_cbprice_stock_date ON cb_price      (stock_id, date);
"""


def init_db():
    """建立所有資料表（程式啟動時呼叫一次即可）"""
    with get_conn() as conn:
        conn.executescript(DDL)
    print(f"[DB] Initialized: {DB_PATH}")


# ======================================================
# 寫入函式（衝突時更新，upsert）
# ======================================================
def upsert_prices(rows: list[dict]) -> int:
    """
    rows: [{"stock_id", "date", "open", "high", "low", "close", "volume"}, ...]
    """
    if not rows:
        return 0
    sql = """
        INSERT INTO stock_price (stock_id, date, open, high, low, close, volume)
        VALUES (:stock_id, :date, :open, :high, :low, :close, :volume)
        ON CONFLICT(stock_id, date) DO UPDATE SET
            open=excluded.open, high=excluded.high, low=excluded.low,
            close=excluded.close, volume=excluded.volume
    """
    with get_conn() as conn:
        conn.executemany(sql, rows)
    return len(rows)


def upsert_institutional(rows: list[dict]) -> int:
    """
    rows: [{"stock_id", "date", "foreign_net", "trust_net", "dealer_net", "inst_total"}, ...]
    """
    if not rows:
        return 0
    sql = """
        INSERT INTO institutional (stock_id, date, foreign_net, trust_net, dealer_net, inst_total)
        VALUES (:stock_id, :date, :foreign_net, :trust_net, :dealer_net, :inst_total)
        ON CONFLICT(stock_id, date) DO UPDATE SET
            foreign_net=excluded.foreign_net, trust_net=excluded.trust_net,
            dealer_net=excluded.dealer_net, inst_total=excluded.inst_total
    """
    with get_conn() as conn:
        conn.executemany(sql, rows)
    return len(rows)


def upsert_shareholding(rows: list[dict]) -> int:
    """
    rows: [{"stock_id", "date", "big_holder_pct", "retail_pct", "shareholders"}, ...]
    """
    if not rows:
        return 0
    sql = """
        INSERT INTO shareholding (stock_id, date, big_holder_pct, retail_pct, shareholders)
        VALUES (:stock_id, :date, :big_holder_pct, :retail_pct, :shareholders)
        ON CONFLICT(stock_id, date) DO UPDATE SET
            big_holder_pct=excluded.big_holder_pct,
            retail_pct=excluded.retail_pct,
            shareholders=excluded.shareholders
    """
    with get_conn() as conn:
        conn.executemany(sql, rows)
    return len(rows)


def upsert_margin(rows: list[dict]) -> int:
    """
    rows: [{"stock_id", "date", "margin_balance", "short_balance"}, ...]
    """
    if not rows:
        return 0
    sql = """
        INSERT INTO margin (stock_id, date, margin_balance, short_balance)
        VALUES (:stock_id, :date, :margin_balance, :short_balance)
        ON CONFLICT(stock_id, date) DO UPDATE SET
            margin_balance=excluded.margin_balance,
            short_balance=excluded.short_balance
    """
    with get_conn() as conn:
        conn.executemany(sql, rows)
    return len(rows)


def upsert_cb_price(rows: list[dict]) -> int:
    """
    rows: [{"cb_id", "stock_id", "date",
             "reference_price", "conversion_price", "coupon_rate"}, ...]
    """
    if not rows:
        return 0
    sql = """
        INSERT INTO cb_price (cb_id, stock_id, date, reference_price, conversion_price, coupon_rate)
        VALUES (:cb_id, :stock_id, :date, :reference_price, :conversion_price, :coupon_rate)
        ON CONFLICT(cb_id, date) DO UPDATE SET
            reference_price=excluded.reference_price,
            conversion_price=excluded.conversion_price,
            coupon_rate=excluded.coupon_rate
    """
    with get_conn() as conn:
        conn.executemany(sql, rows)
    return len(rows)


def upsert_cb_list(rows: list[dict]) -> int:
    if not rows:
        return 0
    sql = """
        INSERT INTO cb_list (cb_id, stock_id, cb_name, reference_price,
                             conversion_price, due_date, updated_date)
        VALUES (:cb_id, :stock_id, :cb_name, :reference_price,
                :conversion_price, :due_date, :updated_date)
        ON CONFLICT(cb_id, updated_date) DO UPDATE SET
            reference_price=excluded.reference_price,
            conversion_price=excluded.conversion_price
    """
    with get_conn() as conn:
        conn.executemany(sql, rows)
    return len(rows)


def log_sync(table_name: str, rows_upserted: int, stock_id: str = None,
             status: str = "ok", message: str = None):
    from datetime import datetime
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO sync_log (run_at, stock_id, table_name, rows_upserted, status, message)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (datetime.now().isoformat(), stock_id, table_name, rows_upserted, status, message)
        )


# ======================================================
# 讀取函式（供回測引擎使用）
# ======================================================
def read_prices(stock_id: str, start_date: str, end_date: str) -> list[dict]:
    sql = """SELECT date, open, high, low, close, volume
             FROM stock_price
             WHERE stock_id=? AND date BETWEEN ? AND ?
             ORDER BY date"""
    with get_conn() as conn:
        rows = conn.execute(sql, (stock_id, start_date, end_date)).fetchall()
    return [dict(r) for r in rows]


def read_institutional(stock_id: str, start_date: str, end_date: str) -> list[dict]:
    sql = """SELECT date, foreign_net, trust_net, dealer_net, inst_total
             FROM institutional
             WHERE stock_id=? AND date BETWEEN ? AND ?
             ORDER BY date"""
    with get_conn() as conn:
        rows = conn.execute(sql, (stock_id, start_date, end_date)).fetchall()
    return [dict(r) for r in rows]


def read_shareholding(stock_id: str, start_date: str, end_date: str) -> list[dict]:
    sql = """SELECT date, big_holder_pct, retail_pct, shareholders
             FROM shareholding
             WHERE stock_id=? AND date BETWEEN ? AND ?
             ORDER BY date"""
    with get_conn() as conn:
        rows = conn.execute(sql, (stock_id, start_date, end_date)).fetchall()
    return [dict(r) for r in rows]


def read_margin(stock_id: str, start_date: str, end_date: str) -> list[dict]:
    sql = """SELECT date, margin_balance, short_balance
             FROM margin
             WHERE stock_id=? AND date BETWEEN ? AND ?
             ORDER BY date"""
    with get_conn() as conn:
        rows = conn.execute(sql, (stock_id, start_date, end_date)).fetchall()
    return [dict(r) for r in rows]


def read_cb_price(cb_id: str, start_date: str, end_date: str) -> list[dict]:
    """讀取單一 CB 的每日報價"""
    sql = """SELECT cb_id, stock_id, date, reference_price, conversion_price, coupon_rate
             FROM cb_price
             WHERE cb_id=? AND date BETWEEN ? AND ?
             ORDER BY date"""
    with get_conn() as conn:
        rows = conn.execute(sql, (cb_id, start_date, end_date)).fetchall()
    return [dict(r) for r in rows]


def read_cb_price_by_stock(stock_id: str, start_date: str, end_date: str) -> list[dict]:
    """讀取某股票旗下所有 CB 的每日報價（多個 CB 按日期排序）"""
    sql = """SELECT cb_id, stock_id, date, reference_price, conversion_price, coupon_rate
             FROM cb_price
             WHERE stock_id=? AND date BETWEEN ? AND ?
             ORDER BY date, cb_id"""
    with get_conn() as conn:
        rows = conn.execute(sql, (stock_id, start_date, end_date)).fetchall()
    return [dict(r) for r in rows]


def get_latest_date(table: str, stock_id: str) -> str | None:
    """查詢某張表某支股票最新的日期，用於增量更新"""
    with get_conn() as conn:
        row = conn.execute(
            f"SELECT MAX(date) as d FROM {table} WHERE stock_id=?", (stock_id,)
        ).fetchone()
    return row["d"] if row else None


def get_latest_cb_price_date(cb_id: str) -> str | None:
    """查詢 cb_price 表某 CB 最新日期"""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT MAX(date) as d FROM cb_price WHERE cb_id=?", (cb_id,)
        ).fetchone()
    return row["d"] if row else None


def get_all_cb_stocks() -> list[str]:
    """取得資料庫中所有 CB 對應的股票代號（去重）"""
    with get_conn() as conn:
        rows = conn.execute("SELECT DISTINCT stock_id FROM cb_list ORDER BY stock_id").fetchall()
    return [r["stock_id"] for r in rows]


def get_all_cb_ids_for_stock(stock_id: str) -> list[str]:
    """取得某股票旗下所有 CB 代號"""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT DISTINCT cb_id FROM cb_list WHERE stock_id=? ORDER BY cb_id",
            (stock_id,)
        ).fetchall()
    return [r["cb_id"] for r in rows]


def get_db_stats() -> dict:
    """回傳各表的資料筆數（用於監控）"""
    tables = ["cb_list", "cb_price", "stock_price", "institutional", "shareholding", "margin", "sync_log"]
    stats = {}
    with get_conn() as conn:
        for t in tables:
            try:
                row = conn.execute(f"SELECT COUNT(*) as cnt FROM {t}").fetchone()
                stats[t] = row["cnt"]
            except Exception:
                stats[t] = 0
    return stats
