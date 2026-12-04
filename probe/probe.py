"""一次性探测：外部指标的数据源能否从 GitHub Actions 直接访问。"""
import datetime as dt, re, requests
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Accept": "*/*"}
today = dt.date.today()
def fridays(n=3):
    d = today
    out = []
    while len(out) < n:
        if d.weekday() == 4: out.append(d)
        d -= dt.timedelta(days=1)
    return out
URLS = {
 "AAII 情绪 xls": "https://www.aaii.com/files/surveys/sentiment.xls",
 "AAII 情绪页面": "https://www.aaii.com/sentimentsurvey/sent_results",
 "FINRA 融资余额页面": "https://www.finra.org/rules-guidance/key-topics/margin-accounts/margin-statistics",
 "Shiller 数据站": "https://shillerdata.com/",
 "Shiller 旧 xls": "http://www.econ.yale.edu/~shiller/data/ie_data.xls",
 "multpl CAPE 月表": "https://www.multpl.com/shiller-pe/table/by-month",
 "multpl 标普PE": "https://www.multpl.com/s-p-500-pe-ratio/table/by-month",
 "Nasdaq Data Link MULTPL(无key)": "https://data.nasdaq.com/api/v3/datasets/MULTPL/SHILLER_PE_RATIO_MONTH.csv?rows=3",
 "Cboe 每日期权统计页": "https://www.cboe.com/us/options/market_statistics/daily/",
 "FactSet Earnings Insight 主题页": "https://insight.factset.com/topic/earnings",
 "SSGA SPY 每日净值与份额": "https://www.ssga.com/us/en/intermediary/library-content/products/fund-data/etfs/us/navhist-us-en-spy.xlsx",
 "iShares IVV 产品页": "https://www.ishares.com/us/products/239726/ishares-core-sp-500-etf",
 "Invesco QQQ 产品页": "https://www.invesco.com/qqq-etf/en/home.html",
 "Vanguard VOO 价格接口": "https://investor.vanguard.com/investment-products/etfs/profile/api/VOO/price",
 "CFTC 持仓 (金融期货)": "https://www.cftc.gov/dea/newcot/FinFutWk.txt",
}
for d in fridays(3):
    for dd in (d, d - dt.timedelta(days=0)):
        URLS[f"FactSet PDF {dd:%m%d%y}"] = f"https://advantage.factset.com/hubfs/Website/Resources%20Section/Research%20Desk/Earnings%20Insight/EarningsInsight_{dd:%m%d%y}.pdf"
for d in [today - dt.timedelta(days=i) for i in range(1, 6)]:
    URLS[f"Cboe 期权统计 JSON {d}"] = f"https://cdn.cboe.com/data/us/options/market_statistics/daily/{d}_daily_options"
for name, url in URLS.items():
    try:
        r = requests.get(url, headers=UA, timeout=30, allow_redirects=True)
        body = r.content[:20000]
        txt = body.decode("utf-8", "ignore")
        hints = []
        if "cf-chl" in txt or "challenge-platform" in txt or "Just a moment" in txt: hints.append("Cloudflare 拦截")
        if "captcha" in txt.lower(): hints.append("验证码")
        links = re.findall(r'href="([^"]+\.(?:xlsx?|csv|pdf))"', r.text if len(r.content) < 3_000_000 else "")[:5]
        print(f"{name} | {r.status_code} | {r.headers.get('content-type','')[:40]} | {len(r.content):,}B | {' '.join(hints)} | {links} | {txt[:120]!r}")
    except Exception as e:
        print(f"{name} | ERROR | {e!r}"[:300])
