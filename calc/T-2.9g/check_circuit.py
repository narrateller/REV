"""Check release ports, interlocks and inherited plus T-2.9g mutations."""
import argparse
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys

from release import CIRCUIT, GRAVITY_ROUTE, INTERLOCKS, PILOT_SECTIONS, UNLOAD_ROUTE
from round2_cycle import ROOT, read_yaml, write_json

sys.path.insert(0, str(ROOT / "calc/T-2.9c"))
baseline_spec = spec_from_file_location("check_circuit_t29c", ROOT / "calc/T-2.9c/check_circuit.py")
inherited = module_from_spec(baseline_spec)
baseline_spec.loader.exec_module(inherited)
from safety_checks import mutation_suite

NEW_MUTATIONS = (
    ("without_BD", "circuit", ("elements", "BD"), None, True),
    ("restore_shared_TRF", "circuit", ("elements", "OR8", "ports", "T"), "TRF", True),
    ("low_BD", "circuit", ("elements", "BD", "bottom_z_mm"), 770., True),
    ("diffuser_too_long", "circuit", ("elements", "DFBD", "length_m"), .31, True),
    ("gravity_pitch_too_low", "circuit", ("elements", "GDBD", "pitch_pct"), 2., True),
    ("gravity_tail_not_vented", "circuit", ("elements", "GDBD", "vented_tail"), False, True),
    ("BD_without_air", "circuit", ("elements", "BDBR"), None, True),
    ("BD_without_level_interlock", "interlocks", ("phases", "press", "entry_conditions"),
     ("drop", "bd_drain_clear"), True),
    ("coupled_pilot", "interlocks", ("pilot_reservation", "independent_unloaders"), False, True),
)


def release_errors(circuit, logic):
    e, lines = circuit["elements"], circuit["lines"]
    bd, gravity = e.get("BD", {}), e.get("GDBD", {})
    diffuser, air = e.get("DFBD", {}), e.get("BDBR", {})
    requirements = circuit.get("requirements", {}).get("T-2.3", {})
    motion = logic.get("BD_monitoring", {})
    pilot = logic.get("pilot_reservation", {})
    cfg = circuit.get("pilot_control", {})
    endpoints = {(name, port) for name, element in e.items()
                 for port, line in element["ports"].items() if line == "TRF"}
    unload = logic["phases"]["unload"]
    branches = logic["operating_branches"]
    errors = []

    def require(condition, message):
        if not condition:
            errors.append(message)

    require(endpoints == {("RV0", "T"), ("T0", "E")} and lines["TRF"]["DN_mm"] == 50
            and lines["TRF"]["Q_L_min"] == 265, "TRF: only RV0 to T0.E, DN50 and 265 L/min")
    require(UNLOAD_ROUTE in unload["routes"] and ["CYM.A", "T0.E"] in unload.get("forbidden_routes", []),
            "unload: required route to BD and isolation from TRF")
    require(GRAVITY_ROUTE in branches.get("bd_gravity", {}).get("routes", []), "BD: dedicated gravity route to T0.GD")
    require(bd.get("open_to_atmosphere") and bd["states"] == {}
            and bd["bottom_z_mm"] - bd["T0_max_z_mm"] >= 300., "BD: open break and bottom at least 300 mm higher than T0 max")
    require(requirements.get("minimum_BD_bottom_above_T0_max_mm") == 300.
            and requirements.get("minimum_gravity_pitch_pct") == 3.
            and requirements.get("gravity_inlet_below_min_T0_level")
            and requirements.get("gravity_inlet_zone") == "дегазация T0", "T-2.3: elevation, slope and T0 delivery requirements")
    require(0 < diffuser.get("length_m", 0) <= .3 and e["OR8"]["DN_mm"] == 9.5
            and e["OR8"].get("diameter_max_mm") == 9.52 and e["OR8"].get("Cd") == .62
            and e["MD"].get("command_ramp_ms") == 0, "MD / OR8: short diffuser and calibrated orifice, no command ramp")
    require(gravity.get("ID_mm", 0) >= 50 and gravity.get("pitch_pct", 0) >= 3
            and gravity.get("vented_tail") and gravity.get("below_min_level")
            and gravity.get("inlet_zone") == "дегазация T0", "gravity: diameter, pitch, vented tail and submerged delivery")
    require(air.get("ports") == {"P": "BDA", "A": "ATM"} and air.get("min_air_L_min", 0) >= 653,
            "BD: atmospheric breather and filter")
    require(all({"bd_drain_clear", "bd_cup_primed"} <= set(logic["phases"][phase].get("entry_conditions", []))
                for phase in ("regen", "press")) and motion.get("check_clear_at_end_of_cycle")
            and motion.get("inhibit_new_press_on_invalid_or_high") and motion.get("do_not_close_MD_due_to_BD_level")
            and motion.get("stop_after_in_progress_cycle") and motion.get("design_blocked_cycles") == 2,
            "BD: block new pressure build-up when the storage or retained cup is unavailable")
    require(cfg.get("independent_unloaders") and pilot.get("independent_unloaders")
            and cfg.get("sections") == pilot.get("sections") == PILOT_SECTIONS
            and pilot.get("retained_section_stays_loaded") and pilot.get("release_both_if_common_enable_lost")
            and all(e[pump]["ports"]["P"] == e[valve]["ports"]["P"] for pump, valve in PILOT_SECTIONS.items())
            and e["XV"]["ports"]["P"] != e["XVA"]["ports"]["P"], "XV/XVA: independent sections and safe common loss")
    return errors


def check(circuit, logic, params, sources):
    result = inherited.check(circuit, logic, params, sources)
    result["safety_errors"].extend(release_errors(circuit, logic))
    result["passed"] &= not result["safety_errors"]
    return result


def specs(params):
    return inherited.mutation_specs(params) + inherited.CASES + inherited.ZSF_CASES + NEW_MUTATIONS


def evaluate(circuit_path=CIRCUIT, logic_path=INTERLOCKS):
    circuit, logic = read_yaml(circuit_path), read_yaml(logic_path)
    params = read_yaml(logic["reference"])
    sources = inherited.load_sources()

    def compare(model, interlocks):
        return check(model, interlocks, params, sources)

    result = compare(circuit, logic)
    expected = specs(params)
    mutations = mutation_suite(circuit, logic, compare, expected) if result["passed"] else []
    rejected = sum(test["status"] == "FAIL" for test in mutations)
    result["mutations"] = dict(expected=len(expected), total=len(mutations), rejected=rejected, cases=mutations)
    result["defects"] = sum(len(result[key]) for key in (
        "safety_errors", "errors", "route_errors", "rating_errors", "unknown_sensor_references",
        "unmapped_reference_steps"))
    result["passed"] &= rejected == len(expected)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--circuit", type=Path, default=CIRCUIT)
    parser.add_argument("--interlocks", type=Path, default=INTERLOCKS)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    result = evaluate(args.circuit.resolve(), args.interlocks.resolve())
    if args.out:
        write_json(args.out, {"circuit": result})
    print(f"{result['defects']} defects; {result['mutations']['rejected']}/{result['mutations']['expected']} mutations rejected")
    for key in ("errors", "route_errors", "rating_errors", "unknown_sensor_references", "safety_errors"):
        for failure in result[key]:
            print(failure)
    return int(not result["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
