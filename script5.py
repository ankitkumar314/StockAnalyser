
import requests
import time

BASE_URL = "http://localhost:8000"
SCRAPE_API = f"{BASE_URL}/scrape/get-financial-data"

headers = {
    "Content-Type": "application/json"
}

failed_tickers = ['DUMMYHEG', 'COALINDIA', 'CLEAN', 'CLEANMAX', 'CUB', 'CIPLA', 'CHOLAFIN', 'CHOLAHLDNG', 'CHOICEIN', 'CHENNPETRO', 'CHAMBLFERT', 'CMPDI', 'CENTRALBK', 'CEMPRO', 'CEATLTD', 'CASTROLIND', 'CARTRADE', 'CARBORUNIV', 'CGCL', 'CAPLIPOINT', 'CANHLIFE', 'CANBK', 'CANFINHOME', 'CRISIL', 'CIEINDIA', 'CGPOWER', 'CESC', 'CCL', 'BIRET', 'BRIGADE', 'FIRSTCRY', 'BOSCHLTD', 'BLUESTARCO', 'BBOX', 'BSOFT', 'BIOCON', 'BHARTIHEXA', 'BHARTIARTL', 'BPCL', 'BHEL', 'BHARATFORG', 'BEL', 'BDL', 'BHARATCOAL', 'BERGEPAINT', 'BELRISE', 'BATAINDIA', 'MAHABANK', 'BANKINDIA', 'BANKBARODA', 'BANDHANBNK', 'BALRAMCHIN', 'BALKRISIND', 'BAJAJHFL', 'BAJAJHLDNG', 'BAJFINANCE', 'BAJAJ-AUTO', 'BAGMANE', 'BSE', 'BLS', 'BEML', 'AZAD', 'AXISBANK', 'DMART', 'AVANTIFEED', 'AIIL', 'AUROPHARMA', 'ATUL', 'ATHERENERG', 'ASTRAL', 'ASTERDM', 'ASIANPAINT', 'ASHOKLEY', 'ASAHIINDIA', 'APOLLOTYRE', 'APOLLOHOSP', 'APARINDS', 'ANURAS', 'ANTHEM', 'ANGELONE', 'ANANTRAJ', 'ANANDRATHI', 'AMBUJACEM', 'AMBER', 'ARE&M', 'ABDL', 'ALKEM', 'AJANTPHARM', 'AFFLE', 'AFCONS', 'AETHER', 'AEGISVOPAK', 'AEGISLOG', 'CPPLUS', 'ABSLAMC', 'ABREL', 'ABCAPITAL', 'ATGL', 'ADANIPOWER', 'ADANIPORTS', 'ADANIGREEN', 'ADANIENT', 'ADANIENSOL', 'ACUTAAS', 'ACE', 'ABBOTINDIA', 'AAVAS', 'AARTIIND', 'AADHARHFC', 'AUBANK', 'APLAPOLLO', 'AIAENG', 'ACMESOLAR', 'ACC', 'ABB', '360ONE', 'SHADOWFAX', 'LEMONTREE', 'MEDIASSIST', 'NSE', 'DOMS', 'STLTECH-BE', 'KPITTECH', 'DIXON', 'JIOFIN', 'APTUS', 'INDHOTEL', 'JMFINANCIL', 'PGEL', 'MOTILALOFS', 'CDSL', 'SGFIN', 'GROWW', 'WAAREEENER', 'SGMART', 'KALYANKJIL', 'NUVAMA', 'PREMIERENE']

print(f"Retrying {len(failed_tickers)} previously failed tickers...")

succeeded, failed = [], []

for ticker in failed_tickers:

    payload = {
        "ticker": ticker,
        "url": ""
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

    time.sleep(1.5)

print("\nFinished retrying failed stocks!")
print(f"Succeeded: {len(succeeded)}, Failed: {len(failed)}")
if failed:
    print(f"Still failed tickers: {failed}")
