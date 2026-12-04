"""一次性探测：哪些免费来源能拿到 ETF 的每日份额（算资金流用）。结果写 data/logs/probe_etf.txt。"""
import io, json, re, sys, traceback
import requests

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
      "Accept": "*/*", "Accept-Language": "en-US,en;q=0.9"}
out = []


def P(*a):
    s = " ".join(str(x) for x in a)
    print(s)
    out.append(s)


def get(name, url, headers=None, show=None, n=220):
    try:
        r = requests.get(url, headers={**UA, **(headers or {})}, timeout=40)
        ct = r.headers.get("content-type", "")[:45]
        P(f"\n## {name} | {r.status_code} | {ct} | {len(r.content):,}B | {url[:150]}")
        if r.status_code == 200:
            txt = r.text if "text" in ct or "json" in ct or "xml" in ct or "csv" in ct else ""
            if show and txt:
                for m in list(re.finditer(show, txt, flags=re.I))[:6]:
                    P("   …" + txt[max(0, m.start() - 90): m.end() + n].replace("\n", " ⏎ ")[:n + 200])
            elif txt:
                P("   " + txt[:n].replace("\n", " ⏎ "))
        return r
    except Exception as e:
        P(f"\n## {name} | ERROR | {type(e).__name__}: {str(e)[:200]} | {url[:150]}")


# ---- SSGA：每日净值、份额、净资产（历史）
for tk in ["spy", "xlk", "jnk", "bil"]:
    r = get(f"SSGA {tk} navhist", f"https://www.ssga.com/us/en/intermediary/library-content/products/fund-data/etfs/us/navhist-us-en-{tk}.xlsx")
    if r is not None and r.status_code == 200:
        try:
            import openpyxl
            ws = openpyxl.load_workbook(io.BytesIO(r.content), read_only=True).worksheets[0]
            rows = [[c for c in row] for row in ws.iter_rows(values_only=True)]
            P("   行数", len(rows))
            for row in rows[:6]:
                P("   ", row[:6])
            P("   …")
            for row in rows[-4:]:
                P("   ", row[:6])
        except Exception as e:
            P("   解析失败", repr(e)[:200])

# ---- iShares：持仓 CSV 表头里有 Shares Outstanding；可带 asOfDate 取历史
ISH = {"IVV": "239726/ishares-core-sp-500-etf", "IWM": "239710/ishares-russell-2000-etf",
       "HYG": "239565/ishares-iboxx-high-yield-corporate-bond-etf", "TLT": "239454/ishares-20-year-treasury-bond-etf"}
for tk, path in ISH.items():
    base = f"https://www.ishares.com/us/products/{path}/1467271812596.ajax?fileType=csv&fileName={tk}_holdings&dataType=fund"
    r = get(f"iShares {tk} holdings csv", base, n=420)
    if tk == "IVV":
        get("iShares IVV holdings csv asOfDate=20261120", base + "&asOfDate=20261120", n=420)
        get("iShares IVV holdings csv asOfDate=20261002", base + "&asOfDate=20261002", n=420)
        r2 = get("iShares IVV fund xls", f"https://www.ishares.com/us/products/{path}/1521942788811.ajax?fileType=xls&fileName=iShares-Core-SP-500-ETF_fund&dataType=fund", show=r"Shares Outstanding", n=500)
        if r2 is not None and r2.status_code == 200:
            t = r2.text
            P("   worksheet 名:", re.findall(r'ss:Name="([^"]+)"', t)[:10])
            i = t.find('ss:Name="Historical"')
            if i > 0:
                cells = re.findall(r"<ss:Data[^>]*>([^<]*)</ss:Data>", t[i:i + 6000])
                P("   Historical 前 40 格:", cells[:40])
                P("   Historical 行数约:", t[i:].count("<ss:Row"))

