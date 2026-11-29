"""Run round 2 twice, verify the engineering checks and render the STOP report."""

from hashlib import sha256
import os
import re
import subprocess
import sys

from round2_cycle import DIAG, HERE, ROOT, read_json, write_json


LEGACY = ROOT / "calc/T-2.9c"


def reference_tests():
    from tempfile import TemporaryDirectory
    from unittest.mock import patch
    import pytest

    sys.path.insert(0, str(LEGACY))
    import test_interlocks

    def workspace_tempdir(*, prefix, dir):
        assert dir == LEGACY
        return TemporaryDirectory(prefix=prefix, dir=DIAG)

    with patch.object(test_interlocks, "TemporaryDirectory", workspace_tempdir):
        return pytest.main(["-q", "-p", "no:cacheprovider", str(LEGACY / "test_interlocks.py")])


def run(*args, capture=False):
    env = os.environ | {"PYTHONDONTWRITEBYTECODE": "1", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
    result = subprocess.run([sys.executable, "-B", *(str(arg) for arg in args)], cwd=ROOT, env=env,
                            text=True, encoding="utf-8", capture_output=capture, check=True)
    return result.stdout


def snapshot():
    artifacts = [HERE / "results.json", ROOT / "gates.t29e.json", ROOT / "gates.t29e_cover.json"]
    for pattern in ("t29e_candidate*.yaml", "budget_*.yaml", "adverse_*.*"):
        artifacts.extend(sorted(DIAG.glob(pattern)))
    return {p.relative_to(ROOT).as_posix(): sha256(p.read_bytes()).hexdigest() for p in artifacts}


def test_count(output):
    matched = re.search(r"(\d+) passed", output)
    assert matched, output
    return int(matched[1])


def main():
    print("Round 2 | diagnostic replay 1/2", flush=True)
    run(HERE / "study.py")
    first = snapshot()
    print("Round 2 | diagnostic replay 2/2", flush=True)
    run(HERE / "study.py")
    assert snapshot() == first

    raw_out = DIAG / "reference_circuit_r2.json"
    run(LEGACY / "check_circuit.py", "--out", raw_out)
    reference = read_json(raw_out)["circuit"]
    mutations = reference["mutations"]
    assert reference["passed"] and reference["defects"] == 0
    reference_passed = test_count(run(__file__, "--reference-tests", capture=True))
    diagnostic_passed = test_count(run("-m", "pytest", "-q", "-p", "no:cacheprovider",
                                       HERE / "test_interlocks.py", capture=True))
    assert reference_passed == mutations["total"] + 2
    assert diagnostic_passed == 5

    from check_circuit import check_diagnostic
    from render_report import render

    result = read_json(HERE / "results.json")
    circuit = check_diagnostic()
    checks = {
        "task": "T-2.9e", "round": 2, "status": result["status"],
        "python": sys.version.split()[0], "diagnostic_gate_runs": result["gate_commands"],
        "reference_circuit": {"defects": reference["defects"], "mutations_total": mutations["total"],
                              "mutations_rejected": mutations["rejected"]},
        "interlock_tests": {"reference_passed": reference_passed, "diagnostic_passed": diagnostic_passed,
                            "release": "not_applicable_STOP"},
        "check_circuit": circuit,
        "independent_integration": {"tested_diameters": list(result["diameters"]),
                                    "maximum_relative_timing_error_pct": max(
                                        row[field] for trial in result["diameters"].values()
                                        for row in trial["timing"].values()
                                        for field in ("error_entry_pct", "error_guard_pct"))},
        "repeat": {"passes": 2, "byte_identical": True, "sha256": first},
        "reproducing_command": "E:/Tools/Python313/python.exe -B calc/T-2.9e/verify.py",
    }
    render(result, checks)
    report = (ROOT / "report.md").read_text(encoding="utf-8")
    assert "?" not in report and "\ufffd" not in report and "декомпресс" in report
    checks["report_encoding"] = {"encoding": "UTF-8", "question_mark_count": 0,
                                 "replacement_character_count": 0}
    write_json(ROOT / "self_check.json", checks)
    print("Round 2 | STOP report, metrics and reproducibility checks written.", flush=True)


if __name__ == "__main__":
    raise SystemExit(reference_tests() if sys.argv[1:] == ["--reference-tests"] else main())
