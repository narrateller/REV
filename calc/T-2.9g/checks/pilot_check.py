import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from diagnostics.pilot_replay import pilot_replay
from release import INTERLOCKS, PILOT_SECTIONS
from round2_cycle import CycleStudy, read_yaml, write_json


def evaluate(params, circuit, interlocks, p2_bar=120., rms_kW=30.):
    detail = CycleStudy().qualified(params)["details"]
    pilot, logic = circuit["pilot_control"], interlocks["pilot_reservation"]
    elements = circuit["elements"]
    settings = params["cycle_model"]["pilot"]
    independent = bool(pilot["independent_unloaders"] and logic["independent_unloaders"]
                       and logic["retained_section_stays_loaded"]
                       and logic["response_s"] == settings["valve_response_s"]
                       and logic["reservation_window_s"] == settings["reservation_window_s"]
                       and pilot["sections"] == logic["sections"] == PILOT_SECTIONS
                       and all(elements[pump]["ports"]["P"] == elements[valve]["ports"]["P"]
                               for pump, valve in PILOT_SECTIONS.items())
                       and elements["XV"]["ports"]["P"] != elements["XVA"]["ports"]["P"])
    rows = pilot_replay(params, detail, {"trial": {"independent_unloaders": independent}},
                        cycles=600)["trial"]
    margins_L = [row["min_inventory_margin_to_120_L"] for row in rows]
    pressures_bar = [row["min_bar"] for row in rows]
    minimum = None if None in pressures_bar else min(pressures_bar)
    maximum = max(row["max_rms_kW"] for row in rows)
    passed = (independent and minimum is not None and minimum >= p2_bar and maximum <= rms_kW
              and not any(row["persistent_deficit"] for row in rows))
    return dict(status="PASS" if passed else "FAIL", X150_min_bar=minimum, RMS_with_pilot_kW=maximum,
                limits=dict(X150_min_bar=p2_bar, RMS_max_kW=rms_kW), minimum_oil_margin_to_120_L=min(margins_L),
                independent_unloaders=independent, grids=rows, scope="T-2.9g")


def main():
    parser = argparse.ArgumentParser(description="Replay X150 on the T-2.9g circuit and interlocks.")
    for name in ("params", "circuit", "out"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--interlocks", type=Path, default=INTERLOCKS)
    parser.add_argument("--p2-bar", type=float, default=120.)
    parser.add_argument("--rms-kW", type=float, default=30.)
    args = parser.parse_args()
    result = evaluate(read_yaml(args.params.resolve()), read_yaml(args.circuit.resolve()),
                      read_yaml(args.interlocks.resolve()), args.p2_bar, args.rms_kW)
    write_json(args.out, result)
    return int(result["status"] != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())
