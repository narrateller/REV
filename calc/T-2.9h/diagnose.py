"""Isolate the reference-model discrepancy without changing gates or inputs."""

from dataclasses import replace
from math import fsum
import json
import sys

from prepare import HERE, ROOT, load

sys.path.insert(0, str(ROOT))
from ops.gates.cycle_model.inputs import configure
from ops.gates.cycle_model.hydraulics import simulate


def diagnostic():
    d = load(HERE / "params/params.a_std.125.yaml")
    model, cylinder, settings, _ = configure(d, 300)
    dt_s = .000625
    output = {"dt_s":dt_s}
    for key, scenario in (
        ("reference_trace", model),
        ("sensitivity_without_acceleration_control", replace(model, rapid_accel_m_s2=0)),
    ):
        result = simulate(scenario, cylinder=cylinder, bulk_kg_m3=90, feed_s=.64,
                          dt_s=dt_s, initial_swash=settings["pump"].initial_state, **settings)
        event = result["motion_events"]["press"]
        power = [row for row in result["power_steps"] if row[2].startswith("press")]
        output[key] = dict(cycle_s_without_handover=result["cycle_s"],
                           press_motion_s=event["end_s"]-event["start_s"],
                           press_bypass_kJ=fsum(row[1]*row[7] for row in power),
                           press_interlocked_steps=sum(row[2].endswith("/interlock") for row in power),
                           compression_entry_s=result["entry_fill"]["regen"]["time_s"])
    return output


if __name__ == "__main__":
    print(json.dumps(diagnostic(),indent=2,allow_nan=False))

