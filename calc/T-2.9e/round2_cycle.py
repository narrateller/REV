"""Evaluate the release candidates and identify the volume and TF budgets."""

from copy import deepcopy
from math import ceil, pi
from pathlib import Path
import json
import subprocess
import sys

import yaml


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DIAG = HERE / "diagnostics"
CRITERIA_PATH = ROOT / "ops/criteria/design_criteria.yaml"
sys.path.insert(0, str(ROOT / "ops/gates"))
from calc_gates import evaluate_reference_cycle
from gate_report import load_yaml, read_criteria


def read_yaml(path):
    path = ROOT / path
    return load_yaml(path.read_bytes(), path)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, document):
    contents = json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    path.write_text(contents, encoding="utf-8", newline="\n")


def make_params(base, volume_L, decompression=None):
    params = deepcopy(base)
    model = params["cycle_model"]
    model["oil"]["cap_dead_L"] = volume_L
    if decompression is not None:
        model["decompression"] = deepcopy(decompression)
    return params


def qualification_diff(base, trial):
    expected = make_params(base, trial["cycle_model"]["oil"]["cap_dead_L"],
                           trial["cycle_model"]["decompression"])
    assert trial == expected
    cap_base, cap_trial = (params["cycle_model"]["oil"]["cap_dead_L"] for params in (base, trial))
    assert cap_trial >= cap_base
    differences = {}
    if cap_base != cap_trial:
        differences["cycle_model.oil.cap_dead_L"] = [cap_base, cap_trial]
    for key in ("reference", "path"):
        before, after = (params["cycle_model"]["decompression"][key] for params in (base, trial))
        if before != after:
            differences["cycle_model.decompression." + key] = [before, after]
    return differences


def write_params(name, params):
    path = DIAG / (name + ".yaml")
    contents = yaml.safe_dump(params, allow_unicode=True, sort_keys=False)
    path.write_text("# T-2.9e round 2 | diagnostic input; no release\n" + contents,
                    encoding="utf-8", newline="\n")
    assert read_yaml(path) == params
    return path


def run_cli(path, out, *, allow_fail=False):
    command = [sys.executable, "-B", "ops/gates/calc_gates.py",
               "--params", path.relative_to(ROOT).as_posix(),
               "--criteria", CRITERIA_PATH.relative_to(ROOT).as_posix(),
               "--out", out.relative_to(ROOT).as_posix()]
    run = subprocess.run(command, cwd=ROOT, capture_output=True, encoding="utf-8")
    assert run.returncode in ((0, 1) if allow_fail else (0,)), (command, run.stderr, run.stdout, run.returncode)
    return command[2:], run.returncode


def thin_row(gate, params):
    detail = gate["details"]
    release = detail["decompression"]
    cycle_s = gate["value"]
    return {
        "cap_dead_L": params["cycle_model"]["oil"]["cap_dead_L"],
        "cycle_s": cycle_s,
        "rms_kW": detail["rms_power_kW"],
        "physical_min_unload_s": release["physical_min_unload_s"],
        "unload_s": params["cycle_model"]["process"]["unload_s"],
        "binding": release["binding"],
        "fill_routes_admissible": detail["checks"]["fill_routes_admissible"],
        "TF_min_oil_L": detail["fill"]["buffer_min_L"],
        "status": gate["status"],
        "failed_checks": [name for name, passed in detail["checks"].items() if not passed],
        "throughput_kg_h": .83 * 3600 / cycle_s,
    }


