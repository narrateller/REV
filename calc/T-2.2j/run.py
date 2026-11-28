"""Run the MA geometric screen, mass balance, and unmodified cycle gates."""

from copy import deepcopy
from hashlib import sha256
import json
from math import atan, floor, hypot, log10, pi, sqrt, tan
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

import yaml

sys.dont_write_bytecode = True
from block import tract, volumes
from geometry import polar, run_brep, screen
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
    out.unlink(missing_ok=True)
    cmd = [sys.executable, "ops/gates/calc_gates.py", "--params",
           params_path.relative_to(ROOT).as_posix(), "--criteria", CRITERIA.relative_to(ROOT).as_posix(),
           "--out", str(out)]
    process = subprocess.run(cmd, cwd=ROOT, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
                             capture_output=True, timeout=180)
    if process.returncode not in (0, 1) or not out.is_file():
        raise RuntimeError((process.stdout + process.stderr).decode(errors="replace"))
    report = json.loads(out.read_bytes())
    assert tuple(row["id"] for row in report["gates"]) == GATE_IDS, report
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


def scan(original, params, brep, tf, scratch, V_cover_L):
    base_L = params["cycle_model"]["oil"]["cap_dead_L"]
    new_L = base_L + V_cover_L
    legacy_L = base_L + brep["ZSF_L"] + brep["legacy_MA_L"]
    bare_L = base_L + brep["ZSF_L"] + brep["oblique_MA_rounded_L"]
    comment = "STOP round 2: 0.8 + modeled cover and MA block through MF B faces (results.json)"
    PARAMS.write_text(render_params(original, params, new_L, comment), encoding="utf-8", newline="\n")
    diagnostic = gate(PARAMS, GATES, tf["available_oil_L"], "t22j_modeled_to_MF_B_faces")
    points = [
        (base_L, "t29b_original"),
        (3.3, "scan_3p3"),
        (bare_L, "oblique_cover_without_block"),
        (bare_L + INPUTS["block"]["extra_oil_limit_L"], "oblique_with_0p17_L_block"),
        (floor(tf["max_cap_dead_L"] * 10**6) / 10**6, "last_tf_feasible_1uL"),
        (3.99, "rounded_card_limit"),
        (legacy_L, "T22_cover_without_block"),
        (7.6, "scan_7p6"),
    ]
    case_file = scratch / "scan.yaml"
    rows = [diagnostic]
    for cap_dead_L, case in points:
        case_file.write_text(
            render_params(original, params, cap_dead_L, f"Volume scan {case}"),
            encoding="utf-8", newline="\n",
        )
        rows.append(gate(case_file, scratch / "scan.json", tf["available_oil_L"], case))
    rows.sort(key=lambda row: row["cap_dead_L"])
    return rows, diagnostic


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


def hydraulics(params, cover, ma, block, reference_gate):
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
        dn125_bar = dn125["darcy_dp_bar"] + pipe["local_K"] * dn125["q_bar"]
        rows[name] = tract(Q_L_min, route, legacy, dn125_bar, ma, block, oil, pipe, nu)
        rows[name].update(Q_ZSF_L_min=Q_ZSF_L_min, old_DN125_equivalent_bar=dn125_bar)
    ret = rows["return"]
    gate_return_bar = reference_gate["cap_exhaust_bar"]
    return {"oil_temperature_C": oil["temperature_C"], "viscosity_mm2_s": nu,
            "t29b_aggregate_line_loss_bar": valves["line_loss_bar"], "phases": rows,
            "return_cap_exhaust_with_pressure_delta_bar": gate_return_bar + ret["increase_bar"],
            "return_cap_exhaust_with_budget_bound_at_least_bar":
                gate_return_bar + ret["block_budget_lower_bound_increase_bar"],
            "return_cap_exhaust_limit_bar": valves["mf_exhaust_budget_bar"],
            "return_extra_drag_N": ret["increase_bar"] * 1e5 * pi/4
                * (params["main_cylinder"]["bore_mm"]/1000)**2}


