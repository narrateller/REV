"""Run the MA geometric screen, mass balance, and unmodified cycle gates."""

from copy import deepcopy
from hashlib import sha256
import json
from math import floor, log10, pi
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

import yaml

sys.dont_write_bytecode = True
from geometry import run_brep, screen
from render_report import render


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SETUP = yaml.safe_load((HERE / "sources.yaml").read_bytes())
REFERENCES = SETUP["references"]
INPUTS = SETUP["screen_inputs"]
CRITERIA = ROOT / REFERENCES["criteria"]["path"]
PARAMS = HERE / "params/params.t22j.yaml"
GATES = ROOT / "gates.t22j.json"
GMSH = Path(os.environ.get("REV_GMSH", "E:/Tools/FreeCAD-1.1/bin/gmsh.exe"))
GATE_IDS = ("G-PFACE", "G-DOSE", "G-CYCLE")


def source(key):
    return ROOT / REFERENCES[key]["path"]


def load_yaml(path):
    return yaml.safe_load(path.read_bytes())


def dump_json(path, result):
    path.write_text(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
                    encoding="utf-8", newline="\n")


def protected_hashes():
    paths = [ROOT / "DECISIONS.md", CRITERIA, *sorted((ROOT / "ops/gates").rglob("*.py")),
             source("cover"), source("circuit"), source("interlocks"), source("cycle_inputs"),
             source("station_mass")]
    return {p.relative_to(ROOT).as_posix(): sha256(p.read_bytes()).hexdigest() for p in paths}


def tf_limit(params):
    cyl = params["main_cylinder"]
    cm = params["cycle_model"]
    swept_L = pi / 4 * cyl["bore_mm"]**2 * cyl["stroke_mm"] / 1e6
    rod_L = pi / 4 * cm["mechanics"]["main_rod_mm"]**2 * cyl["stroke_mm"] / 1e6
    oil_L = cm["tank"]["oil_L"]
    max_cap_dead_L = (oil_L - rod_L) / 1.5 - swept_L
    return {"available_oil_L": oil_L, "swept_L": swept_L, "rod_displacement_L": rod_L,
            "max_cap_dead_L": max_cap_dead_L,
            "max_V_cover_L": max_cap_dead_L - cm["oil"]["cap_dead_L"]}


def render_params(text, baseline, volume_L, comment):
    pattern = r"(?m)^([ \t]+cap_dead_L:[ \t]+)[^\r\n]*"
    assert len(re.findall(pattern, text)) == 1
    updated = re.sub(pattern, lambda m: f"{m[1]}{volume_L!r}  # {comment}", text)
    expected = deepcopy(baseline)
    expected["cycle_model"]["oil"]["cap_dead_L"] = volume_L
    assert yaml.safe_load(updated) == expected
    return updated


def gate(params_path, out, available_oil_L, case):
    cmd = [sys.executable, "ops/gates/calc_gates.py", "--params",
           params_path.relative_to(ROOT).as_posix(), "--criteria", CRITERIA.relative_to(ROOT).as_posix(),
           "--out", out.relative_to(ROOT).as_posix(), "--gates", ",".join(GATE_IDS)]
    process = subprocess.run(cmd, cwd=ROOT, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
                             capture_output=True, timeout=180)
    if process.returncode not in (0, 1) or not out.is_file():
        raise RuntimeError((process.stdout + process.stderr).decode(errors="replace"))
    report = json.loads(out.read_bytes())
    assert "ERROR" not in {row["status"] for row in report["gates"]}, report
    assert report["criteria_sha256"] == sha256(CRITERIA.read_bytes()).hexdigest()
    cycle = next(row for row in report["gates"] if row["id"] == "G-CYCLE")
    details = cycle["details"]
    required_L = details["fill"]["buffer_min_L"]
    return {
        "case": case, "cap_dead_L": load_yaml(params_path)["cycle_model"]["oil"]["cap_dead_L"],
        "cycle_s": cycle["value"], "rms_kW": details["rms_power_kW"],
        "tf_required_oil_L": required_L, "tf_oil_margin_L": available_oil_L - required_L,
        "tf_buffer_ok": available_oil_L >= required_L,
        "cap_exhaust_bar": details["fill"]["cap_exhaust_bar"],
        "cap_intake_max_L_min": details["fill"]["cap_intake_max_L_min"],
        "gate_status": {row["id"]: row["status"] for row in report["gates"]},
        "cycle_checks_failed": [key for key, value in details["checks"].items() if not value],
        "exit_code": process.returncode,
    }