class CycleStudy:
    def __init__(self, base):
        self.base = base
        self.criteria = read_criteria(CRITERIA_PATH.read_bytes())["criteria"]
        tank = base["cycle_model"]["tank"]
        self.initial_oil_L = tank["oil_L"]
        self.gas_space_L = tank["gross_L"] - tank["oil_L"]
        cylinder = base["main_cylinder"]
        rod_mm = base["cycle_model"]["mechanics"]["main_rod_mm"]
        cap_m2 = pi / 4 * (cylinder["bore_mm"] / 1000)**2
        rod_m2 = pi / 4 * (rod_mm / 1000)**2
        self.fixed_buffer_L = (1.5 * cap_m2 + rod_m2) * cylinder["stroke_mm"]
        self.cycle_limit_s = 5.98
        self.rms_limit_kW = self.criteria["C-PWR-01"]["max_rms_kW"]
        self.cache = {}

    def evaluate(self, params):
        return evaluate_reference_cycle(params, self.criteria)

    def qualified(self, params):
        gate = self.evaluate(params)
        detail = gate["details"]
        process = params["cycle_model"]["process"]
        while not detail["feasible"] and detail.get("reason") == "unload_below_physical_minimum":
            required_s = detail["decompression"]["physical_min_unload_s"]
            process["unload_s"] = ceil(required_s * 1000) / 1000
            gate = self.evaluate(params)
            detail = gate["details"]
        assert detail["feasible"], gate
        return gate

    def case(self, model, cap_dead_L, tf_raised=False):
        key = id(model), cap_dead_L, tf_raised
        if key in self.cache:
            return self.cache[key]
        params = make_params(model, cap_dead_L)
        tank = params["cycle_model"]["tank"]
        if tf_raised:
            # Keep the inherited gas space and add only oil required by the gate.
            tank["oil_L"] = max(tank["oil_L"], self.fixed_buffer_L + 1.5 * cap_dead_L)
            tank["gross_L"] = tank["oil_L"] + self.gas_space_L
        gate = self.qualified(params)
        row = thin_row(gate, params)
        if tf_raised and not row["fill_routes_admissible"]:
            # The gate groups the volume expression differently. Compare
            # against its exact buffer value at the last representable digit.
            assert abs(row["TF_min_oil_L"] - tank["oil_L"]) < 1e-12
            tank["oil_L"] = row["TF_min_oil_L"]
            tank["gross_L"] = tank["oil_L"] + self.gas_space_L
            gate = self.qualified(params)
            row = thin_row(gate, params)
            assert row["fill_routes_admissible"], row
        self.cache[key] = (row, params)
        return row, params

    def within_budget(self, row, *, tf_raised):
        return (row["cycle_s"] <= self.cycle_limit_s and row["rms_kW"] <= self.rms_limit_kW
                and (tf_raised or row["fill_routes_admissible"]))

    def budget(self, model, volumes_L, label, *, tf_raised):
        cap_pass_L = cap_fail_L = None
        scan = [self.case(model, volume_L, tf_raised)[0] for volume_L in volumes_L]
        for row in scan:
            if self.within_budget(row, tf_raised=tf_raised):
                assert cap_fail_L is None, scan
                cap_pass_L = row["cap_dead_L"]
            elif cap_fail_L is None:
                cap_fail_L = row["cap_dead_L"]
        assert cap_pass_L is not None and cap_fail_L is not None, scan
        while cap_fail_L - cap_pass_L > .01:
            low = self.case(model, cap_pass_L, tf_raised)[0]
            high = self.case(model, cap_fail_L, tf_raised)[0]
            fractions = []
            for field, limit in (("cycle_s", self.cycle_limit_s), ("rms_kW", self.rms_limit_kW),
                                 ("TF_min_oil_L", float("inf") if tf_raised else self.initial_oil_L)):
                if low[field] <= limit < high[field]:
                    fractions.append((limit - low[field]) / (high[field] - low[field]))
            fraction = max(.15, min(.85, min(fractions, default=.5)))
            trial_L = cap_pass_L + (cap_fail_L - cap_pass_L) * fraction
            trial = self.case(model, trial_L, tf_raised)[0]
            if self.within_budget(trial, tf_raised=tf_raised):
                cap_pass_L = trial_L
            else:
                cap_fail_L = trial_L
        row, params = self.case(model, cap_pass_L, tf_raised)
        ceiling = self.case(model, cap_fail_L, tf_raised)[0]
        limiting_checks = []
        if ceiling["cycle_s"] > self.cycle_limit_s:
            limiting_checks.append("cycle")
        if ceiling["rms_kW"] > self.rms_limit_kW:
            limiting_checks.append("RMS")
        if not ceiling["fill_routes_admissible"]:
            limiting_checks.append("TF")
        path = write_params("budget_" + label, params)
        return {"cap_dead_L": cap_pass_L, "upper_failed_L": cap_fail_L,
                "binding": limiting_checks, "row": row, "upper_row": ceiling,
                "TF": {key: params["cycle_model"]["tank"][key] for key in ("oil_L", "gross_L")},
                "input": path.relative_to(ROOT).as_posix()}

    def adverse(self, params, inputs, label):
        params = deepcopy(params)
        model = params["cycle_model"]
        operating = inputs["adverse"]
        model["process"]["valve_switch_s"] = max(operating["valve_s"])
        model["process"]["unload_s"] = operating["unload_s"]
        model["pump"]["regulator_fraction"] = operating["regulator_fraction"]
        model["pump"]["motor_rpm"] = min(operating["rpm"])
        model["oil"]["temperature_C"] = inputs["oil"]["hot_C"]
        row = thin_row(self.qualified(params), params)
        path = write_params("adverse_" + label, params)
        _, row["cli_returncode"] = run_cli(path, path.with_suffix(".json"), allow_fail=True)
        return row
