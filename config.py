# ============================================================
# config.py - CBAS 回測系統設定
# ============================================================

# FinMind API 設定
FINMIND_TOKEN = "Bearer eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9.eyJkYXRlIjoiMjAyNS0wNy0xOSAxNDo0MzoxNyIsInVzZXJfaWQiOiJqYWNrOTQyMjgiLCJpcCI6IjExMS43MS4yMTIuNDAifQ.iW9uShoJmLbfwesS5pyUf3KNkTlLjatypWUaySTCNIg"
FINMIND_API = "https://api.finmindtrade.com/api/v4/data"

# ==== 回測標的設定 ====
# 初始測試：5 支有 CB 的台股
# 來源：從 TaiwanStockConvertibleBondDailyOverview 取代號前4碼
TEST_STOCKS = ["2356", "3702", "3711", "6488", "5274"]

# ==== 回測時間區間 ====
BACKTEST_START = "2022-01-01"
from datetime import datetime
BACKTEST_END   = datetime.now().strftime("%Y-%m-%d")

# 技術指標計算所需的預熱資料（比回測起始日再往前抓）
WARMUP_DAYS = 365   # 多抓1年作為指標預熱

# ==== 資金與風控設定 ====
INITIAL_CAPITAL     = 10_000_000  # 初始資金（元）
POSITION_SIZE_PCT   = 0.10        # 單筆投資比例（10%）
MAX_POSITION_AMOUNT = 1_000_000   # 單筆最高投入上限（元）
MAX_POSITIONS       = 10          # 最大同時持倉支數
TRAILING_STOP_PCT   = 0.13        # ★ 最佳：從最高點回落 13% 觸發賣出

# ==== 交易成本 ====
BUY_FEE_RATE    = 0.001425    # 買進手續費 0.1425%
SELL_FEE_RATE   = 0.001425    # 賣出手續費 0.1425%
SELL_TAX_RATE   = 0.003       # 賣出證交稅 0.3%

# ==== 籌碼信號門檻（加分項，非硬篩選）====
# 大戶連買 N 天以上，給予加分
CHIP_BIG_STREAK_MIN      = 2
# 外資+投信 5日合計買超，加分
CHIP_INST_NET_BUY_MIN    = 0

# ==== 輸出設定 ====
OUTPUT_DIR = "output"
REPORT_FILE = "backtest_report.html"
