"""Offline tests for bank/NBFC handling in ScraperService."""
import pytest
import requests
from bs4 import BeautifulSoup

from app.services.Scraper_service import ScraperService, _clean_month_label

URL = "https://www.screener.in/company/X/consolidated/"


def _page(months, rows):
    head = "".join(f'<th data-date-key="k">{m}</th>' for m in months)
    body = "".join(
        f'<tr><td class="text">{name}</td>' + "".join(f"<td>{v}</td>" for v in vals) + "</tr>"
        for name, vals in rows.items()
    )
    return (f'<section id="quarters"><table><thead><tr><th class="text"></th>{head}</tr></thead>'
            f"<tbody>{body}</tbody></table></section>")


def _parse(html):
    return ScraperService(URL).parse_all_financial_tables(BeautifulSoup(html, "html.parser"))


def _growth(quarters):
    return ScraperService(URL).calculate_financial_growth({"quarters": quarters})


class TestLenderGrowth:
    def test_uses_revenue_and_financing_profit_plus_other_income(self):
        g = _growth({
            "Revenue": [100.0, 110.0],
            "Financing Profit": [-20.0, -10.0],
            "Other Income": [60.0, 60.0],
            "Net Profit": [10.0, 12.0],
        })
        assert g["sales"]["qoq"] == [None, 10.0]
        assert g["operating_profit"]["qoq"] == [None, 25.0]  # 40 -> 50
        assert g["net_profit"]["qoq"] == [None, 20.0]

    def test_mismatched_rows_give_no_growth_instead_of_misaligned_growth(self):
        g = _growth({"Revenue": [1.0, 2.0], "Financing Profit": [1.0, 2.0], "Other Income": [1.0]})
        assert g["operating_profit"] == {"qoq": [], "yoy": []}

    def test_regular_company_unchanged(self):
        g = _growth({"Sales": [100.0, 120.0], "Operating Profit": [10.0, 11.0], "Other Income": [5.0, 90.0]})
        assert g["sales"]["qoq"] == [None, 20.0]
        assert g["operating_profit"]["qoq"] == [None, 10.0]


class TestParsing:
    @pytest.mark.parametrize("raw,expected", [
        ("Sep 2026", "Sep2026"), ("Sep 2026\n\n (S)", "Sep2026"), ("TTM", "TTM"),
    ])
    def test_month_label(self, raw, expected):
        assert _clean_month_label(raw) == expected

    def test_blank_npa_cells_keep_their_quarter(self):
        out = _parse(_page(["Sep 2023", "Dec 2023", "Mar 2024"], {
            "Revenue+": ["1,000", "1,100", "1,200"],
            "Gross NPA %": ["2.53%", "", "2.13%"],
            "Net NPA %": ["", "", ""],
        }))
        assert out["months"] == ["Sep2023", "Dec2023", "Mar2024"]
        assert out["quarters"]["Gross NPA %"] == ["2.53%", None, "2.13%"]
        assert "Net NPA %" not in out["quarters"]


class TestStandaloneFallback:
    EMPTY = _page([], {"Revenue": []})
    FULL = _page(["Sep 2026"], {"Revenue+": ["858"]})

    def _scrape(self, monkeypatch, pages):
        calls = []

        def fake(self, url=None):
            url = url or self.url
            calls.append(url)
            if isinstance(pages[url], Exception):
                raise pages[url]
            return pages[url]

        monkeypatch.setattr(ScraperService, "fetch_html", fake)
        return ScraperService(URL).scrape()["data"], calls

    def test_falls_back_when_consolidated_is_empty(self, monkeypatch):
        alone = "https://www.screener.in/company/X/"
        data, calls = self._scrape(monkeypatch, {URL: self.EMPTY, alone: self.FULL})
        assert data["quarters"]["Revenue"] == [858.0]
        assert calls == [URL, alone]

    def test_no_second_request_when_consolidated_has_data(self, monkeypatch):
        _, calls = self._scrape(monkeypatch, {URL: self.FULL})
        assert calls == [URL]

    def test_failed_fallback_keeps_original_page(self, monkeypatch):
        alone = "https://www.screener.in/company/X/"
        data, _ = self._scrape(monkeypatch, {URL: self.EMPTY, alone: requests.ConnectionError()})
        assert "quarters" not in data
