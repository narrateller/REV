"""Verify two clean runs and write the task's acceptance records."""

from collections import Counter
from hashlib import sha256
from pathlib import Path
import json
import re
import subprocess
import sys

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def fingerprint(path):
    return sha256(path.read_bytes()).hexdigest()


def protected_inputs():
    sources = yaml.safe_load((HERE / "sources.yaml").read_bytes())
    paths = {ROOT / path for path in sources["inputs"].values()}
    paths.update(ROOT / record["pdf"] for record in sources["passports"].values())
    paths.update(ROOT / path for path in ("DECISIONS.md", "TASK.md", "design/params.schema.yaml"))
    paths.update((ROOT / "ops/gates").rglob("*.py"))
    return {path.relative_to(ROOT).as_posix(): fingerprint(path) for path in sorted(paths)}


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")


def main():
    before = protected_inputs()
    results_path = HERE / "results.json"
    runs = []
    for _ in range(2):
        subprocess.run([sys.executable, "-B", str(HERE / "run.py")], cwd=ROOT, check=True)
        runs.append(fingerprint(results_path))
    assert runs[0] == runs[1]
    assert before == protected_inputs()
    data = json.loads(results_path.read_bytes())
    machine = data["machine_A"]
    assert all(abs(v["error_pct"]) <= 0.002 for v in machine["variants"].values())
    assert all(node["driver"] and node["source"] for variant in machine["variants"].values()
               for node in variant["nodes"].values())
    assert data["C3"]["461"]["feed_area_pass"]
    assert not any(data["C3"][rho]["feed_area_pass"] for rho in ("600", "700"))
    assert (HERE / "params/baseline.yaml").read_bytes() == (
        ROOT / "calc/T-2.9g/params/params.t29g_cover.yaml").read_bytes()
    assert data["gates"]["rho461"]["status"] == "PASS"
    assert Counter(row["status"] for row in data["gates"].values()) == {
        "PASS": 1, "FAIL": 5, "ERROR": 3,
    }
    assert all(check["cycle_s"] > 6 and check["rms_kW"] < 30
               for check in data["gates"].values() if check["status"] == "FAIL")
    report = (ROOT / "report.md").read_bytes().decode("utf-8", errors="strict")
    assert report.startswith("## Итог\n") or report.startswith("## Итог\r\n")
    assert not any(char in report for char in "?\ufffd")
    first = re.split(r"\n## A\.", report.replace("\r\n", "\n"), maxsplit=1)[0].rstrip()
    assert len(first.splitlines()) <= 12
    matches = re.findall(r"^\| (.*?) \| (.*?) \| (.*?) \| (PASS|FAIL) \|$", first, flags=re.M)
    task = (ROOT / "TASK.md").read_text(encoding="utf-8")
    acceptance_items = yaml.safe_load(task.split("~~~yaml\n", 1)[1].split("\n~~~", 1)[0])["acceptance"]
    acceptance = {
        item: dict(value=columns[1], limit=columns[2], **{"pass": columns[3] == "PASS"})
        for item, columns in zip(acceptance_items, matches, strict=True)
    }
    metrics = dict(
        task="T-1.8", status="STOP", acceptance=acceptance,
        machine_A_kg_range=machine["mass_range_kg"], station_A_kg=machine["station_kg"],
        mass_reconciliation_max_error_pct=max(abs(v["error_pct"]) for v in machine["variants"].values()),
        d1_rounded_summary_overstatement_kg=machine["d1_summary_error_kg"],
        technological_parameter_error_confirmed=False,
        baseline_cycle_s=data["gates"]["rho461"]["cycle_s"],
        baseline_rms_kW=data["gates"]["rho461"]["rms_kW"],
        BP500_station_kg_range=data["BP500"]["bounds_kg"]["station"],
        BP500_strength_path_kg_range=data["BP500"]["strength_path_kg"],
        C1_fatigue_1pct_delta_kg=data["C1"]["options"]["0.01"]["frame_traverses_delta_kg"],
        C2_roof_optimistic_delta_kg=data["C2"]["roof_ring_optimistic_delta_kg"],
        C3_estimated_delta_kg={rho: data["C3"][rho]["combined_delta_kg"] for rho in ("600", "700")},
        C4_estimated_delta_kg=data["C4"]["delta_kg"],
        C5_historical_delta_kg=data["C5"]["delta_kg"],
        gates=data["gates"],
    )
    write_json(ROOT / "metrics.json", metrics)
    self_check = dict(
        task="T-1.8", python_version=sys.version.split()[0], gate_runs_per_replay=data["gates"],
        repetitions=2, results_json_sha256=runs, deterministic_results_json=True,
        protected_inputs_unchanged=True, protected_inputs_sha256=before,
        baseline_params_byte_copy=True, mass_reconciliation_pass=True,
        c3_feedpath_block_checked=True, gate_failures_retained=True,
        report_utf8_pass=True, report_disallowed_character_count=0,
        report_summary_lines=len(first.splitlines()), report_words=len(report.split()),
        acceptance=acceptance,
    )
    write_json(ROOT / "self_check.json", self_check)
    print(f"T-1.8 STOP, all self-check assertions passed, results.json sha256 {runs[0]}")


if __name__ == "__main__":
    main()
