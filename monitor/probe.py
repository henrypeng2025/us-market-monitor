"""Connectivity probe for FRED variants."""
import time
import requests

BROWSER_UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
              "Accept": "text/csv,text/plain,*/*"}
PLAIN_UA = {"User-Agent": "us-market-monitor/0.1"}
TESTS = [
    ("fredgraph_browserUA_cosd", "https://fred.stlouisfed.org/graph/fredgraph.csv?id=BAMLH0A0HYM2&cosd=2025-01-01", BROWSER_UA),
    ("fredgraph_plainUA", "https://fred.stlouisfed.org/graph/fredgraph.csv?id=STLFSI4", PLAIN_UA),
    ("fred_series_page", "https://fred.stlouisfed.org/series/T10Y3M", BROWSER_UA),
    ("fred_api_nokey", "https://api.stlouisfed.org/fred/series/observations?series_id=T10Y3M&file_type=json", PLAIN_UA),
    ("alfred_csv", "https://alfred.stlouisfed.org/graph/alfredgraph.csv?id=T10Y3M", BROWSER_UA),
    ("treasury_yields", "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/2026/all?type=daily_treasury_yield_curve&field_tdr_date_value=2026&page&_format=csv", BROWSER_UA),
    ("nyfed_sofr", "https://markets.newyorkfed.org/api/rates/secured/sofr/last/5.json", PLAIN_UA),
]

def main():
    for name, url, headers in TESTS:
        t0 = time.time()
        try:
            r = requests.get(url, headers=headers, timeout=90)
            lines = r.text.strip().splitlines()
            print(f"[{name}] HTTP {r.status_code} {time.time()-t0:.1f}s bytes={len(r.text)}")
            print("   head:", [l[:160] for l in lines[:2]])
            print("   tail:", [l[:160] for l in lines[-2:]])
        except Exception as e:
            print(f"[{name}] ERROR after {time.time()-t0:.1f}s {e!r}"[:300])

if __name__ == "__main__":
    main()
