"""
check_db.py - 抽查資料庫資料並與 yfinance 比對
"""
import sqlite3
import pandas as pd
import yfinance as yf
from datetime import datetime, timedelta

DB_PATH = "C:/Users/User/OneDrive/桌面/程式/back/market_data.db"

conn = sqlite3.connect(DB_PATH)

# ── 1. 資料表概覽 ─────────────────────────────────────────
print("=" * 60)
print("[資料表概覽]")
tables = pd.read_sql("SELECT name FROM sqlite_master WHERE type='table'", conn)
for t in tables["name"]:
    cnt = pd.read_sql(f"SELECT COUNT(*) as cnt FROM {t}", conn).iloc[0, 0]
    print(f"  {t:<20} {cnt:>8,} 筆")

# ── 2. stock_price 抽查：取 5 支股票 ─────────────────────
print("\n" + "=" * 60)
print("[stock_price 抽查股票清單]")
stocks_df = pd.read_sql("""
    SELECT stock_id, MIN(date) as min_date, MAX(date) as max_date, COUNT(*) as cnt
    FROM stock_price
    GROUP BY stock_id
    ORDER BY cnt DESC
    LIMIT 5
""", conn)
print(stocks_df.to_string(index=False))

# ── 3. yfinance 比對 ──────────────────────────────────────
print("\n" + "=" * 60)
print("[yfinance 比對：最近 5 個交易日收盤價]")
print(f"{'股票':<8} {'日期':<12} {'DB收盤':>10} {'YF收盤':>10} {'差異%':>8} {'狀態'}")
print("-" * 60)

sample_stocks = stocks_df["stock_id"].tolist()

for sid in sample_stocks:
    # DB 最近5筆
    db_df = pd.read_sql(f"""
        SELECT date, close FROM stock_price
        WHERE stock_id = '{sid}'
        ORDER BY date DESC LIMIT 5
    """, conn)
    if db_df.empty:
        print(f"  {sid}: DB 無資料")
        continue

    # 根據 DB 的日期範圍決定 yfinance 查詢區間
    max_date = db_df["date"].max()
    min_date = db_df["date"].min()
    yf_start = (datetime.strptime(min_date, "%Y-%m-%d") - timedelta(days=3)).strftime("%Y-%m-%d")
    yf_end   = (datetime.strptime(max_date, "%Y-%m-%d") + timedelta(days=3)).strftime("%Y-%m-%d")

    # 嘗試上市(TW)再嘗試上櫃(TWO)
    ticker = f"{sid}.TW"
    yf_df = yf.download(ticker, start=yf_start, end=yf_end, progress=False, auto_adjust=True)
    if yf_df.empty:
        ticker = f"{sid}.TWO"
        yf_df = yf.download(ticker, start=yf_start, end=yf_end, progress=False, auto_adjust=True)

    if yf_df.empty:
        print(f"  {sid:<8} yfinance 無法取得資料")
        continue

    yf_df.index = yf_df.index.strftime("%Y-%m-%d")
    yf_close = yf_df["Close"].squeeze()

    for _, row in db_df.iterrows():
        d = row["date"]
        db_close = float(row["close"])
        if d in yf_close.index:
            yf_val = float(yf_close[d])
            diff_pct = abs(db_close - yf_val) / yf_val * 100
            status = "OK" if diff_pct < 1.0 else "WARN 差異過大"
            print(f"  {sid:<8} {d:<12} {db_close:>10.2f} {yf_val:>10.2f} {diff_pct:>7.2f}% {status}")
        else:
            print(f"  {sid:<8} {d:<12} {db_close:>10.2f} {'(YF無此日)':>10}")

# ── 4. cb_list 概覽 ────────────────────────────────────────
print("\n" + "=" * 60)
print("[cb_list 前10筆]")
cb_df = pd.read_sql("SELECT * FROM cb_list LIMIT 10", conn)
print(cb_df.to_string(index=False))

# ── 5. cb_price 概覽（若存在）─────────────────────────────
tables_list = tables["name"].tolist()
if "cb_price" in tables_list:
    print("\n" + "=" * 60)
    print("[cb_price 最新 10 筆]")
    cbp_df = pd.read_sql("""
        SELECT * FROM cb_price ORDER BY date DESC LIMIT 10
    """, conn)
    print(cbp_df.to_string(index=False))

conn.close()
print("\n" + "=" * 60)
print("抽查完成。")
