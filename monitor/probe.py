"""Connectivity probe: checks which data sources are reachable from GitHub Actions."""
import io
import traceback
import requests
import pandas as pd

UA = {"User-Agent": "Mozilla/5.0 (us-market-monitor data pipeline)"}
URLS = {
    "fred_hy_oas": "https://fred.stlouisfed.org/graph/fredgraph.csv?id=BAMLH0A0HYM2",
    "fred_stlfsi4": "https://fred.stlouisfed.org/graph/fredgraph.csv?id=STLFSI4",
    "cboe_vix": "https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv",
    "cboe_vix3m": "https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX3M_History.csv",
    "cboe_vvix": "https://cdn.cboe.com/api/global/us_indices/daily_prices/VVIX_History.csv",
    "cboe_skew": "https://cdn.cboe.com/api/global/us_indices/daily_prices/SKEW_History.csv",
    "sp500_list_github": "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv",
    "sp500_list_wiki": "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies",
    "stooq_spx": "https://stooq.com/q/d/l/?s=%5Espx&i=d",
}

def main():
    for name, url in URLS.items():
        try:
            r = requests.get(url, headers=UA, timeout=30)
            body = r.text
            print(f"[{name}] HTTP {r.status_code} bytes={len(body)}")
            lines = body.strip().splitlines()
            print("   head:", lines[:2])
            print("   tail:", lines[-2:])
        except Exception as e:
            print(f"[{name}] ERROR {e!r}")
    try:
        import yfinance as yf
        df = yf.download(["^GSPC", "^NDX", "RSP", "^MOVE", "BRK-B"], period="10d",
                         auto_adjust=False, progress=False, group_by="ticker", threads=True)
        print("[yfinance] shape", df.shape)
        for t in ["^GSPC", "^NDX", "RSP", "^MOVE", "BRK-B"]:
            try:
                sub = df[t].dropna(how="all")
                print(f"   {t}: rows={len(sub)} last={sub.index[-1].date() if len(sub) else None} "
                      f"close={sub['Close'].iloc[-1] if len(sub) else None} vol={sub['Volume'].iloc[-1] if len(sub) else None}")
            except Exception as e:
                print(f"   {t}: ERROR {e!r}")
    except Exception:
        print("[yfinance] ERROR")
        traceback.print_exc()

if __name__ == "__main__":
    main()
