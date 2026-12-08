
import csv
import io
import time
import requests

BASE_URL = "http://localhost:8000"
ADD_STOCK_API = f"{BASE_URL}/stocks/addStock"
GET_STOCKS_API = f"{BASE_URL}/stocks"

NIFTY500_CSV_URL = "https://archives.nseindia.com/content/indices/ind_nifty500list.csv"

headers = {
    "Content-Type": "application/json"
}

csv_headers = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
}


def fetch_nifty500_constituents():
    response = requests.get(NIFTY500_CSV_URL, headers=csv_headers, timeout=30)
    response.raise_for_status()

    reader = csv.DictReader(io.StringIO(response.text))
    stocks = []

    for row in reader:
        symbol = row["Symbol"].strip()
        company_name = row["Company Name"].strip().rstrip(".")

        stocks.append({
            "stock_name": company_name,
            "ticker": symbol,
            "screener_link": f"https://www.screener.in/company/{symbol}/consolidated/",
            "market_size": None,
            "last_stock_price": None
        })

    return stocks


def fetch_existing_tickers():
    tickers = set()
    offset = 0
    limit = 500

    while True:
        response = requests.get(GET_STOCKS_API, params={"limit": limit, "offset": offset}, headers=headers, timeout=30)
        response.raise_for_status()
        data = response.json()
        batch = data.get("stocks", [])

        if not batch:
            break

        tickers.update(stock["ticker"] for stock in batch)
        offset += limit

        if len(batch) < limit:
            break

    return tickers


print("Fetching NIFTY 500 constituent list from NSE...")
nifty500_stocks = fetch_nifty500_constituents()
print(f"Total NIFTY 500 constituents found: {len(nifty500_stocks)}")

print("Fetching already-added stocks from local system...")
existing_tickers = fetch_existing_tickers()
print(f"Stocks already present: {len(existing_tickers)}")

added, skipped, failed = 0, 0, 0

for stock in nifty500_stocks:
    if stock["ticker"] in existing_tickers:
        skipped += 1
        continue

    try:
        response = requests.post(ADD_STOCK_API, json=stock, headers=headers, timeout=10)

        if response.status_code == 201:
            added += 1
            print(f"{stock['ticker']} -> ADDED")
        elif response.status_code == 409:
            skipped += 1
            print(f"{stock['ticker']} -> ALREADY EXISTS")
        else:
            failed += 1
            print(f"{stock['ticker']} -> FAILED (status {response.status_code}): {response.text}")

    except requests.exceptions.RequestException as e:
        failed += 1
        print(f"{stock['ticker']} -> ERROR: {e}")

    time.sleep(0.2)

print(f"\nDone. Added: {added}, Skipped (existing): {skipped}, Failed: {failed}")
