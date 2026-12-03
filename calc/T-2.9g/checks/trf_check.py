import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hydraulics import SOURCES, simulate, solve_scenarios
from plant import storage_and_drain
from release import model_inputs
from round2_cycle import CycleStudy, read_yaml, write_json


def evaluate(params, circuit, p1_bar=4.65, p3_bar=0.30):
    candidate = model_inputs(circuit, SOURCES)
    cfg = (params if "cycle_model" in params else next(iter(params.values())))["cycle_model"]
    study = CycleStudy()
    pairs = {
        label: (case, study.qualified(case)["details"]["decompression"])
        for label, case in params.items()
    } if "cycle_model" not in params else {
        "input": (params, study.qualified(params)["details"]["decompression"])}
    storage = storage_and_drain(candidate, cfg, {label: row for label, (_, row) in pairs.items()})
    bd = candidate["BD"]
    clearance_mm = bd["bottom_z_mm"] - bd["T0_max_z_mm"]
    if bd["present"] and clearance_mm < 300.:
        return dict(status="FAIL", scope="T-2.9g", BD_clearance_mm=clearance_mm,
                    limits=dict(BD_clearance_mm=300.), criteria=dict(BD_clearance=False), storage=storage)
    mutation = not bd["present"]
    all_rows = {label: solve_scenarios(case["cycle_model"], row, storage, candidate, mutation=mutation)
                for label, (case, row) in pairs.items()}
    if mutation:
        return assess(candidate, storage, all_rows, p1_bar, p3_bar)
    case_rows = [(label, row) for label, rows in all_rows.items() for row in rows]
    peak = max(case_rows, key=lambda pair: pair[1]["LP"]["peak_bar"])
    cavity_rows = [pair for pair in case_rows if pair[1]["LP"]["collapse_peak_bar"] is not None]
    critical = [peak]
    if cavity_rows:
        collapse = max(cavity_rows, key=lambda pair: pair[1]["LP"]["collapse_peak_bar"])
        if collapse != peak:
            critical.append(collapse)
    grids = []
    for label, row in critical:
        params, release = pairs[label]
        rows = [simulate(params["cycle_model"], release, row["case"] | {"dx_m": dx_m})
                for dx_m in (.025, .00625)]
        all_rows[label].extend(rows)
        grids.append(dict(label=label, medium_grid=row, other_grids=rows))
    result = assess(candidate, storage, all_rows, p1_bar, p3_bar)
    result["convergence"] = grids
    return result


def assess(candidate, storage, all_rows, p1_bar=4.65, p3_bar=0.30):
    all_lp = [row["LP"] for rows in all_rows.values() for row in rows]
    peak = max(row["peak_bar"] for row in all_lp)
    minimum = min(row["min_abs_bar"] for row in all_lp)
    collapse = max((row["collapse_peak_bar"] for row in all_lp if row["collapse_peak_bar"] is not None),
                   default=None)
    collapse_limit_bar = min(p1_bar, candidate["LP_design_bar"])
    p3 = all(
        row["min_abs_bar"] >= p3_bar or (
            row["collapse_peak_bar"] is not None and row["collapse_peak_bar"] <= collapse_limit_bar
            and row["cavity_at_end_mL"] <= 1e-6)
        for row in all_lp)
    bd = candidate["BD"]
    submergence_mm = bd["bottom_z_mm"] - bd["T0_max_z_mm"]
    g = candidate["geometry"]
    p_MPa = candidate["LP_design_bar"] / 10
    # Thin-wall hoop and a simply supported strip for the backing span.
    # The inlet details and fatigue of attachments belong to the block design.
    hoop_MPa = p_MPa * g["diffuser_ID_mm"] / (2 * g["diffuser_wall_mm"])
    face_MPa = .75 * p_MPa * (g["diffuser_plate_max_clear_span_mm"] / g["diffuser_wall_mm"])**2
    minimum_yield_MPa = 235.
    diffuser_yield_factor = minimum_yield_MPa / max(hoop_MPa, face_MPa)
    hypotheses = dict(p1=peak <= collapse_limit_bar, p3=p3, BD_present=bd["present"],
                      LP_route=candidate["LP_path"], RV0_separate=candidate["separate_RV0"],
                      diffuser_support=diffuser_yield_factor >= 1.5 and 0 < g["diffuser_length_m"] <= .3,
                      BD_clearance=submergence_mm >= 300.,
                      freeboard=storage["freeboard_mm"] > 0 and storage["gross_box_L"] <= 15.,
                      foam_reserve=storage["foam_reserved_L"] >= 2*max(storage["discharge_L"].values()),
                      breather_capacity=candidate["vent_air_L_min"] >= storage["minimum_vent_air_L_min"],
                      drain_geometry=(g["drain_ID_mm"] >= 50 and g["drain_pitch"] >= .03
                                      and candidate["gravity_outlet"]
                                      and storage["minimum_delivery_submergence_mm"] > 0),
                      tail_no_backwater=(storage["submerged_tail_capacity_L_min"] >= storage["drain_half_full_L_min"]
                                         and storage["tail_vent_above_T0_max_mm"] > 0),
                      emptying_screen=storage["drain_screen_s"] <= 5.5)
    return dict(status="PASS" if all(hypotheses.values()) else "FAIL", scope="T-2.9g",
                P1_peak_gauge_bar=peak, P3_min_abs_bar=minimum, P3_collapse_peak_gauge_bar=collapse,
                limits=dict(P1_peak_gauge_bar=p1_bar, P3_abs_bar=p3_bar, P3_collapse_gauge_bar=collapse_limit_bar,
                            BD_clearance_mm=300., emptying_s=5.5),
                BD_clearance_mm=submergence_mm, mounting_confirmed=bd.get("mounting_confirmed", False),
                diffuser_strength=dict(hoop_MPa=hoop_MPa, inlet_face_MPa=face_MPa,
                                       minimum_yield_MPa=minimum_yield_MPa, yield_factor=diffuser_yield_factor),
                criteria=hypotheses, storage=storage, scenarios=all_rows)


def main():
    parser = argparse.ArgumentParser(description="Check OR8 to BD MOC/DVCM, storage and gravity return.")
    for name in ("params", "circuit", "out"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--p1-bar", type=float, default=4.65)
    parser.add_argument("--p3-bar", type=float, default=.30)
    args = parser.parse_args()
    result = evaluate(read_yaml(args.params.resolve()), read_yaml(args.circuit.resolve()), args.p1_bar, args.p3_bar)
    write_json(args.out, result)
    return int(result["status"] != "PASS")


if __name__ == "__main__":
    raise SystemExit(main())

