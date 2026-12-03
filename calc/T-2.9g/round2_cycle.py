"""Evaluate diagnostic inputs using the unchanged production gate."""

from math import ceil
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


def write_params(name, params):
    path = DIAG / (name + ".yaml")
    contents = yaml.safe_dump(params, allow_unicode=True, sort_keys=False)
    path.write_text("# T-2.9g diagnostic input | no engineering release\n" + contents,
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
    def __init__(self):
        self.criteria = read_criteria(CRITERIA_PATH.read_bytes())["criteria"]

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


