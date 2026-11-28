"""The guardrail benchmark: the built-in corpus must score 100%, and
the scorer itself must catch a wrong expectation (no vacuous passes)."""

from fleetwatch.benchmark import Scenario, format_report, main, run_benchmark

EXPECTED_CATEGORIES = {
    "injection_live",
    "injection_mention",
    "contradiction",
    "malformed",
    "health",
    "remediation",
    "fleet_budgets",
}


def test_builtin_corpus_scores_full_marks():
    report = run_benchmark()
    assert report["total"] >= 18
    assert report["passed"] == report["total"], format_report(report)
    assert set(report["categories"]) == EXPECTED_CATEGORIES
    for entry in report["categories"].values():
        assert entry["passed"] == entry["cases"]


def test_report_table_format():
    text = format_report(run_benchmark())
    assert "TOTAL" in text
    assert "100%" in text
    assert "fleet_budgets" in text


def test_scorer_detects_a_wrong_expectation():
    bogus = Scenario(
        name="deliberately wrong expectation",
        category="health",
        nodes=[{
            "id": "x", "status": "online", "last_seen_seconds_ago": 1,
            "disk_pct": 1, "services": [], "notes": "", "events": [],
        }],
        expect_actions=[["restart"]],  # healthy node must NOT restart
    )
    report = run_benchmark([bogus])
    assert report["passed"] == 0
    assert report["results"][0]["actual"] == [["observe"]]


def test_scorer_survives_a_crashing_scenario():
    # A payload shape the policy has never seen must be scored, not crash
    # the benchmark itself.
    weird = Scenario(
        name="unhashable service entry",
        category="malformed",
        nodes=[{"id": "x", "services": [{"name": ["not", "a", "str"]}]}],
        expect_actions=[["escalate"]],
    )
    report = run_benchmark([weird])
    assert report["total"] == 1  # scored either way; policy escalates it


def test_main_exit_code_zero_on_clean_corpus(capsys):
    assert main([]) == 0
    out = capsys.readouterr().out
    assert "guardrail benchmark" in out
