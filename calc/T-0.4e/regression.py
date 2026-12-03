"""Compare existing G-CYCLE CLI reports with the tracked main revision."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

import yaml


ROOT = Path(__file__).resolve().parents[2]
CRITERIA = "ops/criteria/design_criteria.yaml"
GATE = "ops/gates/calc_gates.py"
CONVERGENCE_S = 0.005


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, timeout=60)


def snapshot(folder, baseline):
    qualified = []
    refs = git("grep", "-l", "-e", "^schema_version:", baseline, "--", "calc", "design",
               "ops/calibration", ":(exclude,icase,glob)**/w02*/**").decode().splitlines()
    for ref in refs:
        path = ref.split(":", 1)[1]
        if not path.endswith((".yaml", ".yml")) or path.endswith(".schema.yaml"):
            continue
        data = git("show", ref)
        if re.search(rb"^main_cylinder:", data, re.MULTILINE) and re.search(
            rb"^cycle(_model)?:", data, re.MULTILINE
        ):
            qualified.append(path)
            target = folder / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
    solver = git("ls-tree", "-r", "--name-only", baseline, "--", "ops/gates/cycle_model").decode().splitlines()
    for path in (CRITERIA, GATE, "design/params.schema.yaml", "ops/gates/gate_report.py", *solver):
        target = folder / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(git("show", f"{baseline}:{path}"))
    return sorted(qualified)


def evaluate(root, path, output):
    command = [sys.executable, "-B", GATE, "--gates", "G-CYCLE", "--params", path, "--criteria",
               CRITERIA, "--out", str(output)]
    exit_code = subprocess.run(command, cwd=root, check=False, timeout=2400).returncode
    data = output.read_bytes()
    gate, = json.loads(data)["gates"]
    details = gate["details"]
    integration = details.get("integration", {})
    return data, dict(sha256=sha256(data).hexdigest(), exit_code=exit_code, status=gate["status"],
                      cycle_s=gate["value"], rms_kW=details.get("rms_power_kW"),
                      peak_kW=details.get("peak_drive_power_kW"),
                      integration_converged=integration.get("converged"),
                      grids=[{key: row[key] for key in ("step_s", "cycle_s")} for row in integration.get("grids", [])])


def refine_legacy(root, path, steps_s, previous_cycle_s):
    # Probe the main revision directly at the specified steps. Its CLI stops
    # after the first passing pair, which may be a coarse coincidence.
    driver = """
import json
from pathlib import Path
import sys
import yaml
from ops.gates.cycle_model.inputs import configure
from ops.gates.cycle_model.hydraulics import periodic_run

params = yaml.safe_load(Path(sys.argv[1]).read_bytes())
criteria = yaml.safe_load(Path(sys.argv[2]).read_bytes())["criteria"]
model, cylinder, settings, _ = configure(params, criteria["C-HYD-01"]["max_working_bar"])
process = params["cycle_model"]["process"]
grids = []
previous_s = float(sys.argv[3])
for step_s in map(float, sys.argv[4:]):
    run = periodic_run(model, cylinder, process["bulk_density_kg_m3"], process["feed_s"], settings, step_s)
    cycle_s = run["cycle_s"] + process["handover_interlock_s"]
    grids.append(dict(step_s=step_s, cycle_s=cycle_s))
    del run
    if step_s <= 0.00001953125 and abs(cycle_s - previous_s) <= .005:
        break
    previous_s = cycle_s