def ligament_check(ma, cover, block, pocket):
    tilt_rad = atan((ma["rear_r_mm"] - ma["front_r_mm"]) / cover["thickness_mm"])
    # Projection of the drift disk in the plane of an inclined bore mouth.
    max_drift_mm = ma["L_mm"] / 100 * INPUTS["drill_drift_mm_per_100_mm"]
    projected_drift_mm = max_drift_mm * ma["L_mm"] / cover["thickness_mm"]
    # Offset of the tangent of a fillet on the acute side of the ellipse.
    blend_footprint_mm = INPUTS["fillet_mm"] / tan((pi/2 - tilt_rad)/2)
    rows = deepcopy(ma["ligament_screen"])
    for row in rows.values():
        row["min_with_fillet_and_drift_mm"] = (
            row["nominal_sharp_bore_lower_bound_mm"] - projected_drift_mm - blend_footprint_mm
        )
    nut = rows["MJT_nut_OD60"]
    sleeve_gap_mm = (nut["clearance_to_axis_mm"] - block["inlet_sleeve_R_mm"])
    mx, my, z_mm = polar(225., 11.25, cover["thickness_mm"])
    pocket_pad_mm = hypot(pocket["center_r_mm"]-mx, my) - pocket["cutter_r_mm"] - 33.
    return {
        "all": rows, "minimum_mm": min(row["min_with_fillet_and_drift_mm"] for row in rows.values()),
        "drift_mm": max_drift_mm, "projected_drift_mm": projected_drift_mm,
        "blend_footprint_mm": blend_footprint_mm,
        "max_MA_cover_r_mm": ma["rear_r_mm"] + ma["projected_radius_mm"]
            + projected_drift_mm + blend_footprint_mm,
        "max_tool_OD_for_10mm_from_rounded_bore_mm": 2*(nut["min_with_fillet_and_drift_mm"] + 30. - 10.),
        "max_tool_OD_for_10mm_from_block_collar_mm": 2*(sleeve_gap_mm + 30. - 10.),
        "block_collar_to_MJT_OD60_mm": sleeve_gap_mm,
        "pocket_to_M36_bearing_pad_mm": pocket_pad_mm, "pocket_to_M36_hole_mm": pocket_pad_mm + 13.5,
        "pocket_start_z_mm": pocket["floor_z_mm"], "pocket_test_reference_xyz_mm": [mx, my, z_mm],
    }


def mass_balance(brep, block, params):
    rho_kg_L = INPUTS["steel_density_kg_L"]
    legacy_kg = brep["legacy_cover_steel_L"] * rho_kg_L
    reported_kg = json.loads(source("cap_mass").read_bytes())["mass"]["B"]["cover_selected_kg"]
    assert abs(legacy_kg - reported_kg) < .01, (legacy_kg, reported_kg)
    cover_kg = brep["finished_cover_steel_L"] * rho_kg_L
    block_kg = block["steel_BRep_L"] * rho_kg_L
    oil_kg_L = params["cycle_model"]["oil"]["density_kg_m3"] / 1000
    station = load_yaml(source("station_mass"))["mass_reconciliation_t29b"]
    ledger = {
        "cover": cover_kg - legacy_kg,
        "oil_in_cover": (brep["oblique_MA_rounded_L"] - brep["legacy_MA_L"]) * oil_kg_L,
        "existing_MF_housing_T26": 0.,
        "added_MA_block_to_MF_B_faces": block_kg,
        "added_block_oil_to_MF_B_faces": block["oil_BRep_L"] * oil_kg_L,
        "unmodeled_fittings_seals_and_auxiliary_drilling": None,
    }
    delta_kg = sum(value for value in ledger.values() if value is not None)
    return {
        "reference_cover_kg": legacy_kg, "cover_before_pockets_kg": brep["oblique_cover_steel_L"] * rho_kg_L,
        "pocket_removal_kg": brep["dry_pockets_L"] * rho_kg_L, "finished_cover_kg": cover_kg,
        "block_kg": block_kg, "ledger_delta_kg": ledger, "delta_modeled_kg": delta_kg,
        "station_reference_kg": station["station_kg"], "A_reference_range_kg": station["machine_A_kg_range"],
        "A_modeled_range_kg": [v+delta_kg for v in station["machine_A_kg_range"]],
    }