# ---- Invesco QQQ
get("Invesco QQQ product-detail", "https://www.invesco.com/us/financial-products/etfs/product-detail?audienceType=Investor&ticker=QQQ", show=r"shares outstanding", n=260)
get("Invesco QQQ about", "https://www.invesco.com/qqq-etf/en/about.html", show=r"shares outstanding", n=260)
get("Invesco QQQ home", "https://www.invesco.com/qqq-etf/en/home.html", show=r"shares outstanding|sharesOutstanding|totalNetAssets|api", n=260)
for u in ["https://dng-api.invesco.com/cache/v1/accounts/en_US/shareclasses/46090E103/prices?idType=cusip",
          "https://dng-api.invesco.com/cache/v1/accounts/en_US/shareclasses/QQQ/prices?idType=ticker&productType=ETF",
          "https://dng-api.invesco.com/cache/v1/accounts/en_US/shareclasses/46090E103/keyfacts?idType=cusip",
          "https://dng-api.invesco.com/cache/v1/accounts/en_US/shareclasses/QQQ/keyfacts?idType=ticker&productType=ETF"]:
    get("Invesco dng-api", u, n=500)

# ---- Vanguard VOO
for u in ["https://investor.vanguard.com/investment-products/etfs/profile/api/VOO/profile",
          "https://investor.vanguard.com/investment-products/etfs/profile/api/VOO/price",
          "https://investor.vanguard.com/investment-products/etfs/profile/api/VOO/price-history",
          "https://investor.vanguard.com/investment-products/etfs/profile/api/VOO/characteristic",
          "https://investor.vanguard.com/investment-products/etfs/profile/api/VOO/portfolio-holding/stock",
          "https://investor.vanguard.com/vmf/api/VOO/price",
          "https://investor.vanguard.com/vmf/api/0968/price",
          "https://api.vanguard.com/rs/ire/01/ind/fund/0968/profile.json",
          "https://api.vanguard.com/rs/ire/01/ind/fund/0968/price.json",
          "https://advisors.vanguard.com/investments/products/voo/vanguard-sp-500-etf",
          "https://institutional.vanguard.com/investments/product-details/fund/0968"]:
    get("Vanguard", u, show=r"shares ?outstanding|totalAssets|netAssets|totalNetAssets|sharesOutstanding", n=260)

# ---- Nasdaq 行情接口
for tk in ["QQQ", "VOO"]:
    for kind in ["summary", "info"]:
        get(f"Nasdaq {tk} {kind}", f"https://api.nasdaq.com/api/quote/{tk}/{kind}?assetclass=etf",
            headers={"Accept": "application/json, text/plain, */*", "Origin": "https://www.nasdaq.com", "Referer": "https://www.nasdaq.com/"}, n=700)

# ---- StockAnalysis
for tk in ["voo", "qqq"]:
    get(f"StockAnalysis {tk}", f"https://stockanalysis.com/etf/{tk}/", show=r"Shares Out|sharesOut|Assets", n=200)

# ---- Yahoo（yfinance）
try:
    import yfinance as yf
    for tk in ["SPY", "IVV", "VOO", "QQQ"]:
        try:
            info = yf.Ticker(tk).info
            keys = ["totalAssets", "netAssets", "navPrice", "sharesOutstanding", "impliedSharesOutstanding", "floatShares",
                    "marketCap", "previousClose", "regularMarketTime", "fundInceptionDate", "yield"]
            P(f"\n## yfinance {tk} info:", {k: info.get(k) for k in keys})
            P("   含 share/asset 的键:", sorted(k for k in info if re.search("share|asset|nav", k, re.I))[:40])
        except Exception as e:
            P(f"\n## yfinance {tk} info ERROR {type(e).__name__}: {str(e)[:200]}")
        try:
            s = yf.Ticker(tk).get_shares_full(start="2026-10-01")
            P(f"   get_shares_full: {None if s is None else (len(s), s.tail(3).to_dict())}")
        except Exception as e:
            P(f"   get_shares_full ERROR {type(e).__name__}: {str(e)[:160]}")
except Exception:
    P("yfinance 整体失败", traceback.format_exc()[-400:])

open("data/logs/probe_etf.txt", "w", encoding="utf-8").write("\n".join(out) + "\n")
