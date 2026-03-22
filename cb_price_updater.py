"""
cb_price_updater.py - 抓取並儲存 CB 每日市場報價

資料來源：FinMind TaiwanStockConvertibleBondDailyOverview
  - 欄位 ReferencePrice → CB 每日參考收盤價（以100為面額）
  - 欄位 ConversionPrice → 轉換價格
  - 欄位 CouponRate → 票面利率

用法：
  python cb_price_updater.py                          # 增量更新（預設3年內的 CB）
  python cb_price_updater.py --init                   # 全量初始化
  python cb_price_updater.py --stocks 2356 3702       # 只更新指定股票的 CB
  python cb_price_updater.py --init --years 5         # 初始化5年歷史

注意：
  - 每個 CB 需要獨立查詢（用 data_id=cb_id）
  - 限速：每次請求後 sleep 0.5 秒
"""

import argparse
import sys
import io
import time
import requests   # type: ignore
from datetime import datetime, timedelta

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import config
import db_manager as db


def today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def days_ago(n: int) -> str:
    return (datetime.now() - timedelta(days=n)).strftime("%Y-%m-%d")


# ─────────────────────────────────────────────────────────────
# 從 FinMind 抓取單一 CB 的歷史報價
# ─────────────────────────────────────────────────────────────
def fetch_cb_price(cb_id: str, start_date: str, end_date: str) -> list[dict]:
    """
    使用 TaiwanStockConvertibleBondDailyOverview + data_id=cb_id 取得每日報價。
    回傳格式：[{"cb_id", "stock_id", "date", "reference_price", "conversion_price", "coupon_rate"}, ...]
    """
    params = {
        "dataset":    "TaiwanStockConvertibleBondDailyOverview",
        "data_id":    cb_id,
        "start_date": start_date,
        "end_date":   end_date,
    }
    headers = {"Authorization": config.FINMIND_TOKEN}

    try:
        resp = requests.get(config.FINMIND_API, params=params, headers=headers, timeout=30)
        resp.raise_for_status()
        raw = resp.json().get("data", [])
    except Exception as e:
        print(f"    [ERROR] cb_id={cb_id}: {e}")
        return []

    if not raw:
        return []

    stock_id = cb_id[:4]
    rows = []
    for item in raw:
        ref_price = item.get("ReferencePrice") or item.get("reference_price")
        conv_price = item.get("ConversionPrice") or item.get("conversion_price")
        coupon = item.get("CouponRate") or item.get("coupon_rate") or 0.0
        date_str = item.get("date", "")
        if not date_str or ref_price is None:
            continue
        rows.append({
            "cb_id":            cb_id,
            "stock_id":         stock_id,
            "date":             date_str,
            "reference_price":  float(ref_price),
            "conversion_price": float(conv_price) if conv_price else None,
            "coupon_rate":      float(coupon),
        })

    return rows


# ─────────────────────────────────────────────────────────────
# 主流程
# ─────────────────────────────────────────────────────────────
def _get_stock_earliest_date(stock_id: str) -> str | None:
    """查詢 stock_price 中某股票最早的日期（作為 CB 報價起始點）"""
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT MIN(date) as d FROM stock_price WHERE stock_id=?", (stock_id,)
        ).fetchone()
    return row["d"] if row else None


# ─────────────────────────────────────────────────────────────
# 主流程
# ─────────────────────────────────────────────────────────────
def run_update(
    stock_ids: list[str] = None,
    init_mode: bool = False,
    init_years: int = 3,
):
    print("=" * 60)
    mode_label = "INIT MODE" if init_mode else "INCREMENTAL"
    print(f"  CB Price Updater [{mode_label}]  |  {today()}")
    print("=" * 60)

    # 建表（若不存在）
    db.init_db()

    # 全域最早日期備用（當某股沒有股價記錄時使用）
    fallback_start = days_ago(init_years * 365) if init_mode else days_ago(365)

    end = today()

    # 取 CB 清單
    if stock_ids:
        cb_ids_to_update: list[tuple[str, str]] = []
        for sid in stock_ids:
            cbs = db.get_all_cb_ids_for_stock(sid)
            if not cbs:
                print(f"  [{sid}] 無 CB 記錄（請先執行 db_updater.py --init 以更新 cb_list）")
                continue
            for cb in cbs:
                cb_ids_to_update.append((cb, sid))
    else:
        with db.get_conn() as conn:
            rows = conn.execute(
                "SELECT DISTINCT cb_id, stock_id FROM cb_list ORDER BY stock_id, cb_id"
            ).fetchall()
        cb_ids_to_update = [(r["cb_id"], r["stock_id"]) for r in rows]

    if not cb_ids_to_update:
        print("\n[WARN] 沒有找到任何 CB，請先執行：python db_updater.py --init")
        return

    print(f"\n共 {len(cb_ids_to_update)} 個 CB 需要更新...\n")

    total_new = 0
    for idx, (cb_id, stock_id) in enumerate(cb_ids_to_update, 1):
        if init_mode:
            # ★ 對齊各股股價起始日期
            stock_start = _get_stock_earliest_date(stock_id)
            start = stock_start if stock_start else fallback_start
        else:
            # 增量：從 cb_price 最新日期 +1 天開始
            latest = db.get_latest_cb_price_date(cb_id)
            if latest:
                from datetime import datetime as dt, timedelta as td
                start = (dt.strptime(latest, "%Y-%m-%d") + td(days=1)).strftime("%Y-%m-%d")
            else:
                # 首次抓取：對齊股價起始日
                stock_start = _get_stock_earliest_date(stock_id)
                start = stock_start if stock_start else fallback_start

        if start > end:
            print(f"  [{idx:3d}/{len(cb_ids_to_update)}] {cb_id} ({stock_id}): 已是最新")
            continue

        print(f"  [{idx:3d}/{len(cb_ids_to_update)}] {cb_id} ({stock_id}) {start}~{end}", end=" ")
        rows = fetch_cb_price(cb_id, start, end)

        if rows:
            n = db.upsert_cb_price(rows)
            total_new += n
            print(f"→ +{n} rows | 最新報價: {rows[-1]['reference_price']:.2f}")
        else:
            print("→ 無資料（此 CB 可能已下市或早於上市日期）")

        time.sleep(0.5)

    print(f"\n完成！共寫入 {total_new} 筆 CB 每日報價。")

    stats = db.get_db_stats()
    print("\n" + "=" * 40)
    print("  DB Stats")
    print("=" * 40)
    for table, cnt in stats.items():
        print(f"  {table:<20}: {cnt:>8,} rows")
    print("=" * 40)


# ─────────────────────────────────────────────────────────────
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="CB Price Updater")
    parser.add_argument("--init",   action="store_true", help="全量初始化模式")
    parser.add_argument("--years",  type=int, default=3, help="初始化幾年歷史（預設 3）")
    parser.add_argument("--stocks", nargs="+", default=None, help="只更新指定股票的 CB")
    args = parser.parse_args()

    run_update(
        stock_ids=args.stocks,
        init_mode=args.init,
        init_years=args.years,
    )
