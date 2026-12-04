import io, json, requests, pandas as pd
from pdfminer.high_level import extract_text
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36"}
out = []
def p(*a): out.append(" ".join(str(x) for x in a))
pd.set_option("display.width", 250); pd.set_option("display.max_columns", 40)
# AAII
b = requests.get("https://www.aaii.com/files/surveys/sentiment.xls", headers=UA, timeout=60).content
x = pd.read_excel(io.BytesIO(b), sheet_name=None, header=None)
p("AAII sheets:", list(x))
for k, df in x.items():
    p("== AAII", k, df.shape); p(df.head(8).to_string()); p(df.dropna(how="all").tail(6).to_string())
# Shiller
b = requests.get("http://www.econ.yale.edu/~shiller/data/ie_data.xls", headers=UA, timeout=60).content
x = pd.read_excel(io.BytesIO(b), sheet_name=None, header=None)
p("Shiller sheets:", list(x))
df = x.get("Data")
if df is not None:
    p(df.iloc[:10, :20].to_string()); p(df.dropna(how="all").iloc[-6:, :20].to_string())
# Cboe
j = requests.get("https://cdn.cboe.com/data/us/options/market_statistics/daily/2026-12-03_daily_options", headers=UA, timeout=30).json()
p("Cboe keys:", list(j)); p(json.dumps(j.get("ratios"), ensure_ascii=False))
# FactSet
b = requests.get("https://advantage.factset.com/hubfs/Website/Resources%20Section/Research%20Desk/Earnings%20Insight/EarningsInsight_112026.pdf", headers=UA, timeout=60).content
open("/tmp/fs.pdf", "wb").write(b)
t = extract_text("/tmp/fs.pdf", maxpages=4)
p("FactSet text chars:", len(t)); p(t[:12000])
open("probe/sample.txt", "w", encoding="utf-8").write("\n".join(out))
