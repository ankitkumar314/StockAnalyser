
import requests

API_URL = "http://localhost:8000/stocks/addStock"

stocks = [
  {
    "stock_name": "Kalyan Jewellers India Ltd",
    "ticker": "KALYANKJIL",
    "screener_link": "https://www.screener.in/company/KALYANKJIL/consolidated/",
    "market_size": None,
    "last_stock_price": None
  },
  {
    "stock_name": "Waaree Energies Ltd",
    "ticker": "WAAREEENER",
    "screener_link": "https://www.screener.in/company/WAAREEENER/consolidated/",
    "market_size": "Large Cap",
    "last_stock_price": 2546
  },
  {
    "stock_name": "Nuvama Wealth Management Ltd",
    "ticker": "NUVAMA",
    "screener_link": "https://www.screener.in/company/NUVAMA/consolidated/",
    "market_size": "Large Cap",
    "last_stock_price": 1854.20
  },
  {
    "stock_name": "SG Mart Ltd",
    "ticker": "SGMART",
    "screener_link": "https://www.screener.in/company/SGMART/consolidated/",
    "market_size": "Mid Cap",
    "last_stock_price": 992
  },
  {
    "stock_name": "Billionbrains Garage Ventures Ltd",
    "ticker": "GROWW",
    "screener_link": "https://www.screener.in/company/GROWW/consolidated/",
    "market_size": None,
    "last_stock_price": None
  },
  {
    "stock_name": "SG Finserve Ltd",
    "ticker": "SGFIN",
    "screener_link": "https://www.screener.in/company/SGFIN/consolidated/",
    "market_size": "Small Cap",
    "last_stock_price": 741
  },
  {
    "stock_name": "Central Depository Services (India) Ltd",
    "ticker": "CDSL",
    "screener_link": "https://www.screener.in/company/CDSL/consolidated/",
    "market_size": None,
    "last_stock_price": None
  },
  {
    "stock_name": "Motilal Oswal Financial Services Ltd",
    "ticker": "MOTILALOFS",
    "screener_link": "https://www.screener.in/company/MOTILALOFS/consolidated/",
    "market_size": None,
    "last_stock_price": None
  },
  {
    "stock_name": "Premier Energies Ltd",
    "ticker": "PREMIERENE",
    "screener_link": "https://www.screener.in/company/PREMIERENE/consolidated/",
    "market_size": "Large Cap",
    "last_stock_price": 823.85
  },
  {
    "stock_name": "PG Electroplast Ltd",
    "ticker": "PGEL",
    "screener_link": "https://www.screener.in/company/PGEL/consolidated/",
    "market_size": None,
    "last_stock_price": None
  },
  {
    "stock_name": "JM Financial Ltd",
    "ticker": "JMFINANCIL",
    "screener_link": "https://www.screener.in/company/JMFINANCIL/consolidated/",
    "market_size": None,
    "last_stock_price": None
  },
  {
    "stock_name": "Dr Reddys Laboratories Ltd",
    "ticker": "DRREDDY",
    "screener_link": "https://www.screener.in/company/DRREDDY/consolidated/",
    "market_size": "Large Cap",
    "last_stock_price": 1380
  },
  {
    "stock_name": "The Indian Hotels Company Ltd",
    "ticker": "INDHOTEL",
    "screener_link": "https://www.screener.in/company/INDHOTEL/consolidated/",
    "market_size": None,
    "last_stock_price": None
  },
  {
    "stock_name": "Aptus Value Housing Finance India Ltd",
    "ticker": "APTUS",
    "screener_link": "https://www.screener.in/company/APTUS/consolidated/",
    "market_size": None,
    "last_stock_price": None
  },
  {
    "stock_name": "Jio Financial Services Ltd",
    "ticker": "JIOFIN",
    "screener_link": "https://www.screener.in/company/JIOFIN/consolidated/",
    "market_size": None,
    "last_stock_price": None
  },
  {
    "stock_name": "Dixon Technologies India Ltd",
    "ticker": "DIXON",
    "screener_link": "https://www.screener.in/company/DIXON/consolidated/",
    "market_size": "Large Cap",
    "last_stock_price": 12798
  },
  {
    "stock_name": "Maruti Suzuki India Ltd",
    "ticker": "MARUTI",
    "screener_link": "https://www.screener.in/company/MARUTI/consolidated/",
    "market_size": None,
    "last_stock_price": None
  },
  {
    "stock_name": "KPIT Technologies Ltd",
    "ticker": "KPITTECH",
    "screener_link": "https://www.screener.in/company/KPITTECH/consolidated/",
    "market_size": None,
    "last_stock_price": None
  },
  {
    "stock_name": "Sterlite Technologies Ltd",
    "ticker": "STLTECH-BE",
    "screener_link": "https://www.screener.in/company/STLTECH/consolidated/",
    "market_size": None,
    "last_stock_price": None
  },
  {
    "stock_name": "DOMS Industries Ltd",
    "ticker": "DOMS",
    "screener_link": "https://www.screener.in/company/DOMS/consolidated/",
    "market_size": None,
    "last_stock_price": None
  },
  {
    "stock_name": "Bajaj Finserv Ltd",
    "ticker": "BAJAJFINSV",
    "screener_link": "https://www.screener.in/company/BAJAJFINSV/consolidated/",
    "market_size": None,
    "last_stock_price": None
  },
  {
    "stock_name": "National Stock Exchange of India Ltd",
    "ticker": "NSE",
    "screener_link": "https://www.screener.in/company/NSE/consolidated/",
    "market_size": None,
    "last_stock_price": None
  },
  {
    "stock_name": "Medi Assist Healthcare Services Ltd",
    "ticker": "MEDIASSIST",
    "screener_link": "https://www.screener.in/company/MEDIASSIST/consolidated/",
    "market_size": None,
    "last_stock_price": None
  },
  {
    "stock_name": "Reliance Industries Ltd",
    "ticker": "RELIANCE",
    "screener_link": "https://www.screener.in/company/RELIANCE/consolidated/",
    "market_size": None,
    "last_stock_price": None
  },
  {
    "stock_name": "TVS Motor Company Ltd",
    "ticker": "TVSMOTOR",
    "screener_link": "https://www.screener.in/company/TVSMOTOR/consolidated/",
    "market_size": None,
    "last_stock_price": None
  },
  {
    "stock_name": "Lupin Ltd",
    "ticker": "LUPIN",
    "screener_link": "https://www.screener.in/company/LUPIN/consolidated/",
    "market_size": "Large Cap",
    "last_stock_price": 1980.30
  },
  {
    "stock_name": "Zydus Lifesciences Ltd",
    "ticker": "ZYDUSLIFE",
    "screener_link": "https://www.screener.in/company/ZYDUSLIFE/consolidated/",
    "market_size": "Large Cap",
    "last_stock_price": 1189.90
  },
  {
    "stock_name": "Lemon Tree Hotels Ltd",
    "ticker": "LEMONTREE",
    "screener_link": "https://www.screener.in/company/LEMONTREE/consolidated/",
    "market_size": None,
    "last_stock_price": None
  },
  {
    "stock_name": "Royal Orchid Hotels Ltd",
    "ticker": "ROHLTD",
    "screener_link": "https://www.screener.in/company/ROHLTD/consolidated/",
    "market_size": None,
    "last_stock_price": None
  },
  {
    "stock_name": "Britannia Industries Ltd",
    "ticker": "BRITANNIA",
    "screener_link": "https://www.screener.in/company/BRITANNIA/consolidated/",
    "market_size": "Large Cap",
    "last_stock_price": 4750
  },
  {
    "stock_name": "JK Paper Ltd",
    "ticker": "JKPAPER",
    "screener_link": "https://www.screener.in/company/JKPAPER/consolidated/",
    "market_size": None,
    "last_stock_price": None
  },
  {
    "stock_name": "Senco Gold Ltd",
    "ticker": "SENCO",
    "screener_link": "https://www.screener.in/company/SENCO/consolidated/",
    "market_size": None,
    "last_stock_price": None
  },
  {
    "stock_name": "Tata Power Company Ltd",
    "ticker": "TATAPOWER",
    "screener_link": "https://www.screener.in/company/TATAPOWER/consolidated/",
    "market_size": None,
    "last_stock_price": None
  },
  {
    "stock_name": "HDFC Bank Ltd",
    "ticker": "HDFCBANK",
    "screener_link": "https://www.screener.in/company/HDFCBANK/consolidated/",
    "market_size": None,
    "last_stock_price": None
  },
  {
    "stock_name": "Federal Bank Ltd",
    "ticker": "FEDERALBNK",
    "screener_link": "https://www.screener.in/company/FEDERALBNK/consolidated/",
    "market_size": None,
    "last_stock_price": None
  },
  {
    "stock_name": "Shadowfax Technologies Ltd",
    "ticker": "SHADOWFAX",
    "screener_link": "https://www.screener.in/company/SHADOWFAX/consolidated/",
    "market_size": None,
    "last_stock_price": None
  },
  {
    "stock_name": "NTPC Ltd",
    "ticker": "NTPC",
    "screener_link": "https://www.screener.in/company/NTPC/consolidated/",
    "market_size": None,
    "last_stock_price": None
  },
  {
    "stock_name": "AWL Agri Business Ltd",
    "ticker": "AWL",
    "screener_link": "https://www.screener.in/company/AWL/consolidated/",
    "market_size": None,
    "last_stock_price": None
  }
]

headers = {
    "Content-Type": "application/json"
}

for stock in stocks:
    try:
        response = requests.post(
            API_URL,
            json=stock,
            headers=headers,
            timeout=10
        )

        print(
            f"{stock['ticker']} -> "
            f"Status: {response.status_code}, "
            f"Response: {response.text}"
        )

    except requests.exceptions.RequestException as e:
        print(f"Error adding {stock['ticker']}: {e}")
