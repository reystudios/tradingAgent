import csv
import tempfile

from reports.generate_discovery_report import DiscoveryEvalRow, generate_markdown, save_discovery_report


def test_output_filenames_are_distinct_from_watchlist():
    with tempfile.TemporaryDirectory() as tmpdir:
        md_path, csv_path = save_discovery_report([], output_dir=tmpdir)

        assert "discovery_eval_" in md_path
        assert "discovery_eval_" in csv_path
        assert "watchlist_" not in md_path
        assert "watchlist_" not in csv_path


def test_row_with_options_plan_round_trips_through_csv():
    row = DiscoveryEvalRow(
        ticker="XYZ", swing_bias="long", swing_score=80.0, entry=100.0, stop=95.0, target_1=110.0,
        has_options_chain=True, liquidity_pass=True, option_type="call", strike=105.0,
        expiration="2026-08-01", contracts=1, premium_estimate=120.0, delta=0.40,
        reason="Buy 1x XYZ call",
    )

    with tempfile.TemporaryDirectory() as tmpdir:
        _, csv_path = save_discovery_report([row], output_dir=tmpdir)
        with open(csv_path) as f:
            rows = list(csv.DictReader(f))

    assert len(rows) == 1
    assert rows[0]["ticker"] == "XYZ"
    assert rows[0]["swing_bias"] == "long"
    assert rows[0]["option_type"] == "call"
    assert rows[0]["contracts"] == "1"


def test_row_with_no_swing_or_options_plan_leaves_blank_fields():
    row = DiscoveryEvalRow(ticker="ABC", has_options_chain=False, liquidity_pass=False)

    with tempfile.TemporaryDirectory() as tmpdir:
        _, csv_path = save_discovery_report([row], output_dir=tmpdir)
        with open(csv_path) as f:
            rows = list(csv.DictReader(f))

    assert rows[0]["swing_bias"] == ""
    assert rows[0]["option_type"] == ""
    assert rows[0]["contracts"] == ""


def test_markdown_mentions_advisory_only():
    with tempfile.TemporaryDirectory() as tmpdir:
        md_path, _ = save_discovery_report([], output_dir=tmpdir)
        with open(md_path) as f:
            content = f.read()

    assert "Advisory only" in content


def test_zero_contracts_row_shows_hypothetical_over_budget_pick():
    # contracts=0 (distinct from contracts=None) signals "would have picked
    # this, but it's over budget" -- must not be mistaken for "no plan at all."
    row = DiscoveryEvalRow(
        ticker="XYZ", swing_bias="long", swing_score=80.0, entry=100.0, stop=95.0, target_1=110.0,
        has_options_chain=True, liquidity_pass=True, option_type="call", strike=105.0,
        expiration="2026-08-01", contracts=0, premium_estimate=5100.0, delta=0.40,
        reason="Would buy XYZ call, but over budget",
    )

    markdown = generate_markdown([row])

    assert "over budget" in markdown.lower()
    assert "$105.0" in markdown
    assert "no directional options plan" not in markdown.lower()