def fea_summary(screens, ma):
    fea_dir = HERE / "cap_fea"
    levels = [json.loads((fea_dir / f"oblique_fluted_{i}.json").read_bytes()) for i in range(3)]
    ref = json.loads(source("cap_geometry").with_suffix(".json").read_bytes())
    finest = levels[-1]
    primary_regions = ("global", "ZSF_taps", "MA_A_blend", "MA_rear_blend", "MA_bore", "rim_pocket_roots")
    comparison = {}
    for name in primary_regions:
        comparison[name] = {
            "static_VM_MPa": [row["regions"][name]["static_VM_MPa"] for row in levels],
            "fkm_factor": [row["regions"][name]["fkm_factor"] for row in levels],
        }
    for row in comparison.values():
        for key in ("static_VM_MPa", "fkm_factor"):
            pts = row[key]
            row[f"{key}_last_change_pct"] = 100 * abs(pts[-2]/pts[-1]-1)
    fixed_points = {}
    for name, point in finest["interior_probes"].items():
        if "peak_VM_MPa" not in point:
            continue
        last_two = [row["interior_probes"][name] for row in levels[-2:]]
        if "peak_VM_MPa" in last_two[0]:
            fixed_points[name] = {
                "static_VM_last_change_pct": 100 * abs(last_two[0]["peak_VM_MPa"]/point["peak_VM_MPa"]-1),
                "cyclic_range_VM_last_change_pct":
                    100 * abs(last_two[0]["cyclic_range_VM_MPa"]/point["cyclic_range_VM_MPa"]-1),
            }
    # Lame closed-end thick cylinder on a conservative local ligament. Kirsch
    # supplies an independent elastic order-of-magnitude concentration factor.
    a_mm = ma["d_mm"] / 2
    b_mm = a_mm + screens["minimum_mm"]
    p_MPa = 31.5
    radial_MPa = -p_MPa
    hoop_MPa = p_MPa * (b_mm**2+a_mm**2) / (b_mm**2-a_mm**2)
    axial_MPa = p_MPa * a_mm**2 / (b_mm**2-a_mm**2)
    vm_MPa = sqrt(((radial_MPa-hoop_MPa)**2+(hoop_MPa-axial_MPa)**2
                   +(axial_MPa-radial_MPa)**2) / 2)
    generated_kt = finest["regions"]["MA_rear_blend"]["stress_range_VM_MPa"] / (vm_MPa*30/31.5)
    return {
        "status": "DIAGNOSTIC_COVER", "levels": [row["mesh_near_mm"] for row in levels],
        "elements": [row["elements"] for row in levels],
        "mesh_sha256": [row["mesh_sha256"] for row in levels],
        "zones_convergence": comparison, "fixed_probes_convergence": fixed_points,
        "peak_last_change_pct": comparison["global"]["static_VM_MPa_last_change_pct"],
        "max_new_zone_peak_change_pct": max(row["static_VM_MPa_last_change_pct"] for row in comparison.values()),
        "reference_global": ref["regions"]["global"],
        "reference_fixed_probes": ref["interior_probes"],
        "new_global": finest["regions"]["global"], "new_regions": finest["regions"],
        "new_fixed_probes": finest["interior_probes"],
        "max_force_residual_fraction": max(c["residual_fraction"] for row in levels for c in row["balances"].values()),
        "max_pressure_projection_correction_fraction":
            max(abs(row["projected_pressure_resultant_error_fraction"]) for row in levels),
        "static_margin_to_Rp650_div_1p5_MPa": 650/1.5 - finest["regions"]["global"]["static_VM_MPa"],
        "hand_check": {"lame_radial_MPa": radial_MPa, "lame_hoop_MPa": hoop_MPa,
                       "lame_axial_MPa": axial_MPa, "lame_VM_MPa": vm_MPa,
                       "kirsch_Kt_screen": 3, "lame_times_kirsch_screen_VM_MPa": 3*vm_MPa,
                       "FEA_rear_range_to_Lame_300bar_ratio": generated_kt},
        "ZSF_preload_per_M27_N": finest["modelled_valve_preload_each_N"],
        "reference_ZSF_preload_per_M27_N": ref["modelled_valve_preload_each_N"],
        "mass_kg": finest["mass_kg"],
    }


