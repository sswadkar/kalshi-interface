"""The activity feed shared by the trading and arbitrage pages."""
from kalshi_workstation.core.activity import ActivityLog


def texts(log):
    return [entry["text"] for entry in log.entries]


def test_newest_first_and_capped():
    log = ActivityLog(limit=3)
    for n in range(5):
        log.add("INFO", f"m{n}", n=n)
    assert texts(log) == ["m4", "m3", "m2"]
    assert log.entries[0]["details"] == {"n": 4}


def test_a_failing_loop_reports_each_error_once_then_recovery():
    log = ActivityLog()
    log.report("Polling")                                  # healthy start: nothing to say
    for _ in range(3):
        log.report("Polling", "timeout")
    log.report("Polling", "429")
    log.report("Polling")
    log.report("Polling")
    assert texts(log) == ["Polling recovered", "Polling failed: 429", "Polling failed: timeout"]


def test_notices_show_once_until_forgotten():
    log = ActivityLog()
    log.notice_once(("missing", "A"), "ERROR", "A is missing")
    log.notice_once(("missing", "A"), "ERROR", "A is missing")
    log.forget(("missing", "A"))
    log.notice_once(("missing", "A"), "ERROR", "A is missing")
    assert texts(log) == ["A is missing", "A is missing"]
