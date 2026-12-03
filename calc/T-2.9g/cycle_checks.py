"""Check eject with a floating main cap and replay the added pilot demand."""

from copy import deepcopy
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ops/gates"))
from cycle_model.hydraulics import periodic_run
from cycle_model.inputs import configure
from cycle_model.pilot import shaft_balance


def pilot_power_replay(params, details, volume_cm3, extra_leak_L_min_at_100_bar):
    cfg = params["cycle_model"]
    pilot = deepcopy(cfg["pilot"])
    pilot["leak_L_min_at_100_bar"].append(["XZV", extra_leak_L_min_at_100_bar])
    for rails in pilot["rail_connections"].values():
        rails.append("XZV")
    model, cylinder, settings, _ = configure(params, 300)
    pump, process, valves = cfg["pump"], cfg["process"], cfg["valves"]
    torque_tolerance = (1 + pump["torque_tolerance"]) * pump["speed_ceiling_rpm"] / pump["rated_motor_rpm"]
    shift_L = cfg["rapid_pair"]["regen_pilot_shift_L"] + valves["mf_extra_pilot_shift_L"] + volume_cm3 / 1000
    rows = []
    for grid in details["integration"]["grids"]:
        dt_s = grid["step_s"]
        run = periodic_run(model, cylinder, process["bulk_density_kg_m3"], process["feed_s"], settings, dt_s)
        power = shaft_balance(run, pilot, settings["switch_s"], process["handover_interlock_s"],
                              pump["combined_shaft_limit_kW"], torque_tolerance, shift_L)
        rows.append({"dt_s": dt_s, **power})
    return {
        "rms_kW": max(row["rms_kW"] for row in rows),
        "min_X150_bar": min(row["minimum_pilot_bar"] for row in rows),
        "max_cycle_s": max(row["cycle_s"] for row in rows),
        "additional_shift_L": volume_cm3 / 1000, "extra_leak_L_min_at_100_bar": extra_leak_L_min_at_100_bar,
        "meshes": rows,
    }
