
import requests
import time

BASE_URL = "http://localhost:8000"

GET_STOCKS_API = f"{BASE_URL}/stocks"
SCRAPE_API = f"{BASE_URL}/scrape/get-financial-data"

headers = {
    "Content-Type": "application/json"
}

# Step 1: Fetch all stocks
response = requests.get(GET_STOCKS_API, headers=headers)
response.raise_for_status()

data = response.json()
stocks = data.get("stocks", [])

print(f"Total stocks found: {len(stocks)}")

# Step 2: Scrape financial data for each stock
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

    try:
        print(f"\nScraping: {ticker}")

        scrape_response = requests.post(
            SCRAPE_API,
            json=payload,
            headers=headers,
            timeout=60
        )

        scrape_response.raise_for_status()
        
        

        print(f"SUCCESS: {ticker}")
        print(scrape_response.text)

    except requests.exceptions.RequestException as e:
        print(f"FAILED: {ticker} - {e}")

    # Avoid hitting the server continuously
    time.sleep(1)

print("\nFinished scraping all stocks!")
