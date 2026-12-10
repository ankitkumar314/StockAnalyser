import logging
import re
import requests
from bs4 import BeautifulSoup
from typing import List, Optional
from utility import calculate_growth
from app.services.concall_calls import latest_concalls

logger = logging.getLogger(__name__)

# Header cells can carry a marker after the date, e.g. "Sep 2026 (S)".
_MONTH_LABEL = re.compile(r"([A-Za-z]{3})\s*(\d{4})")

# Rows that screener leaves blank for some quarters (many banks only show NPA
# for a few). Blanks are kept as None so value i still belongs to month i.
_SPARSE_ROWS = {"Gross NPA %", "Net NPA %"}


def _clean_month_label(text: str) -> str:
    """Reduce e.g. "Sep 2026 (S)" to "Sep2026"; other text just loses its spaces."""
    match = _MONTH_LABEL.search(text)
    return "".join(match.groups()) if match else text.replace(" ", "")


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _add_rows(a: List, b: List) -> List[float]:
    """Element-wise sum, or [] when the rows don't line up as plain numbers."""
    if len(a) != len(b) or not all(map(_is_number, a + b)):
        return []
    return [x + y for x, y in zip(a, b)]


class ScraperService:

    def __init__(self, url: str):
        if not url:
            raise ValueError("URL is required")
        self.url = url

    def fetch_html(self, url: Optional[str] = None) -> str:
        response = requests.get(url or self.url)
        print(response)

        response.raise_for_status()
        return response.text

    def parse_months_index(self, soup) -> List:
       sections = soup.find_all("section", id=True)
       for section in sections:
             table = section.find("table")
             if not table:
                 continue
             
             thead = table.find("thead")
             if not thead:
                 continue
             
             months = [
                 _clean_month_label(th.get_text(strip=True))
                 for th in thead.find_all("th")
                 if th.get("data-date-key")
             ]
     
             if months:
                 return months

    def parse_all_financial_tables(self, soup) -> dict:
        output = {}

        sections = soup.find_all("section", id=True)
        
        ## get the months data as well here 
        output["months"] = self.parse_months_index(soup)

        for section in sections:
            section_id = section.get("id")
            if not section_id:
                continue

            table = section.find("table")
            if not table:
                continue

            section_data = {}

            rows = table.find_all("tr")

            for row in rows:
                label_cell = row.find("td", class_="text")
                if not label_cell:
                    continue

                key = label_cell.get_text(strip=True).replace("+", "")
                if not key or key.lower() == "raw pdf":
                    continue

                values = []

                tds = row.find_all("td")
                for td in tds:
                    if "text" in td.get("class", []):
                        continue

                    val = td.get_text(strip=True).replace(",", "")
                    if not val:
                        if key in _SPARSE_ROWS:
                            values.append(None)
                        continue

                    if val.endswith("%"):
                        values.append(val)
                    else:
                        try:
                            values.append(float(val))
                        except ValueError:
                            values.append(val)

                if any(v is not None for v in values):
                    section_data[key] = values

            if section_data:
                output[section_id] = section_data

        return output




    def calculate_financial_growth(self, financial_data: dict):
        quarters = financial_data.get("quarters", {})


        # Banks/NBFCs have no "Sales"/"Operating Profit" rows. Their equivalents
        # are Revenue and Financing Profit + Other Income. Financing Profit alone
        # is not usable: fee income sits in Other Income, so it is routinely
        # negative for healthy banks and growth on it would be meaningless.
        sales = quarters.get("Sales") or quarters.get("Revenue", [])
        op_profit = quarters.get("Operating Profit") or _add_rows(
            quarters.get("Financing Profit", []), quarters.get("Other Income", [])
        )
        net_profit = quarters.get("Net Profit", [])

        return {
            "sales": {
                "qoq": calculate_growth(sales, 1),
                "yoy": calculate_growth(sales, 4),
            },
            "operating_profit": {
                    "qoq": calculate_growth(op_profit, 1),
                    "yoy": calculate_growth(op_profit, 4),
                },
                "net_profit": {
                    "qoq": calculate_growth(net_profit, 1),
                    "yoy": calculate_growth(net_profit, 4),
                }
            }
    
    def parse_concalls(self, soup) -> dict:
        result = {}

        concall_section = soup.select_one("div.documents.concalls")
        if not concall_section:
            return result

        items = concall_section.select("ul.list-links li")

        for item in items:
            # 🗓️ Date (more precise)
            date_div = item.find("div", class_="ink-600")
            if not date_div:
                continue

            date = date_div.get_text(strip=True)

            doc_data = {}

            # 🔗 All possible elements
            elements = item.select(".button-chip")

            for el in elements:
                text = el.get_text(strip=True).lower()

                url = el.get("href") if el.name == "a" else None

                if "ppt" in text and url:
                    doc_data["ppt"] = url
                elif "transcript" in text and url:
                    doc_data["transcript"] = url
                elif "rec" in text and url:
                    doc_data["rec"] = url

            if doc_data:
                if date not in result:
                    result[date] = []

                result[date].append(doc_data)

        return result


    @staticmethod
    def _has_quarterly_data(soup) -> bool:
        section = soup.find("section", id="quarters")
        return bool(section and section.select_one("thead th[data-date-key]"))

    def _load_page(self):
        """
        Parsed company page. Companies without subsidiaries (e.g. FIVESTAR) have
        an empty consolidated page, so fall back to the standalone one.
        """
        soup = BeautifulSoup(self.fetch_html(), "html.parser")
        standalone_url = re.sub(r"/consolidated/?$", "/", self.url)
        if self._has_quarterly_data(soup) or standalone_url == self.url:
            return soup

        logger.info(f"No consolidated quarterly data at {self.url}; trying {standalone_url}")
        try:
            standalone = BeautifulSoup(self.fetch_html(standalone_url), "html.parser")
        except requests.RequestException as e:
            logger.warning(f"Standalone fallback failed for {standalone_url}: {e}")
            return soup
        return standalone if self._has_quarterly_data(standalone) else soup

    def scrape(self) -> dict:
        soup = self._load_page()
        financial_data = self.parse_all_financial_tables(soup)
        growth_data = self.calculate_financial_growth(financial_data)
        concall_data = self.parse_concalls(soup)

        return {
            "success": True,
            "data": financial_data,
            "growth": growth_data,
            "concalls": concall_data,
            "latest_concalls": [
                {"label": c["label"], "quarter_date": c["quarter_date"].isoformat(), "transcript_url": c["url"]}
                for c in latest_concalls(concall_data, n=4)
            ],
        }