def design_file(baseline, results):
    output = deepcopy(baseline)
    output.update(task="T-2.2j", round=2, status="STOP", accepted_for_CAD=False)
    cover = output["cover"]
    for name in ("MA_branch_ID_mm", "MA_centrelines_from_barrel_seat_mm", "MA_equivalent_ID_mm",
                 "MA_nominal_ligament_to_M36_mm", "finest_mesh_level", "strength",
                 "convergence", "force_balance_residual_fraction"):
        cover.pop(name)
    cover.update(status="STOP", selected_execution="oblique_MA_with_dry_rim_pockets",
                 MA_branch_ID_mm=results["ma_channels"]["d_mm"],
                 MA_ligament_to_M36_mm=results["ligaments"]["all"]["M36"]["min_with_fillet_and_drift_mm"],
                 MA=results["ma_channels"], dry_pockets=INPUTS["dry_pockets"], strength=results["FEA"],
                 finished_mass_kg=results["mass"]["finished_cover_kg"],
                 held_for=["MF manifold volume and return losses",
                           "MF installation envelope, mounting, fastening and seals",
                           "Tool envelope and local attachment load transfer"])
    output["ZSF"]["selected_tensioning_D_GK_08"] = {
        "type": "MJT / Superbolt", "nominal_nut_OD_mm": 60.0,
        "max_preload_each_N": results["FEA"]["ZSF_preload_per_M27_N"],
        "tool_envelope": "open",
        "TSR_data": "T-2.2 reference, superseded for assembly by D-GK-08",
    }
    output["MA_block"] = {"status": "REJECTED_DIAGNOSTIC", "geometry": INPUTS["block"],
                          "volumes": results["block"], "cover_pressure_oil":
                              {key: results[key] for key in ("V_cover_L", "V_cover_L_method2", "volume_error_pct")},
                          "boundary": results["block"]["boundary"], "mass_kg": results["mass"]["block_kg"]}
    output["mass"]["T22j_A_reconciliation"] = results["mass"]
    path = ROOT / "design/main_cylinder_rear.t22j.yaml"
    path.write_text(yaml.safe_dump(output, sort_keys=False, allow_unicode=True), encoding="utf-8", newline="\n")