def scan(original, params, brep, tf, scratch):
    base_L = params["cycle_model"]["oil"]["cap_dead_L"]
    legacy_L = base_L + brep["ZSF_L"] + brep["legacy_MA_L"]
    bare_oblique_L = base_L + brep["ZSF_L"] + brep["oblique_MA_rounded_L"]
    comment = "Baseline T-2.2 cover only: 0.8 + OCC volume from calc/T-2.2j/results.json (STOP)"
    PARAMS.parent.mkdir(exist_ok=True)
    PARAMS.write_text(render_params(original, params, legacy_L, comment), encoding="utf-8", newline="\n")
    legacy = gate(PARAMS, GATES, tf["available_oil_L"], "t22_replay_without_external_block")
    points = [
        (base_L, "t29b_original"),
        (3.3, "scan_3p3"),
        (bare_oblique_L, "oblique_bare_cover_lower_bound"),
        (floor(tf["max_cap_dead_L"] * 10**6) / 10**6, "last_tf_feasible_1uL"),
        (3.99, "rounded_card_limit"),
        (7.6, "scan_7p6"),
    ]
    case_file = scratch / "scan.yaml"
    rows = [legacy]
    for cap_dead_L, case in points:
        case_file.write_text(
            render_params(original, params, cap_dead_L, f"Volume scan {case}"),
            encoding="utf-8", newline="\n",
        )
        rows.append(gate(case_file, scratch / "scan.json", tf["available_oil_L"], case))
    rows.sort(key=lambda row: row["cap_dead_L"])
    return rows, legacy


def viscosity_mm2_s(oil):
    # Same two-point Walther calculation as T-2.9b, evaluated at the map temperature.
    x = log10(oil["temperature_C"] + 273.15)
    (x0, y0), (x1, y1) = [
        (log10(t + 273.15), log10(log10(nu + 0.7))) for t, nu in oil["viscosity_C_mm2_s"]
    ]
    return 10 ** (10 ** (y0 + (x - x0) * (y1 - y0) / (x1 - x0))) - 0.7


def straight_loss(Q_L_min, n, d_mm, L_mm, density_kg_m3, nu_mm2_s, design_f):
    area_m2 = n * pi / 4 * (d_mm / 1000)**2
    v_m_s = Q_L_min / 60_000 / area_m2
    if not v_m_s:
        return {"v_m_s": 0.0, "Re": 0.0, "q_bar": 0.0, "darcy_dp_bar": 0.0}
    Re = v_m_s * d_mm * 1000 / nu_mm2_s
    # 64/Re is the laminar solution, also used by T-2.9b as a cold-oil floor.
    darcy = max(design_f, 64 / Re)
    q_bar = density_kg_m3 * v_m_s**2 / 200_000
    return {"v_m_s": v_m_s, "Re": Re, "q_bar": q_bar,
            "darcy_dp_bar": darcy * L_mm / d_mm * q_bar}


