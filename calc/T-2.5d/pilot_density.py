"""Expose the per-density X150 replay hidden by the aggregate CLI report."""

import sys
from cycle import ROOT, WORK, read, write_json

sys.path.insert(0, str(ROOT.resolve()))
from ops.gates.calc_gates import evaluate_reference_cycle
from ops.gates.gate_report import read_criteria


def run():
    data = read(WORK / "params/params.a110.160.yaml")
    criteria = read_criteria((ROOT / "ops/criteria/design_criteria.yaml").read_bytes())["criteria"]
    result = evaluate_reference_cycle(data, criteria)
    details = result["details"]
    return dict(bulk_density_kg_m3=data["cycle_model"]["process"]["bulk_density_kg_m3"],
                cycle_s=result["value"], replay=details["pilot_x150_replay"],
                decompression_hp=details["decompression_hp"], decompression_lp=details["decompression_lp"])


if __name__ == "__main__":
    write_json(WORK / "pilot.160.json", run())
