"""
db_updater.py - 每日資料庫同步腳本
功能：
  1. 從 FinMind 拉取全市場 CB 清單 → 取得所有需要追蹤的股票代號
  2. 對每支股票做「增量更新」（只抓 DB 中最後日期到今天的缺失資料）
  3. 第一次執行時自動做「歷史全量下載」（可設定年數）

用法：
  python db_updater.py            # 增量更新（每日執行）
  python db_updater.py --init     # 歷史全量下載（首次初始化）
  python db_updater.py --init --years 3   # 初始化，下載近 3 年
"""

import argparse
import time
import re
from datetime import datetime, timedelta

import requests  # type: ignore

import config
import db_manager as db
import data_fetcher as fetcher


# ======================================================
# 工具
# ======================================================
def today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def days_ago(n: int) -> str:
    return (datetime.now() - timedelta(days=n)).strftime("%Y-%m-%d")


# ======================================================
# 1. 取得全市場 CB 清單
# ======================================================
def fetch_cb_list() -> list[dict]:
    """從 FinMind TaiwanStockConvertibleBondDailyOverview 拉取 CB 清單"""
    # 查最近 90 天，確保新掛牌 CB 都能被抓到
    start = days_ago(90)
    end   = today()

    params = {
        "dataset": "TaiwanStockConvertibleBondDailyOverview",
        "start_date": start,
        "end_date": end,
    }
    headers = {"Authorization": config.FINMIND_TOKEN}

    print(f"  Fetching CB list from FinMind ({start} ~ {end})...")
    try:
        resp = requests.get(config.FINMIND_API, params=params, headers=headers, timeout=60)
        resp.raise_for_status()
        raw = resp.json().get("data", [])
    except Exception as e:
        print(f"  [ERROR] CB list fetch failed: {e}")
        return []

    if not raw:
        return []

    # 去重：每個 cb_id 只保留最新一筆
    cb_map: dict = {}
    for item in raw:
        cb_id = str(item.get("cb_id", "")).strip()
        if len(cb_id) < 4:
            continue
        d = item.get("date", "")
        if cb_id not in cb_map or d > cb_map[cb_id]["date"]:
            cb_map[cb_id] = item

    result = []
    seen_stocks: set = set()

    for cb_id, item in cb_map.items():
        stock_id = cb_id[:4]   # 前 4 碼 = 股票代號

        # 寫入 cb_list 表
        result.append({
            "cb_id": cb_id,
            "stock_id": stock_id,
            "cb_name": item.get("cb_name", ""),
            "reference_price": item.get("ReferencePrice"),
            "conversion_price": item.get("ConversionPrice"),
            "due_date": item.get("DueDateOfConversion", ""),
            "updated_date": item.get("date", today()),
        })
        seen_stocks.add(stock_id)

    print(f"  Found {len(cb_map)} CBs covering {len(seen_stocks)} unique stocks.")
    return result


# ======================================================
# 2. 股價：增量更新
# ======================================================
def _parse_shareholding_from_raw(stock_id: str, raw: list) -> list[dict]:
    """
    把集保 raw 資料整理成 shareholding 表的格式。
    完整還原 n8n 的 parseBounds + 去重邏輯。
    """
    def parse_bounds(level: str):
        s = str(level).strip().lower().replace(",", "")
        nums = [int(m) for m in re.findall(r"\d+", s)]
        if re.search(r"(以上|morethan|\+$)", s):
            return (nums[0], float("inf")) if nums else (None, None)
        if re.search(r"(以下|lessthan|under)", s):
            return (0, nums[0]) if nums else (None, None)
        if re.search(r"[-~]|\bto\b", s):
            return (nums[0], nums[1]) if len(nums) >= 2 else (None, None)
        if len(nums) == 2:
            return nums[0], nums[1]
        return (None, None)

    date_data: dict = {}
    seen: dict = {}

    for rec in raw:
        date = rec.get("date", "")
        level = rec.get("HoldingSharesLevel", "")
        pct = rec.get("percent")
        people = rec.get("people", 0)

        if level == "total":
            if date not in date_data:
                date_data[date] = {"big": 0.0, "s30": 0.0, "s1": 0.0, "shareholders": 0}
            date_data[date]["shareholders"] = int(people or 0)
            continue

        if pct is None:
            continue

        low, high = parse_bounds(level)
        if low is None:
            continue

        if date not in seen:
            seen[date] = set()
        bk = f"{low}-{'inf' if high == float('inf') else high}"
        if bk in seen[date]:
            continue
        seen[date].add(bk)

        if date not in date_data:
            date_data[date] = {"big": 0.0, "s30": 0.0, "s1": 0.0, "shareholders": 0}

        pct = float(pct)
        if low >= 400001:
            date_data[date]["big"] += pct
        if high <= 30000:
            date_data[date]["s30"] += pct
        if high <= 1000:
            date_data[date]["s1"] += pct

    rows = []
    for date, vals in sorted(date_data.items()):
        retail = max(vals["s30"] - vals["s1"], 0.0)
        rows.append({
            "stock_id": stock_id,
            "date": date,
            "big_holder_pct": round(vals["big"], 4),
            "retail_pct": round(retail, 4),
            "shareholders": vals["shareholders"],
        })
    return rows


