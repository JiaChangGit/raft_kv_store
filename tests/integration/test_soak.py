"""S17: the short soak run (docs/LONG_RUN_CHECKS.md section 5)."""
from tools.soak import KINDS, run


def test_ninety_seconds_of_rotating_faults_stay_linearizable(tmp_path):
    report = run(tmp_path, duration=90)
    assert report["check"]["status"] == "PASS", report["check"]
    assert not report["fault_errors"], report["fault_errors"]
    assert all(report["faults"][kind] >= 1 for kind in KINDS), report["faults"]
    assert report["operation_count"] >= 1000, report["operation_count"]
    assert report["statuses"].get("TIMEOUT_UNKNOWN", 0) == 0, report["statuses"]