def run():
    before = protected_hashes()
    original = source("cycle_inputs").read_bytes().decode("utf-8")
    params = yaml.safe_load(original)
    tf = tf_limit(params)
    baseline = load_yaml(source("cover"))
    cover = baseline["cover"]
    ma = screen(INPUTS["ma_channels"], cover, INPUTS)
    block = INPUTS["block"]
    screens = ligament_check(ma, cover, block, INPUTS["dry_pockets"])
    with TemporaryDirectory(prefix="screen-", dir=HERE) as folder:
        scratch = Path(folder)
        brep = run_brep(GMSH, source("cap_geometry").read_text(encoding="utf-8"),
                        ma, cover, INPUTS, scratch)
        block_volumes = volumes(block, ma, cover, GMSH, scratch)
        survey = json.loads(source("base_volume").read_bytes())["oil_diagnostics"]["fixed_cover_by_element_L"]
        analyt_L = survey["ZSF_axial_bore_in_cover"] + ma["sharp_volume_L"] + block_volumes["oil_analytical_L"]
        brep_L = brep["ZSF_L"] + brep["oblique_MA_rounded_L"] + block_volumes["oil_BRep_L"]
        error_pct = 100 * abs(brep_L - analyt_L) / brep_L
        assert error_pct <= 2
        rows, selected = scan(original, params, brep, tf, scratch, max(brep_L, analyt_L))
    assert abs(brep["oblique_MA_sharp_L"] - ma["sharp_volume_L"]) < 1e-7
    legacy_mf = next(row for row in load_yaml(source("legacy_mf_volume"))["oil_modulus_inputs"]["routed_estimates"]
                     if row["name"] == "MF pocket on MA side")
    block_volumes["legacy_MF_MA_pocket_proxy_L"] = pi/4 * legacy_mf["ID_mm"]**2 * legacy_mf["length_mm"] / 1e6
    stud_tip_z_mm = cover["thickness_mm"] + baseline["integration"]["M27_stud_tip_from_cover_mount_mm"]
    connector_bottom_z_mm = (block["gallery_floor_z_mm"] + block["gallery_height_mm"]/2
                             - block["B_port_ID_mm"]/2 - block["wall_mm"])
    block_volumes.update(
        ZSF_stud_tip_z_mm=stud_tip_z_mm, radial_connector_bottom_z_mm=connector_bottom_z_mm,
        axial_clearance_to_ZSF_stud_tip_mm=connector_bottom_z_mm - stud_tip_z_mm,
    )
    assert block_volumes["axial_clearance_to_ZSF_stud_tip_mm"] >= 10.
    mass = mass_balance(brep, block_volumes, params)
    fea = fea_summary(screens, ma)
    assert abs(fea["mass_kg"] - mass["finished_cover_kg"]) < 1e-6
    flow = hydraulics(params, cover, ma, block, selected)
    f = fea["new_global"]
    checks = {
        "MA_ligaments_to_modeled_interfaces_at_least_10_mm":
            screens["minimum_mm"] >= INPUTS["ligament_required_mm"],
        "MJT_installed_tool_envelope_verified": False,
        "max_phase_loss_increase_at_most_0p1_bar":
            max(row["increase_bar"] for row in flow["phases"].values()) <= .1,
        "block_volume_at_most_0p17_L": block_volumes["oil_BRep_L"] <= block["extra_oil_limit_L"],
        "modeled_cap_dead_within_exact_TF_limit": selected["cap_dead_L"] <= tf["max_cap_dead_L"],
        "modeled_volume_error_at_most_2_percent": error_pct <= 2,
        "cover_mass_at_most_184p28_kg": mass["finished_cover_kg"] <= 184.28,
        "machine_A_delta_at_most_5_kg": mass["delta_modeled_kg"] <= 5,
        "nominal_static_factor_at_least_1p5": f["static_yield_factor"] >= 1.5,
        "static_stress_margin_exceeds_last_mesh_step":
            fea["static_margin_to_Rp650_div_1p5_MPa"] >
            abs(fea["zones_convergence"]["global"]["static_VM_MPa"][-2] - f["static_VM_MPa"]),
        "fkm_factor_at_least_1": f["fkm_factor"] >= 1.,
        "modeled_regional_peak_change_at_most_5_percent": fea["max_new_zone_peak_change_pct"] <= 5,
    }
    results = {
        "task": "T-2.2j", "round": 2, "status": "STOP", "MA": "8 oblique bores R104 to R165",
        "scope": "Diagnostic volumes and losses to MF B faces; an installed qualification needs MF seat geometry",
        "ma_channels": ma, "ligaments": screens, "dry_pockets": INPUTS["dry_pockets"],
        "volume_BRep_L": brep, "block": block_volumes, "V_cover_L": analyt_L,
        "V_cover_L_method2": brep_L, "volume_error_pct": error_pct, "V_cover_to_MF_seat_L": None,
        "MA_plus_block_BRep_L": brep["oblique_MA_rounded_L"] + block_volumes["oil_BRep_L"],
        "max_block_L_under_TF": tf["max_V_cover_L"] - brep["ZSF_L"] - brep["oblique_MA_rounded_L"],
        "mass": mass, "hydraulics": flow, "tf_limit": tf, "cap_dead_scan": rows,
        "selected_gate": selected, "FEA": fea, "criteria_checks": checks,
    }
    metrics = {
        "task": "T-2.2j", "round": 2, "status": "STOP", "layout": results["MA"],
        "ma_channels": {key: ma[key] for key in ("n", "d_mm", "L_mm")},
        "ligament_min_mm": {name: row["min_with_fillet_and_drift_mm"] for name, row in screens["all"].items()},
        "dp_by_phase_bar_new": {name: row["new_bar"] for name, row in flow["phases"].items()},
        "dp_by_phase_bar_t29b": {name: row["old_bar"] for name, row in flow["phases"].items()},
        "V_MA_block_L": block_volumes["oil_BRep_L"], "V_cover_L": analyt_L, "V_cover_L_method2": brep_L,
        "V_cover_to_MF_seat_L": results["V_cover_to_MF_seat_L"],
        "V_cover_boundary": block_volumes["boundary"], "V_cover_plus_0p8_L": selected["cap_dead_L"],
        "static_factor_Rp650": f["static_yield_factor"], "static_factor_Rp600": f["static_yield_factor_Rp600"],
        "fkm_factor": f["fkm_factor"], "mesh_convergence": fea["zones_convergence"],
        "cover_mass_kg": mass["finished_cover_kg"], "block_mass_kg": mass["block_kg"],
        "machine_A_delta_kg": mass["delta_modeled_kg"], "mass_ledger_delta_kg": mass["ledger_delta_kg"],
        "cycle_gate_s": selected["cycle_s"], "rms_kW": selected["rms_kW"],
        "tf_buffer_ok": selected["tf_buffer_ok"], "cap_dead_scan": rows, "criteria_checks": checks,
    }
    dump_json(HERE / "results.json", results)
    dump_json(ROOT / "metrics.json", metrics)
    design_file(baseline, results)
    report = render(results)
    assert "?" not in report
    (ROOT / "report.md").write_text(report, encoding="utf-8", newline="\n")
    assert before == protected_hashes()
    return results