def hydraulics(params, cover, candidates, reference_gate):
    cm = params["cycle_model"]
    valves, oil = cm["valves"], cm["oil"]
    nu = viscosity_mm2_s(oil)
    circuit = load_yaml(source("circuit"))
    components = circuit["elements"]
    Q_supply = min(cm["pump"]["line_limit_L_min"], components["MP"]["Q_L_min"])
    rod_fraction = (cm["mechanics"]["main_rod_mm"] / params["main_cylinder"]["bore_mm"])**2
    regen_L_min = min(valves["main_metering_L_min"], Q_supply / rod_fraction,
                      components["MRC"]["Q_L_min"] / (1 - rod_fraction))
    Q_max = lambda *tags: sum(components[tag]["Q_L_min"] for tag in tags)
    phases = [
        ("prefill_eject", "TF → PF → ZSF → CYM.A", 0, reference_gate["cap_intake_max_L_min"]),
        ("closed_ports", "P1 → MP → MHOLD → MA → CYM.A", Q_supply, 0),
        ("regen", "P1 + MB → MR/MRC → MA → CYM.A", regen_L_min, 0),
        ("press", "P1 → MP → MHOLD → MA → CYM.A", Q_supply, 0),
        ("hold_pressure_taps", "PTA/PTB, statically pressurized", 0, 0),
        ("unload", "CYM.A → MA → MD/OR8 → T0", Q_max("MD"), 0),
        ("return", "CYM.A → MA → MF → PF → TF", circuit["lines"]["MA"]["Q_L_min"], 0),
        ("emergency_dump", "CYM.A → MA → ME1/ME2 → TEA/TEB", Q_max("ME1", "ME2"), 0),
        ("residual_dump", "CYM.A → MA → MEB1/MEB2 → TEA/TEB", Q_max("MEB1", "MEB2"), 0),
        ("pressure_relief", "CYM.A → MA → RVM → TEM", Q_max("RVM"), 0),
    ]
    pipe = valves["fill_pipe"]
    f = pipe["darcy_factor"]

    def loss(flow, n, d, L):
        return straight_loss(flow, n, d, L, oil["density_kg_m3"], nu, f)

    rows = {}
    for name, route, Q_L_min, Q_ZSF_L_min in phases:
        dn125 = loss(Q_L_min, 1, pipe["cap_ID_mm"], pipe["length_m"] * 1000)
        legacy = loss(Q_L_min, cover["MA_branches"], cover["MA_branch_ID_mm"],
                      (cover["OD_mm"] - cover["through_ZSF_ID_mm"]) / 2)
        row = {
            "route": route, "Q_MA_L_min": Q_L_min, "Q_ZSF_L_min": Q_ZSF_L_min,
            "old_straight_drillings": legacy, "DN125_darcy_plus_local_budget_bar":
            dn125["darcy_dp_bar"] + pipe["local_K"] * dn125["q_bar"],
        }
        for layout, data in candidates.items():
            row[layout] = loss(Q_L_min, data["n"], data["d_mm"], data["L_mm"])
        if name == "return":
            # Use the gate's exact steady line law here (fixed Darcy coefficient).
            reference_budget_bar = (f * pipe["length_m"] / (pipe["cap_ID_mm"] / 1000)
                                    + pipe["local_K"]) * dn125["q_bar"]
            oblique = row["oblique"]
            row["return_gate_steady_DN125_bar"] = reference_budget_bar
            row["remaining_K_at_oblique_branch_velocity_if_entire_line_budget_used"] = (
                (reference_budget_bar - oblique["darcy_dp_bar"]) / oblique["q_bar"]
            )
        rows[name] = row
    return {"oil_temperature_C": oil["temperature_C"], "viscosity_mm2_s": nu,
            "t29b_aggregate_line_loss_bar": valves["line_loss_bar"], "phases": rows,
            "qualification": "STOP; isolated total MA loss for either route is unavailable"}


