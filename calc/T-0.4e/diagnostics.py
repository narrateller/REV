"""Reproduce A2-0 geometry and the accepted sequential shoe-lift trace."""

import argparse
import json
from math import fsum, prod
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from ops.gates.cycle_model.hydraulics import periodic_run
from ops.gates.cycle_model.inputs import configure
from ops.gates.gate_report import load_yaml, read_criteria


PARAMS = ROOT / "calc/T-1.9/params/params.a2-0.yaml"
CRITERIA = ROOT / "ops/criteria/design_criteria.yaml"
FREEBOARD_MM = 5.0  # T-1.9 report, «Цикл и допущения».


def chamber_capacity(params, criteria):
    mechanics = params["cycle_model"]["mechanics"]
    width_mm, window_z_mm = params["chamber"]["section_mm"]
    window_mm = [mechanics["feed_length_mm"], width_mm]
    if sorted(window_mm) != sorted(params["precompaction"]["section_mm"]):
        raise ValueError("A2-0 rectangular prechamber and window sections must match")
    area_mm2 = prod(window_mm)
    # T-1.9 study.py:dose_schedule: z is measured from the chamber floor;
    # the lower shoe face starts at the chamber roof and rises by shoe_travel_mm.
    park_headroom_mm = mechanics["shoe_travel_mm"]
    park_z_mm = window_z_mm + park_headroom_mm
    density_kg_m3 = min(criteria["C-RAW-01"]["bulk_density_kg_m3"])
    loose_dose_L = params["raw"]["dose_kg"] / density_kg_m3 * 1000
    loose_dose_height_mm = loose_dose_L * 1e6 / area_mm2
    required_headroom_mm = loose_dose_height_mm + FREEBOARD_MM
    usable_volume_L = (park_headroom_mm - FREEBOARD_MM) * area_mm2 / 1e6
    return dict(
        window_mm=window_mm, window_area_mm2=area_mm2, window_z_mm=window_z_mm,
        shoe_park_z_mm=park_z_mm, parked_headroom_mm=park_headroom_mm,
        loose_density_kg_m3=density_kg_m3, dose_kg=params["raw"]["dose_kg"],
        loose_dose_L=loose_dose_L, loose_dose_height_mm=loose_dose_height_mm,
        required_freeboard_mm=FREEBOARD_MM, required_headroom_mm=required_headroom_mm,
        required_shoe_z_mm=window_z_mm + required_headroom_mm,
        prechamber_capacity_L=park_headroom_mm * area_mm2 / 1e6,
        usable_prechamber_capacity_L=usable_volume_L,
        parked_capacity_with_window_clear_L=park_z_mm * area_mm2 / 1e6,
        missing_usable_volume_L=loose_dose_L - usable_volume_L,
        missing_headroom_mm=required_headroom_mm - park_headroom_mm,
        fits=usable_volume_L >= loose_dose_L,
    )


def shoe_flow(run, model):
    events = run["motion_events"]
    event = events["pre_up"]
    last_other_end_s = max(events[name]["end_s"] for name in ("eject", "return", "gate_close"))
    flows = {"sharing": [], "alone": []}
    for start_s, step_s, oil_L, *_ in run["motion_steps"]["pre_up"]:
        key = "sharing" if start_s + 1e-9 < last_other_end_s else "alone"
        flows[key].append((step_s, oil_L))
    result = {}
    for name, rows in flows.items():
        duration_s = fsum(dt_s for dt_s, _ in rows)
        oil_L = fsum(oil_L for _, oil_L in rows)
        result[name] = dict(duration_s=duration_s, oil_L=oil_L, mean_L_min=60 * oil_L / duration_s)
    duration_s = event["end_s"] - event["start_s"]
    volume_L = model.pre_cylinder.annulus_m2 * model.pre_travel_m * 1000
    return result | dict(duration_s=duration_s, oil_L=volume_L, mean_L_min=60 * volume_L / duration_s,
                         metering_m_s=model.pre_limit_m_s,
                         metering_L_min=model.pre_limit_m_s * model.pre_cylinder.annulus_m2 * 60_000,
                         peak_m_s=event["peak_speed_m_s"], cam_stroke_mm=model.cam_m * 1000)


def replay(params, criteria, step_s):
    cfg = params["cycle_model"]
    process = cfg["process"]
    model, cylinder, settings, _ = configure(params, criteria["C-HYD-01"]["max_working_bar"])
    run = periodic_run(model, cylinder, process["bulk_density_kg_m3"], process["feed_s"], settings, step_s)
    if not run["feasible"]:
        raise ValueError(run["reason"])
    return dict(step_s=step_s, cycle_s=run["cycle_s"] + process["handover_interlock_s"],
                stages_s=run["stage_events"], motion_events=run["motion_events"],
                shoe_flow=shoe_flow(run, model), blocked_s=run["guard_block_s"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gate", type=Path, default=ROOT / "gates.t04e.a2-0.json")
    parser.add_argument("--out", type=Path, default=Path(__file__).with_name("diagnostics.json"))
    args = parser.parse_args()
    criteria = read_criteria(CRITERIA.read_bytes())["criteria"]
    params = load_yaml(PARAMS.read_bytes(), PARAMS)
    gate = next(row for row in json.loads(args.gate.read_bytes())["gates"] if row["id"] == "G-CYCLE")
    step_s = max(gate["details"]["integration"]["grids"][-2:], key=lambda row: row["cycle_s"])["step_s"]
    data = dict(geometry=chamber_capacity(params, criteria), sequential_cycle=replay(params, criteria, step_s))
    args.out.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