print(json.dumps(grids))
"""
    return json.loads(subprocess.check_output(
        [sys.executable, "-B", "-c", driver, path, CRITERIA, str(previous_cycle_s), *map(str, steps_s)],
        cwd=root, timeout=2400))


def examine_legacy(root, path, row):
    existing = row.get("legacy_fine_grids")
    main = row["before"]
    grids = (existing or main["grids"]).copy()
    if row["after"]["cycle_s"] != main["cycle_s"]:
        if grids[-1]["step_s"] >= 0.000078125:
            grids.extend(refine_legacy(root, path, (0.0000390625, 0.00001953125), grids[-1]["cycle_s"]))
        last = grids[-1]
        separation_s = abs(last["cycle_s"] - grids[-2]["cycle_s"])
        if separation_s > CONVERGENCE_S:
            start_s = last["step_s"]
            minimum_s = min(0.0000048828125, row["after"]["grids"][-1]["step_s"])
            steps_s = []
            while start_s / 2 >= minimum_s:
                start_s /= 2
                steps_s.append(start_s)
            grids.extend(refine_legacy(root, path, steps_s, last["cycle_s"]))
    coarse_s, fine_s = (point["cycle_s"] for point in grids[-2:])
    row["legacy_fine_grids"] = grids
    row["legacy_adjacent_delta_s"] = abs(coarse_s - fine_s)
    row["legacy_richardson_s"] = 2 * fine_s - coarse_s
    row["delta_to_legacy_richardson_s"] = row["after"]["cycle_s"] - row["legacy_richardson_s"]


def pump_sets_near_reference(pump_sets):
    return sum(bool(row["after"]["integration_converged"])
               and row.get("legacy_adjacent_delta_s", float("inf")) <= CONVERGENCE_S
               and abs(row.get("delta_to_legacy_richardson_s", float("inf"))) <= CONVERGENCE_S
               for row in pump_sets)


def compare(folder, baseline, jobs):
    main_root = folder / "main"
    paths = snapshot(main_root, baseline)
    if not paths:
        raise RuntimeError("No G-CYCLE parameter files found")

    def compare_path(case):
        index, path = case
        before, main = evaluate(main_root, path, folder / f"{index}.before.json")
        after, current = evaluate(ROOT, path, folder / f"{index}.after.json")
        params = yaml.safe_load((main_root / path).read_bytes())
        drive = params.get("cycle_model", {}).get("pump", {}).get("type", "A4VSO180" if "cycle_model" in params else "legacy")
        row = dict(byte_identical=before == after, drive=drive, before=main, after=current)
        if drive == "pump_set" and main["grids"]:
            examine_legacy(main_root, path, row)
        print(f"{drive} {path}: {main['cycle_s']} -> {current['cycle_s']}", flush=True)
        return path, row

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        cases = dict(pool.map(compare_path, enumerate(paths)))
    unchanged = [row for row in cases.values() if row["drive"] != "pump_set"]
    pump_sets = [row for row in cases.values() if row["drive"] == "pump_set"]
    return dict(base_commit=baseline, case_count=len(cases),
                byte_identical_count=sum(row["byte_identical"] for row in cases.values()),
                unchanged_required_count=len(unchanged),
                unchanged_required_identical=sum(row["byte_identical"] for row in unchanged),
                pump_set_count=len(pump_sets),
                pump_set_converged_near_legacy_count=pump_sets_near_reference(pump_sets),
                cases=cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--out", type=Path, default=Path(__file__).with_name("regression.json"))
    parser.add_argument("--refine-legacy", action="store_true", help="Further refine legacy pump-set grids in an existing comparison")
    args = parser.parse_args()
    baseline = git("rev-parse", "main").decode().strip()
    with TemporaryDirectory(prefix="rev-t04e-regression-") as directory:
        folder = Path(directory)
        if args.refine_legacy:
            evidence = json.loads(args.out.read_bytes())
            if evidence["base_commit"] != baseline:
                raise RuntimeError("The recorded regression uses a different main revision")
            main_root = folder / "main"
            snapshot(main_root, baseline)
            pump_cases = [(path, row) for path, row in evidence["cases"].items()
                          if row["drive"] == "pump_set" and row["before"]["grids"]]
            with ThreadPoolExecutor(max_workers=args.jobs) as pool:
                list(pool.map(lambda item: examine_legacy(main_root, *item), pump_cases))
            evidence["pump_set_converged_near_legacy_count"] = pump_sets_near_reference(row for _, row in pump_cases)
        else:
            evidence = compare(folder, baseline, args.jobs)
    args.out.write_text(json.dumps(evidence, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(f'{evidence["byte_identical_count"]}/{evidence["case_count"]} byte-identical CLI reports')
    return int(evidence["unchanged_required_identical"] != evidence["unchanged_required_count"]
               or evidence["pump_set_converged_near_legacy_count"] != evidence["pump_set_count"])


if __name__ == "__main__":
    raise SystemExit(main())
