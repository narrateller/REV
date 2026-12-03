"""Run the requested G-PFACE, G-DOSE and G-CYCLE reports twice."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CRITERIA = "ops/criteria/design_criteria.yaml"
GATES = "G-PFACE,G-DOSE,G-CYCLE"
CASES = {
    "a2-0": "calc/T-1.9/params/params.a2-0.yaml",
    "a2-0_overlap": "calc/T-0.4e/params/params.a2-0_overlap.yaml",
    "a2-0_overlap_pre": "calc/T-0.4e/params/params.a2-0_overlap_pre.yaml",
    "a2-0_overlap_pre_h55": "calc/T-0.4e/params/params.a2-0_overlap_pre_h55.yaml",
    "t29g_cover": "calc/T-2.9g/params/params.t29g_cover.yaml",
    "t29g_budget": "calc/T-2.9g/params/params.t29g_budget.yaml",
}


def execute(directory, name):
    report_name = f"gates.t04e.{name}.json"
    result = []
    for turn in range(2):
        path = directory / f"{turn}.{report_name}"
        command = [sys.executable, "-B", "ops/gates/calc_gates.py",
                   "--params", CASES[name], "--criteria", CRITERIA, "--gates", GATES, "--out", str(path)]
        completed = subprocess.run(command, cwd=ROOT, check=False, timeout=2400)
        result.append((completed.returncode, path.read_bytes()))
    (ROOT / report_name).write_bytes(result[0][1])
    report = json.loads(result[0][1])
    return dict(file=report_name, params=CASES[name], exit_codes=[row[0] for row in result],
                sha256=[sha256(row[1]).hexdigest() for row in result], byte_identical=result[0] == result[1],
                status={row["id"]: row["status"] for row in report["gates"]})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--out", type=Path, default=HERE / "gate_runs.json")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="rev-t04e-gates-") as temp, ThreadPoolExecutor(max_workers=args.jobs) as pool:
        rows = dict(zip(CASES, pool.map(lambda name: execute(Path(temp), name), CASES), strict=True))
    args.out.write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    return int(any(not row["byte_identical"] or 2 in row["exit_codes"] for row in rows.values()))


if __name__ == "__main__":
    raise SystemExit(main())
