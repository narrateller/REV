"""Prepare A2-0 variants and replay the unchanged v6 calculator."""

import argparse
import hashlib
import json
from math import sqrt
from copy import deepcopy
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BASE = "calc/T-0.4e/params/params.a2-0_overlap_pre.yaml"
CRITERIA = "ops/criteria/design_criteria.yaml"
CASES = (
    "baseline", "ah180", "hd250", "hd250_return", "hd250_priority",
    "ah180_reference_efficiency", "ah180_eta_total", "ah180_lp",
)


def prepare():
    lp_path = ROOT / "calc/T-1.9/params/params.a2-3.yaml"
    lp = yaml.safe_load(lp_path.read_text(encoding="utf-8"))["cycle_model"]["lp"]
    original = yaml.safe_load((ROOT / BASE).read_text(encoding="utf-8"))
    for case in CASES:
        if case == "baseline":
            continue
        params = deepcopy(original)
        cfg = params["cycle_model"]
        section = cfg["pump"]["pump_set"][0]
        if case.startswith("ah180"):
            section["name"] = "AccessHydro AH-A4VSO180LR2G/30R-PPB13N00"
        if case.startswith("hd250"):
            section["name"] = "Huade HD-A4VSO250LR2G/30R-PPB13N00"
            section["displacement_cm3_rev"] = 250
        if case not in {"baseline", "ah180_reference_efficiency"}:
            for curve in section["efficiency_maps"]:
                points = []
                for pressure_bar, eta_v, eta_hm in curve["points"]:
                    if case == "ah180_eta_total":
                        eta_total = eta_v * eta_hm
                        scale = sqrt((eta_total - .03) / eta_total)
                        points.append([pressure_bar, eta_v * scale, eta_hm * scale])
                    else:
                        points.append([pressure_bar, eta_v - .03, eta_hm - .03])
                curve["points"] = points
            section["zero_stroke_loss_kW"] *= 1.30
        if case == "ah180_lp":
            cfg["lp"] = deepcopy(lp)
        if case == "hd250_return":
            # Maximum flow from the existing 1600 L/min cap-side budget.
            cylinder = params["main_cylinder"]
            pair = cfg["rapid_pair"]
            pair_to_main_area = pair["count"] * (pair["bore_mm"] ** 2 - pair["rod_mm"] ** 2) / cylinder["bore_mm"] ** 2
            cfg["valves"]["rapid_back_metering_L_min"] = 1600 * pair_to_main_area
        if case == "hd250_priority":
            cfg["sequence"]["tail_oil_priority"]["hardware"]["pressure_drop_bar"] = 4.
        path = HERE / "params" / f"params.{case}.90.yaml"
        path.write_text(yaml.safe_dump(params, allow_unicode=True, sort_keys=False),
                        encoding="utf-8")


def run(case, output=None):
    sys.path.insert(0, str(ROOT))
    from ops.gates.calc_gates import main as gates

    params = BASE if case == "baseline" else (
        f"calc/T-1.9b/params/params.{case}.90.yaml"
    )
    return gates(["--params", params, "--criteria", CRITERIA,
                  "--gates", "G-PFACE,G-DOSE,G-CYCLE",
                  "--out", str(output or filename(case))])


def filename(case):
    if case == "baseline":
        return "gates.t19b.baseline.json"
    return f"gates.t19b.{case}.90.json"


def verify(case):
    first = ROOT / filename(case)
    with TemporaryDirectory(dir=HERE) as folder:
        second = Path(folder) / first.name
        code = run(case, second)
        replay = second.read_bytes()
    deadline = time.monotonic() + 3600
    while not first.is_file():
        if time.monotonic() >= deadline:
            raise TimeoutError(first)
        time.sleep(5)
    initial = first.read_bytes()
    result = {
        "file": first.name,
        "status": [row["status"] for row in json.loads(initial)["gates"]],
        "second_exit_code": code,
        "sha256": hashlib.sha256(initial).hexdigest(),
        "second_sha256": hashlib.sha256(replay).hexdigest(),
        "identical": initial == replay,
    }
    print(json.dumps(result, ensure_ascii=False))
    return int(not result["identical"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=CASES)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if args.case is None:
        prepare()
    elif args.verify:
        sys.exit(verify(args.case))
    else:
        sys.exit(run(args.case))