def mass_balance(brep, survey, tf, params):
    rho = INPUTS["steel_density_kg_L"]
    max_MA_L = tf["max_V_cover_L"] - brep["ZSF_L"]
    delta_min_kg = (brep["legacy_MA_L"] - max_MA_L) * rho
    legacy_kg = brep["legacy_cover_steel_L"] * rho
    reported_kg = json.loads(source("cap_mass").read_bytes())["mass"]["B"]["cover_selected_kg"]
    assert abs(legacy_kg - reported_kg) < 0.01, (legacy_kg, reported_kg)
    # The older T-2.3 sharp-port integral independently gives a weaker bound.
    analyt_min_kg = (sum(survey.values()) - tf["max_V_cover_L"]) * rho
    oblique_kg = brep["oblique_cover_steel_L"] * rho
    old_MA_L = brep["legacy_MA_L"]
    new_MA_L = brep["oblique_MA_rounded_L"]
    oil_kg_L = params["cycle_model"]["oil"]["density_kg_m3"] / 1000
    station = load_yaml(source("station_mass"))["mass_reconciliation_t29b"]
    dry_ledger_kg = oblique_kg - legacy_kg
    oil_ledger_kg = (new_MA_L - old_MA_L) * oil_kg_L
    return {
        "blank_kg": brep["blank_L"] * rho,
        "reference_reported_kg": reported_kg,
        "reference_replayed_kg": legacy_kg,
        "cover_without_MA_kg": brep["steel_excluding_MA_L"] * rho,
        "max_MA_plus_block_L_with_exact_ZSF": max_MA_L,
        "cover_mass_lower_bound_kg": legacy_kg + delta_min_kg,
        "minimum_additional_dry_cut_kg": delta_min_kg,
        "independent_sharp_survey_mass_increase_lower_bound_kg": analyt_min_kg,
        "oblique_cover_kg": oblique_kg,
        "ledger_delta_kg": {"cover": dry_ledger_kg, "oil_in_cover": oil_ledger_kg,
                            "new_block_or_delta_MF_housing": None, "block_oil_and_fittings": None},
        "known_delta_subtotal_kg": dry_ledger_kg + oil_ledger_kg,
        "station_reference_kg": station["station_kg"],
        "A_reference_range_kg": station["machine_A_kg_range"],
    }


def design_stop(baseline, results):
    output = deepcopy(baseline)
    output.update(task="T-2.2j", round=1, status="STOP", accepted_for_CAD=False)
    output["cover"]["status"] = "STOP"
    output["cover"]["geometry_and_strength_scope"] = "T-2.2 reference only"
    output["MA_t22j_screen"] = {
        "status": "REJECTED_MASS_CONSTRAINT",
        "candidate": results["candidates"]["oblique"],
        "block_attachment": {"concept": "Rear-facing adapter at eight outlets to MF Double-B",
                             "status": "UNQUALIFIED", "max_extra_oil_L": results["remaining_block_volume_L"]},
        "bare_cover_pressure_oil_volume_L": {
            "analytical_sharp": results["oblique_bare_cover_analytical_L"],
            "BRep_with_fillets": results["oblique_bare_cover_BRep_L"],
        },
        "mass": results["mass"],
        "FEA": {"status": "NOT_RUN", "reason": "Mass constraint fails for channel-only layouts"},
    }
    path = ROOT / "design/main_cylinder_rear.t22j.yaml"
    path.write_text(yaml.safe_dump(output, sort_keys=False, allow_unicode=True), encoding="utf-8", newline="\n")


