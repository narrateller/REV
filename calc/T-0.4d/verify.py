"""Replay the three gates twice and save their CLI reports and diagnostics."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from regression import CRITERIA, ROOT

sys.path.insert(0, str(ROOT))
from ops.gates.cycle_model import evaluate as evaluate_cycle
from ops.gates.gate_report import load_yaml

CASES = {
    "t29g_cover": "calc/T-2.9g/params/params.t29g_cover.yaml",
    "t29g_budget": "calc/T-2.9g/params/params.t29g_budget.yaml",
    "pumponly_vane": "calc/T-0.4d/params/params.pumponly_vane.yaml",
    "pumponly_axial": "calc/T-0.4d/params/params.pumponly_axial.yaml",
}
HERE = Path(__file__).resolve().parent


def replay(item, folder):
    name, path = item
    command = [sys.executable, "-B", "ops/gates/calc_gates.py", "--gates", "G-PFACE,G-DOSE,G-CYCLE",
               "--params", path, "--criteria", CRITERIA]
    target = ROOT / f"gates.t04d.{name}.json"
    out = folder / target.name
    command += ["--out", str(out)]
    passes = []
    for _ in range(2):
        exit_code = subprocess.run(command, cwd=ROOT, timeout=180, check=False).returncode
        data = out.read_bytes()
        passes.append((exit_code, data))
    target.write_bytes(passes[0][1])
    statuses = {gate["id"]: gate["status"] for gate in json.loads(passes[0][1])["gates"]}
    return name, dict(params=path, report=target.name, gate_statuses=statuses, byte_identical=passes[0] == passes[1],
                      runs=[dict(exit_code=exit_code, sha256=sha256(data).hexdigest()) for exit_code, data in passes])


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8", newline="\n")


def main():
    with TemporaryDirectory(prefix="rev-t04d-gates-") as tmp, ThreadPoolExecutor(max_workers=2) as pool:
        evidence = dict(pool.map(lambda item: replay(item, Path(tmp)), CASES.items()))
    path = ROOT / CASES["t29g_cover"]
    cover = load_yaml(path.read_bytes(), path)
    criteria_path = ROOT / CRITERIA
    criteria = load_yaml(criteria_path.read_bytes(), criteria_path)
    hydraulic_limit = criteria["criteria"]["C-HYD-01"]["max_working_bar"]
    cover_summary = evaluate_cycle(cover, hydraulic_limit, include_hydraulic_summary=True)["hydraulic_summary"]
    result = dict(gates=evidence, t29g_cover_hydraulic_summary=cover_summary)
    write_json(HERE / "gate_replay.json", result)
    print(json.dumps({tag: row["gate_statuses"] for tag, row in evidence.items()}))
    return int(any(not row["byte_identical"] or "ERROR" in row["gate_statuses"].values() for row in evidence.values()))


if __name__ == "__main__":
    raise SystemExit(main())
