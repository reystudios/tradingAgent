from main import _format_regime_status


def test_filter_off_never_claims_to_block():
    assert "informational only" in _format_regime_status(False, use_regime_filter=False)
    assert "informational only" in _format_regime_status(True, use_regime_filter=False)


def test_filter_on_and_market_down_reports_blocking():
    assert "blocking new longs" in _format_regime_status(False, use_regime_filter=True)


def test_filter_on_and_market_up_does_not_claim_blocking():
    # Regression: this previously said "blocking new longs" even when SPY was
    # in an uptrend and nothing was actually being blocked (only checked
    # use_regime_filter, never market_in_uptrend itself).
    status = _format_regime_status(True, use_regime_filter=True)
    assert "blocking new longs" not in status
    assert "not blocking" in status


def test_filter_on_and_regime_unknown_does_not_claim_blocking():
    status = _format_regime_status(None, use_regime_filter=True)
    assert "blocking new longs" not in status
    assert "not blocking" in status