def update_stock(stock_id: str, start_date: str, end_date: str, verbose: bool = True):
    """對單支股票執行增量更新（四張表）"""

    # ---- 股價 ----
    latest_price = db.get_latest_date("stock_price", stock_id)
    price_start = (
        (datetime.strptime(latest_price, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
        if latest_price else start_date
    )
    if price_start <= end_date:
        raw = fetcher.fetch_stock_price(stock_id, price_start, end_date)
        if not raw.empty:
            rows = []
            for _, r in raw.iterrows():
                rows.append({
                    "stock_id": stock_id,
                    "date": r["date"].strftime("%Y-%m-%d"),
                    "open": r["open"], "high": r["high"],
                    "low": r["low"], "close": r["close"],
                    "volume": r["volume"],
                })
            n = db.upsert_prices(rows)
            db.log_sync("stock_price", n, stock_id)
            if verbose:
                print(f"    price:  +{n} rows ({price_start}~{end_date})")
        time.sleep(0.3)

    # ---- 法人 ----
    latest_inst = db.get_latest_date("institutional", stock_id)
    inst_start = (
        (datetime.strptime(latest_inst, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
        if latest_inst else start_date
    )
    if inst_start <= end_date:
        raw = fetcher.fetch_institutional(stock_id, inst_start, end_date)
        if not raw.empty:
            rows = []
            for _, r in raw.iterrows():
                rows.append({
                    "stock_id": stock_id,
                    "date": r["date"].strftime("%Y-%m-%d"),
                    "foreign_net": r.get("foreign", 0),
                    "trust_net": r.get("trust", 0),
                    "dealer_net": r.get("dealer", 0),
                    "inst_total": r.get("inst_total", 0),
                })
            n = db.upsert_institutional(rows)
            db.log_sync("institutional", n, stock_id)
            if verbose:
                print(f"    inst:   +{n} rows")
        time.sleep(0.3)

    # ---- 集保（週度，3個月內補齊）----
    latest_sh = db.get_latest_date("shareholding", stock_id)
    sh_start = (
        (datetime.strptime(latest_sh, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
        if latest_sh else start_date
    )
    if sh_start <= end_date:
        try:
            raw_sh = fetcher._get("TaiwanStockHoldingSharesPer", stock_id, sh_start, end_date)
        except Exception:
            raw_sh = []
        if raw_sh:
            rows = _parse_shareholding_from_raw(stock_id, raw_sh)
            n = db.upsert_shareholding(rows)
            db.log_sync("shareholding", n, stock_id)
            if verbose:
                print(f"    share:  +{n} rows")
        time.sleep(0.3)

    # ---- 融資融券 ----
    latest_mg = db.get_latest_date("margin", stock_id)
    mg_start = (
        (datetime.strptime(latest_mg, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
        if latest_mg else start_date
    )
    if mg_start <= end_date:
        raw = fetcher.fetch_margin(stock_id, mg_start, end_date)
        if not raw.empty:
            rows = []
            for _, r in raw.iterrows():
                rows.append({
                    "stock_id": stock_id,
                    "date": r["date"].strftime("%Y-%m-%d"),
                    "margin_balance": r.get("margin_balance", 0),
                    "short_balance": r.get("short_balance", 0),
                })
            n = db.upsert_margin(rows)
            db.log_sync("margin", n, stock_id)
            if verbose:
                print(f"    margin: +{n} rows")
        time.sleep(0.3)


# ======================================================
# 3. 主流程
# ======================================================
def run_update(init_mode: bool = False, init_years: int = 3):
    print("=" * 60)
    if init_mode:
        print(f"  DB INIT MODE  |  Downloading {init_years} years of history")
        hist_start = days_ago(init_years * 365)
    else:
        print(f"  DB DAILY UPDATE  |  {today()}")
        hist_start = days_ago(120)   # 增量模式：預熱期只補近 4 個月
    print("=" * 60)

    # Step 1: 初始化 DB
    db.init_db()

    # Step 2: 拉取 CB 清單
    print("\n[Step 1] Fetching CB list...")
    cb_rows = fetch_cb_list()
    if cb_rows:
        db.upsert_cb_list(cb_rows)
        db.log_sync("cb_list", len(cb_rows))
        print(f"  CB list updated: {len(cb_rows)} records")

    # Step 3: 取得所有需要更新的股票代號
    all_stocks = db.get_all_cb_stocks()
    if not all_stocks:
        # 首次執行，從剛抓到的 cb_rows 取
        seen = set()
        for r in cb_rows:
            seen.add(r["stock_id"])
        all_stocks = sorted(seen)

    print(f"\n[Step 2] Updating {len(all_stocks)} stocks...")
    end = today()

    for i, sid in enumerate(all_stocks, 1):
        print(f"  [{i:3d}/{len(all_stocks)}] {sid}", end=" ")

        # 確定此股的起始日（增量：DB 最新日期 +1；初始化：init_start）
        if init_mode:
            start = hist_start
        else:
            # 取四張表中最舊的那張作為起始點（確保資料對齊）
            dates = [
                db.get_latest_date("stock_price", sid),
                db.get_latest_date("institutional", sid),
            ]
            valid = [d for d in dates if d]
            start = (
                (datetime.strptime(min(valid), "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
                if valid else hist_start
            )

        if start > end:
            print("(already up to date)")
            continue

        print(f"({start} ~ {end})")
        try:
            update_stock(sid, start, end)
        except Exception as e:
            print(f"    [ERROR] {e}")
            db.log_sync("stock_price", 0, sid, status="error", message=str(e))

    # Step 4: 顯示統計
    stats = db.get_db_stats()
    print("\n" + "=" * 60)
    print("  DB Stats")
    print("=" * 60)
    for table, cnt in stats.items():
        print(f"  {table:<20} : {cnt:>8,} rows")
    print(f"\n  DB file: {db.DB_PATH}")
    print("=" * 60)


# ======================================================
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="CBAS DB Updater")
    parser.add_argument("--init", action="store_true", help="初始化模式：下載全量歷史資料")
    parser.add_argument("--years", type=int, default=3, help="初始化時下載幾年的歷史（預設3年）")
    args = parser.parse_args()

    run_update(init_mode=args.init, init_years=args.years)
