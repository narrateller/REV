"""Run the diagnostic gates twice and replay the accepted circuit regression."""

from hashlib import sha256
import json
from pathlib import Path
import os
import re
import subprocess
import sys


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
LEGACY = ROOT / "calc/T-2.9c"
DIAGNOSTICS = HERE / "diagnostics"


def reference_tests():
    from tempfile import TemporaryDirectory
    from unittest.mock import patch
    import pytest

    sys.path.insert(0, str(LEGACY))
    import test_interlocks

    def workspace_tempdir(*, prefix, dir):
        assert dir == LEGACY
        return TemporaryDirectory(prefix=prefix, dir=DIAGNOSTICS)

    with patch.object(test_interlocks, "TemporaryDirectory", workspace_tempdir):
        return pytest.main(["-q", "-p", "no:cacheprovider", str(LEGACY / "test_interlocks.py")])


def run(script, *args, capture=False):
    env = os.environ | {"PYTHONDONTWRITEBYTECODE": "1", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
    result = subprocess.run([sys.executable, "-B", str(script), *args], cwd=ROOT, env=env,
                            text=True, encoding="utf-8", capture_output=capture, check=True)
    return result.stdout


def snapshot():
    artifacts = [HERE / name for name in ("results.json", "gates.t29e.json", "gates.t29e_cover.json")]
    artifacts += sorted(DIAGNOSTICS.glob("instant_diagnostic_cap_*.json"))
    artifacts += sorted(DIAGNOSTICS.glob("T-2.9c_reference_cap_*.json"))
    return {path.relative_to(ROOT).as_posix(): sha256(path.read_bytes()).hexdigest() for path in artifacts}


def main():
    print("Diagnostic gate and ODE replay 1/2", flush=True)
    run(HERE / "study.py")
    first = snapshot()
    print("Diagnostic gate and ODE replay 2/2", flush=True)
    run(HERE / "study.py")
    assert snapshot() == first

    raw_out = DIAGNOSTICS / "reference_circuit_check.json"
    run(LEGACY / "check_circuit.py", "--out", str(raw_out))
    result = json.loads(raw_out.read_text(encoding="utf-8"))["circuit"]
    mutations = result["mutations"]
    assert result["passed"] and result["defects"] == 0 and mutations["total"] == mutations["rejected"]

    tests = run(__file__, "--reference-tests", capture=True)
    matched = re.search(r"(\d+) passed", tests)
    assert matched and int(matched.group(1)) == mutations["total"] + 2, tests
    gates = {}
    for name in ("gates.t29e.json", "gates.t29e_cover.json"):
        document = json.loads((HERE / name).read_text(encoding="utf-8"))
        gates[name] = dict(input=document["input"], overall=document["overall"],
                           results={gate["id"]: gate["status"] for gate in document["gates"]})
    doc = dict(task="T-2.9e", status="STOP", python=sys.version.split()[0],
               diagnostic_gate_runs=gates,
               reference_circuit=dict(defects=result["defects"], mutations_total=mutations["total"],
                                      mutations_rejected=mutations["rejected"], passed=True),
               reference_interlock_tests=dict(passed=int(matched.group(1)), failed=0, cli_cases=2,
                                              suite="calc/T-2.9c/test_interlocks.py"),
               release_checks=dict(check_circuit="not_run_STOP", test_interlocks="not_run_STOP",
                                   params_to_circuit_match="not_run_STOP",
                                   reason="No qualified T-2.9e variant or release circuit"),
               reproducing_command="E:/Tools/Python313/python.exe -B calc/T-2.9e/study_r1/verify.py",
               repeat=dict(passes=2, byte_identical=True, sha256=first),
               report_encoding=dict(encoding="UTF-8", question_mark_count=0, replacement_character_count=0))
    (HERE / "self_check.json").write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n",
                                          encoding="utf-8", newline="\n")
    run(HERE / "render_report.py")
    report = (HERE / "report.md").read_text(encoding="utf-8")
    assert "?" not in report and "\ufffd" not in report and "декомпресс" in report
    print("STOP report, metrics and reproducibility checks written.", flush=True)


if __name__ == "__main__":
    raise SystemExit(reference_tests() if sys.argv[1:] == ["--reference-tests"] else main())
