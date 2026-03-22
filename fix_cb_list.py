import sqlite3, pandas as pd, requests, config
from datetime import datetime, timedelta

DB_PATH = r'C:\Users\User\OneDrive\桌面\程式\back\market_data.db'
EXCEL_PATH = r'C:\Users\User\OneDrive\桌面\程式\cb篩選以及籌碼\cb名單.xlsx'

conn = sqlite3.connect(DB_PATH)
cur = conn.cursor()

# 1. 讀出現有資料（每個 cb_id 只保留最新一筆）
cur.execute('''
    SELECT cb_id, stock_id, cb_name, reference_price, conversion_price, due_date, MAX(updated_date)
    FROM cb_list
    GROUP BY cb_id
''')
rows = cur.fetchall()
print(f'去重前: {cur.execute("SELECT COUNT(*) FROM cb_list").fetchone()[0]} 筆')
print(f'去重後應有: {len(rows)} 個唯一CB')

# 2. 重建 cb_list（cb_id 為唯一主鍵）
cur.executescript('''
    DROP TABLE IF EXISTS cb_list_new;
    CREATE TABLE cb_list_new (
        cb_id         TEXT PRIMARY KEY,
        stock_id      TEXT,
        cb_name       TEXT,
        reference_price REAL,
        conversion_price REAL,
        due_date      TEXT,
        updated_date  TEXT
    );
''')
cur.executemany('''
    INSERT INTO cb_list_new VALUES (?,?,?,?,?,?,?)
''', rows)
cur.executescript('''
    DROP TABLE cb_list;
    ALTER TABLE cb_list_new RENAME TO cb_list;
''')
conn.commit()

# 3. 對照 Excel 名單
df = pd.read_excel(EXCEL_PATH)
excel_ids = set(str(x).strip() for x in df['cb_id'])
cur.execute('SELECT cb_id FROM cb_list')
db_ids = set(r[0] for r in cur.fetchall())

missing = sorted(excel_ids - db_ids)
extra   = sorted(db_ids - excel_ids)

print(f'\n修正後 DB 共有: {len(db_ids)} 個CB')
print(f'Excel 名單:     {len(excel_ids)} 個CB')
print(f'缺少(需新增):   {len(missing)} 個 → {missing}')
print(f'多餘(需刪除):   {len(extra)}  個 → {extra}')

# 4. 刪除多餘（不在 Excel 的）
if extra:
    cur.executemany('DELETE FROM cb_list WHERE cb_id=?', [(x,) for x in extra])
    conn.commit()
    print(f'已刪除 {len(extra)} 個')

# 5. 新增缺少的（從 FinMind 抓）
if missing:
    today = datetime.now().strftime('%Y-%m-%d')
    start = (datetime.now() - timedelta(days=90)).strftime('%Y-%m-%d')
    headers = {'Authorization': config.FINMIND_TOKEN}
    added, not_found = [], []
    for cb_id in missing:
        params = {
            'dataset': 'TaiwanStockConvertibleBondDailyOverview',
            'data_id': cb_id,
            'start_date': start,
            'end_date': today
        }
        r = requests.get(config.FINMIND_API, params=params, headers=headers, timeout=30)
        data = r.json().get('data', [])
        if not data:
            not_found.append(cb_id)
            continue
        item = max(data, key=lambda x: x.get('date', ''))
        cur.execute('''INSERT OR REPLACE INTO cb_list
            (cb_id, stock_id, cb_name, reference_price, conversion_price, due_date, updated_date)
            VALUES (?,?,?,?,?,?,?)''',
            (cb_id, cb_id[:4], item.get('cb_name',''), item.get('ReferencePrice'),
             item.get('ConversionPrice'), item.get('DueDateOfConversion',''), item.get('date', today)))
        added.append(cb_id)
    conn.commit()
    print(f'成功新增: {added}')
    if not_found:
        print(f'FinMind查無: {not_found}')

cur.execute('SELECT COUNT(*) FROM cb_list')
print(f'\n最終 DB CB數量: {cur.fetchone()[0]} 個（目標: {len(excel_ids)} 個）')
conn.close()