def run():
    before = protected_hashes()
    original = source("cycle_inputs").read_bytes().decode("utf-8")
    params = yaml.safe_load(original)
    tf = tf_limit(params)
    baseline = load_yaml(source("cover"))
    cover = baseline["cover"]
    candidates = {
        key: screen(data, cover, INPUTS) for key, data in INPUTS["candidates"].items()
    }
    oblique = candidates["oblique"]
    with TemporaryDirectory(prefix="screen-", dir=HERE) as folder:
        scratch = Path(folder)
        brep = run_brep(GMSH, source("cap_geometry").read_text(encoding="utf-8"),
                        oblique, cover, INPUTS, scratch)
        scan_rows, reference_gate = scan(original, params, brep, tf, scratch)

    survey = json.loads(source("base_volume").read_bytes())["oil_diagnostics"]["fixed_cover_by_element_L"]
    V_analyt_L = survey["ZSF_axial_bore_in_cover"] + oblique["sharp_volume_L"]
    V_Brep_L = brep["ZSF_L"] + brep["oblique_MA_rounded_L"]
    error_pct = 100 * abs(V_Brep_L - V_analyt_L) / V_Brep_L
    assert error_pct <= 2
    assert abs(brep["oblique_MA_sharp_L"] - oblique["sharp_volume_L"]) < 1e-7
    mass = mass_balance(brep, survey, tf, params)
    flow = hydraulics(params, cover, candidates, reference_gate)
    results = {
        "task": "T-2.2j", "status": "STOP",
        "blocker": "Reducing pressure-oil volume by rerouting alone increases the machined cover mass",
        "candidates": candidates, "volume_BRep_L": brep, "t23_analytical_reference_L": survey,
        "oblique_bare_cover_analytical_L": V_analyt_L, "oblique_bare_cover_BRep_L": V_Brep_L,
        "bare_cover_volume_error_pct": error_pct,
        "remaining_block_volume_L": tf["max_V_cover_L"] - V_Brep_L,
        "mass": mass, "hydraulics": flow, "tf_limit": tf, "cap_dead_scan": scan_rows,
        "reference_gate": reference_gate,
        "FEA": {"status": "NOT_RUN", "reason": "No selected layout complies with the cover mass bound"},
    }
    metrics = {
        "task": "T-2.2j", "status": "STOP", "layout": "oblique_cover_only_unqualified",
        "ma_channels": {key: oblique[key] for key in ("n", "d_mm", "L_mm")},
        "ligament_min_mm": {key: row["nominal_sharp_bore_lower_bound_mm"]
                            for key, row in oblique["ligament_screen"].items()},
        "dp_by_phase_bar_new": {name: None if row["Q_MA_L_min"] else 0
                                for name, row in flow["phases"].items()},
        "dp_by_phase_bar_t29b": {name: None if row["Q_MA_L_min"] else 0
                                 for name, row in flow["phases"].items()},
        "V_MA_block_L": None, "V_cover_L": None, "V_cover_L_method2": None,
        "V_bare_cover_L": V_analyt_L, "V_bare_cover_L_method2": V_Brep_L,
        "static_factor_Rp650": None, "static_factor_Rp600": None, "fkm_factor": None,
        "mesh_convergence": None,
        "cover_mass_kg": mass["oblique_cover_kg"], "block_mass_kg": None,
        "machine_A_delta_kg": None, "machine_A_delta_known_subtotal_kg": mass["known_delta_subtotal_kg"],
        "minimum_additional_dry_cut_kg": mass["minimum_additional_dry_cut_kg"],
        "cycle_gate_input": reference_gate["case"],
        "cycle_gate_s": reference_gate["cycle_s"], "rms_kW": reference_gate["rms_kW"],
        "tf_buffer_ok": reference_gate["tf_buffer_ok"], "cap_dead_scan": scan_rows,
    }
    dump_json(HERE / "results.json", results)
    dump_json(ROOT / "metrics.json", metrics)
    design_stop(baseline, results)
    report = render(results)
    assert "?" not in report
    (ROOT / "report.md").write_text(report, encoding="utf-8", newline="\n")
    assert before == protected_hashes()
    return results


def main():
    first = run()
    outputs = [HERE / "results.json", PARAMS, HERE / "oblique_volume.geo",
               ROOT / "metrics.json", ROOT / "report.md", ROOT / "design/main_cylinder_rear.t22j.yaml", GATES]
    hashes = {p.relative_to(ROOT).as_posix(): sha256(p.read_bytes()).hexdigest() for p in outputs}
    second = run()
    assert first == second
    assert hashes == {p.relative_to(ROOT).as_posix(): sha256(p.read_bytes()).hexdigest() for p in outputs}
    assert "?" not in (ROOT / "report.md").read_text(encoding="utf-8")
    check = {
        "task": "T-2.2j", "status": "STOP", "gate_input": PARAMS.relative_to(ROOT).as_posix(),
        "gate_results": second["reference_gate"]["gate_status"],
        "gate_exit_code": second["reference_gate"]["exit_code"],
        "only_semantic_param_change": "cycle_model.oil.cap_dead_L",
        "protected_inputs_unchanged": True,
        "independent_bare_cover_volume_within_2_percent": True,
        "legacy_mass_BRep_agrees_with_t22": True,
        "results_and_params_byte_identical_after_two_runs": True,
        "output_sha256": hashes,
        "report_contains_no_question_mark": True,
        "FEA": second["FEA"],
        "scratch_removed": not list(HERE.glob("screen-*")),
    }
    dump_json(ROOT / "self_check.json", check)


if __name__ == "__main__":
    main()
