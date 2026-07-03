import datetime
from unittest.mock import MagicMock, patch

from data.calendar_client import CalendarClient


def _fred_dates_response(dates):
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {"release_dates": [{"date": d} for d in dates]}
    return resp


def test_no_fred_key_returns_empty_economic_events_without_network_call():
    client = CalendarClient(fred_api_key="")
    with patch("data.calendar_client.requests.get") as mock_get:
        events = client.get_economic_events(datetime.date.today(), datetime.date.today())
    mock_get.assert_not_called()
    assert events == []


def test_non_us_country_returns_empty_without_network_call():
    client = CalendarClient(fred_api_key="fake-fred-key")
    with patch("data.calendar_client.requests.get") as mock_get:
        events = client.get_economic_events(datetime.date.today(), datetime.date.today(), country="EU")
    mock_get.assert_not_called()
    assert events == []


def test_economic_events_high_impact_filter_includes_cpi_and_nfp():
    client = CalendarClient(fred_api_key="fake-fred-key")

    def fake_get(url: str, params: dict, timeout: float) -> MagicMock:
        del url, timeout  # required to match requests.get()'s call signature, unused here
        release_id = params["release_id"]
        if release_id == 10:  # CPI — high impact
            return _fred_dates_response(["2026-07-15"])
        if release_id == 50:  # NFP — high impact
            return _fred_dates_response(["2026-07-02"])
        if release_id == 46:  # PPI — medium impact
            return _fred_dates_response(["2026-07-14"])
        return _fred_dates_response([])

    with patch("data.calendar_client.requests.get", side_effect=fake_get):
        high_impact = client.get_high_impact_events(datetime.date(2026, 7, 1), datetime.date(2026, 7, 31))

    names = {e.event for e in high_impact}
    assert "Consumer Price Index (CPI)" in names
    assert "Employment Situation (NFP)" in names
    assert all(e.impact == "high" for e in high_impact)
    # Medium-impact PPI must not show up in the high-impact filter.
    assert not any("Producer Price" in e.event for e in high_impact)


def test_economic_events_degrades_gracefully_on_http_error():
    client = CalendarClient(fred_api_key="fake-fred-key")
    fake_response = MagicMock()
    fake_response.status_code = 403
    fake_response.text = "forbidden"
    with patch("data.calendar_client.requests.get", return_value=fake_response):
        events = client.get_economic_events(datetime.date.today(), datetime.date.today())
    assert events == []


def test_economic_events_degrades_gracefully_on_network_exception():
    client = CalendarClient(fred_api_key="fake-fred-key")
    with patch("data.calendar_client.requests.get", side_effect=ConnectionError("boom")):
        events = client.get_economic_events(datetime.date.today(), datetime.date.today())
    assert events == []


def test_earnings_calendar_uses_finnhub_when_key_present():
    client = CalendarClient(finnhub_api_key="fake-key")
    fake_response = MagicMock()
    fake_response.status_code = 200
    fake_response.json.return_value = {
        "earningsCalendar": [
            {"symbol": "AAPL", "date": "2026-07-15", "hour": "amc", "epsEstimate": 1.5},
        ]
    }
    with patch("data.calendar_client.requests.get", return_value=fake_response):
        events = client.get_earnings_calendar(datetime.date(2026, 7, 1), datetime.date(2026, 7, 31), tickers=["AAPL"])

    assert len(events) == 1
    assert events[0].ticker == "AAPL"
    assert events[0].date == datetime.date(2026, 7, 15)
    assert events[0].source == "finnhub"


def test_earnings_calendar_falls_back_to_yfinance_without_key():
    client = CalendarClient(finnhub_api_key="")

    fake_dates_df = MagicMock()
    fake_dates_df.empty = False
    fake_dates_df.index = [datetime.datetime(2026, 7, 15)]

    with patch("data.calendar_client.requests.get") as mock_get, \
         patch("yfinance.Ticker") as mock_ticker_cls:
        mock_ticker_cls.return_value.get_earnings_dates.return_value = fake_dates_df
        events = client.get_earnings_calendar(datetime.date(2026, 7, 1), datetime.date(2026, 7, 31), tickers=["AAPL"])

    mock_get.assert_not_called()
    assert len(events) == 1
    assert events[0].source == "yfinance"


def test_ticker_next_earnings_date_returns_earliest():
    client = CalendarClient(finnhub_api_key="fake-key")
    fake_response = MagicMock()
    fake_response.status_code = 200
    fake_response.json.return_value = {
        "earningsCalendar": [
            {"symbol": "AAPL", "date": "2026-08-15", "hour": "amc", "epsEstimate": 1.5},
            {"symbol": "AAPL", "date": "2026-07-15", "hour": "amc", "epsEstimate": 1.4},
        ]
    }
    with patch("data.calendar_client.requests.get", return_value=fake_response):
        next_date = client.ticker_next_earnings_date("AAPL", within_days=90)

    assert next_date == datetime.date(2026, 7, 15)


def test_ticker_next_earnings_date_none_when_no_events():
    client = CalendarClient(finnhub_api_key="fake-key")
    fake_response = MagicMock()
    fake_response.status_code = 200
    fake_response.json.return_value = {"earningsCalendar": []}
    with patch("data.calendar_client.requests.get", return_value=fake_response):
        next_date = client.ticker_next_earnings_date("AAPL", within_days=90)

    assert next_date is None
