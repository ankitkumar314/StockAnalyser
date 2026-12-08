
import requests
import time

BASE_URL = "http://localhost:8000"

GET_STOCKS_API = f"{BASE_URL}/stocks"
SCRAPE_API = f"{BASE_URL}/scrape/get-financial-data"

headers = {
    "Content-Type": "application/json"
}


def fetch_all_stocks():
    stocks = []
    offset = 0
    limit = 500

    while True:
        response = requests.get(GET_STOCKS_API, params={"limit": limit, "offset": offset}, headers=headers, timeout=30)
        response.raise_for_status()
        batch = response.json().get("stocks", [])

        if not batch:
            break

        stocks.extend(batch)
        offset += limit

        if len(batch) < limit:
            break

    return stocks


stocks = fetch_all_stocks()
print(f"Total stocks found: {len(stocks)}")

succeeded, failed = [], []

for stock in stocks:

    ticker = stock.get("ticker")
    screener_link = stock.get("screener_link")

    if not ticker or not screener_link:
        print(f"Skipping invalid stock: {stock}")
        continue

    payload = {
        "ticker": ticker,
        "url": screener_link
    }

    for attempt in range(2):
        try:
            print(f"\nScraping: {ticker} (attempt {attempt + 1})")

            scrape_response = requests.post(
                SCRAPE_API,
                json=payload,
                headers=headers,
                timeout=60
            )

            scrape_response.raise_for_status()

            print(f"SUCCESS: {ticker}")
            succeeded.append(ticker)
            break

        except requests.exceptions.RequestException as e:
            print(f"FAILED: {ticker} - {e}")
            if attempt == 0:
                time.sleep(3)
            else:
                failed.append(ticker)

    # Avoid hitting the server/screener.in continuously
    time.sleep(1.5)

print("\nFinished scraping all stocks!")
print(f"Succeeded: {len(succeeded)}, Failed: {len(failed)}")
if failed:
    print(f"Failed tickers: {failed}")
