"""Cross-check the priority alternatives against the T-2.9h phase calculation."""

import sys
from cycle import ROOT, WORK, read, write_json

sys.path.insert(0, str(ROOT / "calc/T-2.9h"))
from phase_check import calculate


def run():
    output = {}
    for kind in ("", ".no_priority"):
        for suffix in ("", ".160"):
            label = f"a110{kind}{suffix}"
            data = read(WORK / "params" / f"params.{label}.yaml")
            grids = [{key: value for key, value in calculate(data, tail_step_s=step).items()
                      if key in {"cycle_s", "rms_kW", "peak_kW", "heat_kW", "tail_inlet_peak_L_min",
                                 "priority_peak_L_min"}} for step in (0.002, 0.001)]
            output[label] = {"time_grid_s": [0.002, 0.001], "values": grids,
                             "cycle_mesh_delta_s": abs(grids[1]["cycle_s"] - grids[0]["cycle_s"])}
    return output


if __name__ == "__main__":
    write_json(WORK / "independent.json", run())