def main():
    first = run()
    outputs = [HERE / "results.json", PARAMS, HERE / "oblique_volume.geo", HERE / "block_volume.geo",
               ROOT / "metrics.json", ROOT / "report.md", ROOT / "design/main_cylinder_rear.t22j.yaml", GATES]
    hashes = {p.relative_to(ROOT).as_posix(): sha256(p.read_bytes()).hexdigest() for p in outputs}
    second = run()
    assert first == second
    assert hashes == {p.relative_to(ROOT).as_posix(): sha256(p.read_bytes()).hexdigest() for p in outputs}
    assert "?" not in (ROOT / "report.md").read_text(encoding="utf-8")
    replay_path = HERE / "cap_fea/replay.json"
    replay = None
    if replay_path.exists():
        replay = json.loads(replay_path.read_bytes())
        assert replay["mesh_sha256"] == second["FEA"]["mesh_sha256"]
        for name, digest in replay["result_sha256"].items():
            assert sha256(replay_path.with_name(name).read_bytes()).hexdigest() == digest
    for script in HERE.rglob("*.py"):
        compile(script.read_bytes(), str(script), "exec")
    scratch_removed = not any(HERE.glob("screen-*")) and not any(HERE.glob("t22_cap_*"))
    calc_bytes = sum(path.stat().st_size for path in HERE.rglob("*") if path.is_file())
    if scratch_removed:
        assert calc_bytes <= 10_000_000
    check = {
        "task": "T-2.2j", "round": 2, "status": "STOP", "gate_input": PARAMS.relative_to(ROOT).as_posix(),
        "gate_results": second["selected_gate"]["gate_status"],
        "gate_exit_code": second["selected_gate"]["exit_code"],
        "only_semantic_param_change": "cycle_model.oil.cap_dead_L",
        "protected_inputs_unchanged": True,
        "independent_modeled_pressure_volume_error_pct": second["volume_error_pct"],
        "legacy_mass_BRep_agrees_with_t22": True, "finished_cover_BRep_matches_FEA_model_mass": True,
        "results_and_params_byte_identical_after_two_runs": True,
        "output_sha256": hashes, "report_contains_no_question_mark": True,
        "FEA_mesh_seed": 42, "FEA_mesh_sha256": second["FEA"]["mesh_sha256"],
        "FEA_replay": replay,
        "python_sources_compile": True, "scratch_removed": scratch_removed,
        "calc_bytes": calc_bytes,
    }
    dump_json(ROOT / "self_check.json", check)


if __name__ == "__main__":
    main()
