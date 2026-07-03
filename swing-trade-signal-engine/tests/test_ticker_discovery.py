import datetime
from unittest.mock import MagicMock, patch

from data.ticker_discovery import TickerDiscoveryClient


def _quote(symbol, price=20.0, volume=5_000_000):
    return {"symbol": symbol, "regularMarketPrice": price, "regularMarketVolume": volume}


def test_is_valid_symbol_accepts_plain_us_tickers():
    client = TickerDiscoveryClient()
    assert client._is_valid_symbol("AAPL")
    assert client._is_valid_symbol("F")


def test_is_valid_symbol_rejects_foreign_exchange_suffixes():
    client = TickerDiscoveryClient()
    assert not client._is_valid_symbol("000725.SZ")
    assert not client._is_valid_symbol("LTM.SN")
    assert not client._is_valid_symbol("")
    assert not client._is_valid_symbol("toolowercase")


def test_discover_from_movers_filters_by_price_and_volume_bounds():
    client = TickerDiscoveryClient(min_price=5.0, max_price=30.0, min_volume=3_000_000)

    fake_result = {
        "quotes": [
            _quote("AAL", price=18.0, volume=100_000_000),   # passes
            _quote("MU", price=1032.0, volume=10_000_000),   # too expensive
            _quote("PENNY", price=0.50, volume=10_000_000),  # too cheap
            _quote("ILLIQ", price=15.0, volume=100_000),     # too illiquid
            _quote("000725.SZ", price=9.0, volume=5_000_000),  # invalid symbol format
        ]
    }
    with patch("data.ticker_discovery.yf.screen", return_value=fake_result):
        found = client.discover_from_movers()

    # Same fake data returned for each of the 3 predefined screens checked, so AAL
    # legitimately appears once per screen here — discover_from_movers doesn't dedupe
    # across screens itself (discover() does that at the union step). What matters is
    # that every non-qualifying quote was filtered out everywhere.
    assert set(found) == {"AAL"}
    assert "MU" not in found
    assert "PENNY" not in found
    assert "ILLIQ" not in found
    assert "000725.SZ" not in found


def test_discover_from_filtered_screen_returns_only_valid_symbols():
    client = TickerDiscoveryClient()
    fake_result = {"quotes": [_quote("SOFI"), _quote("PATH"), {"symbol": "001248.SZ"}]}

    with patch("data.ticker_discovery.yf.screen", return_value=fake_result) as mock_screen:
        found = client.discover_from_filtered_screen()

    assert found == ["SOFI", "PATH"]
    mock_screen.assert_called_once()


def test_discover_from_earnings_calendar_returns_empty_without_calendar_client():
    client = TickerDiscoveryClient(calendar_client=None)
    assert client.discover_from_earnings_calendar() == []


def test_discover_from_earnings_calendar_sorts_by_date_and_dedupes():
    fake_calendar = MagicMock()
    fake_calendar.get_earnings_calendar.return_value = [
        MagicMock(ticker="ZZZ", date=datetime.date(2026, 7, 10)),
        MagicMock(ticker="AAA", date=datetime.date(2026, 7, 5)),
        MagicMock(ticker="AAA", date=datetime.date(2026, 7, 5)),  # duplicate
    ]
    client = TickerDiscoveryClient(calendar_client=fake_calendar)

    found = client.discover_from_earnings_calendar()

    assert found == ["AAA", "ZZZ"]  # earliest date first, deduped


def test_discover_unions_dedupes_excludes_and_caps_total():
    client = TickerDiscoveryClient(max_price=999.0)

    with patch.object(client, "discover_from_movers", return_value=["AAL", "SOFI", "NEW1"]), \
         patch.object(client, "discover_from_filtered_screen", return_value=["SOFI", "NEW2", "NEW3"]), \
         patch.object(client, "discover_from_earnings_calendar", return_value=["NEW4", "NEW5"]):

        result = client.discover(exclude={"AAL", "SOFI"}, max_total=3)

    # AAL/SOFI excluded (already known), duplicates collapsed, capped at 3
    assert result == ["NEW1", "NEW2", "NEW3"]
    assert len(result) == 3


def test_discover_returns_empty_when_all_sources_fail():
    client = TickerDiscoveryClient()
    with patch("data.ticker_discovery.yf.screen", side_effect=Exception("network down")):
        assert client.discover_from_movers() == []
        assert client.discover_from_filtered_screen() == []
