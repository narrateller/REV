"""Compare full G-CYCLE CLI reports against the exact task base commit."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
BASE = "8992cde"
CRITERIA = "ops/criteria/design_criteria.yaml"


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, timeout=30)


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def snapshot(folder):
    candidates = git("grep", "-l", "-e", "^schema_version:", BASE, "--", "calc", "design",
                     "ops/calibration", ":(exclude,icase,glob)**/w02*/**").decode().splitlines()
    files = []
    for candidate in candidates:
        path = candidate.split(":", 1)[1]
        if not path.endswith((".yaml", ".yml")):
            continue
        data = git("show", candidate)
        if re.search(rb"^main_cylinder:", data, re.MULTILINE) and re.search(
                rb"^cycle(_model)?:", data, re.MULTILINE):
            files.append(path)
            save(folder / path, data)
    for path in [CRITERIA, "design/params.schema.yaml", "ops/gates/calc_gates.py", "ops/gates/gate_report.py",
                 *git("ls-tree", "-r", "--name-only", BASE, "--", "ops/gates/cycle_model").decode().splitlines()]:
        save(folder / path, git("show", f"{BASE}:{path}"))
    return sorted(files)


def evaluate(root, path, output):
    command = [sys.executable, "-B", "ops/gates/calc_gates.py", "--gates", "G-CYCLE", "--params", path,
               "--criteria", CRITERIA, "--out", str(output)]
    code = subprocess.run(command, cwd=root, check=False, timeout=180).returncode
    data = output.read_bytes()
    result, = json.loads(data)["gates"]
    details = result["details"]
    return data, dict(
        sha256=sha256(data).hexdigest(), exit_code=code, status=result["status"],
        cycle_s=result["value"], rms_kW=details.get("rms_power_kW"), peak_kW=details.get("peak_drive_power_kW"),
        reason=details.get("reason", details.get("error")),
    )


def compare(folder, jobs):
    baseline = folder / "base"
    files = snapshot(baseline)
    if not files:
        raise RuntimeError("baseline selection returned no params")

    def run(case):
        index, path = case
        before, base = evaluate(baseline, path, folder / f"{index}.before.json")
        after, current = evaluate(ROOT, path, folder / f"{index}.after.json")
        if before != after:
            print(f"DIFF {path}", flush=True)
        return path, dict(byte_identical=before == after, before=base, after=current)

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        rows = dict(pool.map(run, enumerate(files)))
    return dict(base_commit=git("rev-parse", BASE).decode().strip(), case_count=len(rows),
                byte_identical_count=sum(row["byte_identical"] for row in rows.values()), cases=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path(__file__).with_name("regression.json"))
    parser.add_argument("--jobs", type=int, default=3)
    options = parser.parse_args()
    with TemporaryDirectory(prefix="rev-t04d-regression-") as directory:
        evidence = compare(Path(directory), options.jobs)
    options.out.write_text(json.dumps(evidence, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(f'{evidence["byte_identical_count"]}/{evidence["case_count"]} byte-identical CLI reports')
    return int(evidence["byte_identical_count"] != evidence["case_count"])


if __name__ == "__main__":
    raise SystemExit(main())
