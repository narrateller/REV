"""Reproduce the rear-cover geometry and the T-2.2k assembly stop."""
from copy import deepcopy
from hashlib import sha256
import json
from math import atan, ceil, cos, hypot, pi, sin, tan
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

import yaml
from scipy.optimize import minimize_scalar

from geometry import candidate_geo, measure, polar, screen, with_dry_flutes
from render_report import render_report


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SETUP = yaml.safe_load((HERE / "sources.yaml").read_bytes())
INPUT = SETUP["screen_inputs"]
GMSH = Path("E:/Tools/FreeCAD-1.1/bin/gmsh.exe")
PARAMS = HERE / "params/params.t22k.yaml"
GATES = ROOT / "gates.t22k.json"
GATE_IDS = ("G-PFACE", "G-DOSE", "G-CYCLE")

sys.path.insert(0, str(ROOT / "calc/T-2.9c"))
from cycle_checks import pilot_power_replay
from decompression import screen_unload


def source(name):
    return ROOT / SETUP["references"][name]["path"]


def read_yaml(path):
    return yaml.safe_load(path.read_bytes())


def read_json(path):
    return json.loads(path.read_bytes())


def put_text(path, content):
    path.write_text(content, encoding="utf-8", newline="\n")


def put_json(path, payload):
    put_text(path, json.dumps(payload, ensure_ascii=False, allow_nan=False, indent=2) + "\n")


def geometry(cover, channels, output_path):
    ma = screen(channels, cover, INPUT)
    pressure_geometry = source("cap_geometry").read_text(encoding="utf-8")
    geo = candidate_geo(pressure_geometry, ma, cover["thickness_mm"], INPUT["fillet_mm"])
    put_text(output_path, with_dry_flutes(geo, INPUT["dry_pockets"], cover))
    measured = measure(GMSH, output_path)
    assert measured["MA_EDGE_COUNT"] == 2 * ma["n"] and measured["FINISHED_COUNT"] == 1
    assert measured["FLUTE_EDGE_COUNT"] == INPUT["dry_pockets"]["n"]
    assert measured["FIXED"] > measured["SHARP"] > measured["ROUNDED"] > measured["VOL"]
    radius_mm = cover["through_ZSF_ID_mm"] / 2
    blend_mm = cover["through_ZSF_entry_blend_R_mm"]
    thickness_mm = cover["thickness_mm"]
    # Integrate the squared radius of the two R4 circular profiles.
    end_extra_mm3 = pi * (
        ((radius_mm + blend_mm)**2 - radius_mm**2) * blend_mm
        - 2 * (radius_mm + blend_mm) * pi * blend_mm**2 / 4
        + 2 * blend_mm**3 / 3
    )
    ma.update(
        area_mm2=ma["n"] * pi / 4 * ma["d_mm"]**2,
        ZSF_analytical_L=(pi * radius_mm**2 * thickness_mm + 2 * end_extra_mm3) / 1e6,
        ZSF_BRep_L=measured["ZSF"] / 1e6,
        V_MA_L=(measured["FIXED"] - measured["ROUNDED"]) / 1e6,
        steel_BRep_L=measured["VOL"] / 1e6,
        cover_mass_kg=measured["VOL"] / 1e6 * INPUT["steel_density_kg_L"],
        dry_pockets_removal_kg=(measured["ROUNDED"] - measured["VOL"]) / 1e6 * INPUT["steel_density_kg_L"],
        fixed_without_MA_L=measured["FIXED"] / 1e6,
    )
    assert abs((measured["FIXED"] - measured["SHARP"]) / 1e6 - ma["sharp_volume_L"]) < 1e-9
    ma["cover_only_analytical_L"] = ma["ZSF_analytical_L"] + ma["sharp_volume_L"]
    ma["cover_only_BRep_L"] = ma["ZSF_BRep_L"] + ma["V_MA_L"]
    ma["cover_only_difference_pct"] = (
        100 * abs(ma["cover_only_BRep_L"] - ma["cover_only_analytical_L"]) / ma["cover_only_BRep_L"]
    )
    ma["ligaments"] = ligaments(ma, cover)
    return ma


def end_feature_clearance(row, front_r_mm, rear_r_mm, thickness_mm, bottom_mm, top_mm,
                          *, inner_annulus=False):
    reference_x_mm, reference_y_mm, _ = row["reference_xyz_mm"]
    feature_r_mm = row.get("reference_feature_radius_mm", abs(reference_x_mm))
    if "reference_feature_radius_mm" not in row:
        reference_x_mm = 0.0

    def distances(z_mm):
        x_mm = front_r_mm + (rear_r_mm - front_r_mm) * z_mm / thickness_mm
        reference_z_mm = min(top_mm, max(bottom_mm, z_mm))
        radial_mm = hypot(x_mm - reference_x_mm, reference_y_mm)
        gap_xy_mm = (feature_r_mm - radial_mm if inner_annulus else radial_mm - feature_r_mm)
        return hypot(max(0.0, gap_xy_mm), z_mm - reference_z_mm), x_mm, reference_z_mm

    # Distance to the closed feature, including a possible diagonal approach
    # to its end. Keep all endpoints as minimization candidates.
    nearest = minimize_scalar(lambda z: distances(z)[0], bounds=(0, thickness_mm), method="bounded")
    assert nearest.success
    axis_z_mm = min((0, float(nearest.x), thickness_mm), key=lambda z: distances(z)[0])
    gap_mm, axis_x_mm, reference_z_mm = distances(axis_z_mm)
    row["axis_xyz_mm"] = [axis_x_mm, 0, axis_z_mm]
    row["reference_xyz_mm"][2] = reference_z_mm
    row["clearance_to_axis_mm"] = gap_mm


def ligaments(ma, cover):
    t_mm = cover["thickness_mm"]
    tilt_rad = atan((ma["rear_r_mm"] - ma["front_r_mm"]) / t_mm)
    drift_mm = ma["L_mm"] * INPUT["drill_drift_mm_per_100_mm"] / 100
    projected_drift_mm = drift_mm * ma["L_mm"] / t_mm
    blend_allowance_mm = INPUT["fillet_mm"] / tan((pi / 2 - tilt_rad) / 2)
    mouth_radius_mm = ma["projected_radius_mm"] + projected_drift_mm + blend_allowance_mm
    rows = deepcopy(ma["ligament_screen"])
    f_mm, r_mm = ma["front_r_mm"], ma["rear_r_mm"]
    for tag, z0_mm, z1_mm in (
        ("M36_bearing_patch", t_mm, t_mm),
        ("ZSF_studs", t_mm - cover["ZSF_blind_hole_depth_mm"], t_mm),
        ("MJT_nut_OD60", t_mm, t_mm),
        ("ZSF_body_OD212_projection", t_mm, t_mm),
    ):
        end_feature_clearance(rows[tag], f_mm, r_mm, t_mm, z0_mm, z1_mm)
    end_feature_clearance(rows["barrel_seat_and_seal_envelope"], f_mm, r_mm, t_mm, 0, 0,
                          inner_annulus=True)
    pocket = INPUT["dry_pockets"]
    pocket_inner_r_mm = pocket["center_r_mm"] - pocket["cutter_r_mm"]
    pcd_r_mm = INPUT["M36_PCD_mm"] / 2
    rows["dry_pocket"] = dict(axis_xyz_mm=[r_mm, 0, t_mm],
                              reference_xyz_mm=[pocket_inner_r_mm, 0, t_mm],
                              clearance_to_axis_mm=pocket_inner_r_mm - r_mm)
    rows["PCD_450"] = dict(axis_xyz_mm=[r_mm, 0, t_mm], reference_xyz_mm=[pcd_r_mm, 0, t_mm],
                           clearance_to_axis_mm=pcd_r_mm - r_mm)
    pitch_deg = 360 / ma["n"]
    rows["adjacent_MA"] = dict(axis_xyz_mm=[f_mm, 0, 0], reference_xyz_mm=polar(f_mm, pitch_deg, 0),
                               clearance_to_axis_mm=2 * f_mm * sin(pi / ma["n"]) - mouth_radius_mm)
    for row in rows.values():
        row["nominal_sharp_bore_lower_bound_mm"] = row["clearance_to_axis_mm"] - ma["projected_radius_mm"]
        row["min_with_fillet_and_drift_mm"] = row["clearance_to_axis_mm"] - mouth_radius_mm
    return dict(rows=rows, minimum_mm=min(row["min_with_fillet_and_drift_mm"] for row in rows.values()),
                projected_drift_mm=projected_drift_mm, blend_allowance_mm=blend_allowance_mm,
                max_radius_mm=r_mm + mouth_radius_mm,
                min_port_pad_radius_for_10mm_land_mm=mouth_radius_mm + INPUT["ligament_required_mm"])


def mounting_window(cover, valves):
    inner_r_mm = INPUT["conservative_ZSF_body_R_mm"]
    pad_r_mm = INPUT["nominal_M36_bearing_R_mm"]
    bolt_r_mm = INPUT["M36_PCD_mm"] / 2
    limit_r_mm = cover["OD_mm"] / 2
    bolt_half_pitch_rad = pi / len(cover["M36_angles_from_Gmsh_X_deg"])
    axial_cos = cos(bolt_half_pitch_rad)

    def max_nearest_support_gap_mm(center_r_mm):
        return hypot(center_r_mm - bolt_r_mm * axial_cos, bolt_r_mm * sin(bolt_half_pitch_rad)) - pad_r_mm

    # At a given radius the most favorable azimuth is midway between two M36
    # axes. Intersect the ZSF and nearest-M36 limits on the inner radial branch.
    difference_mm = inner_r_mm - pad_r_mm
    location_r_mm = ((bolt_r_mm**2 - difference_mm**2)
                     / (2 * (bolt_r_mm * axial_cos - difference_mm)))
    clear_r_mm = location_r_mm - inner_r_mm
    assert inner_r_mm < location_r_mm < bolt_r_mm * axial_cos < limit_r_mm
    assert abs(clear_r_mm - max_nearest_support_gap_mm(location_r_mm)) < 1e-10
    assert max_nearest_support_gap_mm(limit_r_mm) < clear_r_mm
    # Up to the crossing ZSF bounds the disk. Beyond the crossing the bolt
    # distance is convex, so its maximum is at the crossing or the cover edge.
    diameter_mm = 2 * clear_r_mm
    fit = {
        tag: {
            "mounting_square_mm": [part["pad_mm"]] * 2,
            "minimum_diameter_shortfall_mm": part["pad_mm"] - diameter_mm,
            "fits_rear_plane": part["pad_mm"] <= diameter_mm,
        }
        for tag, part in valves.items() if "pad_mm" in part
    }
    return {
        "scope": "Плоскость параллельна торцу, проекции ZSF и опор M36 исключены. "
                 "Осевой мост и боковые посадки требуют отдельной 3D-компоновки.",
        "max_inscribed_disk_OD_upper_bound_mm": diameter_mm,
        "best_disk_center_xyz_mm": [location_r_mm, 0, cover["thickness_mm"]],
        "nearest_M36_axis_xyz_mm": polar(bolt_r_mm, 180 / len(cover["M36_angles_from_Gmsh_X_deg"]),
                                        cover["thickness_mm"]),
        "ZSF_body_R_mm": inner_r_mm, "M36_support_R_mm": pad_r_mm, "valves": fit,
        "block_fastening_and_interface_land_verified": False,
    }


def inventory(circuit, interface, prior, ma, density_kg_L):
    elements = circuit["elements"]
    station = read_yaml(source("station"))
    station_rows = {row["id"]: row for row in station["mass_rows"]}
    valves = {}
    for tag in interface["block_integrated"]:
        element = elements[tag]
        part = SETUP["catalogue_parts"][tag]
        assert part["station_row"] in station_rows
        valves[tag] = {
            "series": element["series"],
            "size": element["size"],
            "Q_L_min": element["Q_L_min"],
            "p_rated_bar": element["p_rated_bar"],
            "ports": element["ports"],
            **part,
        }
    assert valves["RVM"]["ports"] == {"P": "MA", "T": "TEM", "Y": "DR"}
    valves["RVM"]["catalogue_candidate"] = SETUP["rvm_candidate"]
    known_catalogue_kg = sum(part["mass_kg"] for part in valves.values() if part["mass_kg"] is not None)
    reserve_row = "T29C-Торцевой блок MA"
    reserve_kg = station_rows[reserve_row]["mass_kg"]
    legacy_ma_L = prior["volume_BRep_L"]["legacy_MA_L"]
    cover_delta_kg = ma["cover_mass_kg"] - prior["mass"]["reference_cover_kg"]
    oil_delta_kg = density_kg_L * (ma["V_MA_L"] - legacy_ma_L)
    ledger = {
        "cover_delta_kg": cover_delta_kg,
        "oil_in_cover_delta_kg_against_T22_geometry": oil_delta_kg,
        "TF_oil_delta_kg_diagnostic": 0.0,
        "catalogue_valve_and_sensor_subtotal_kg": known_catalogue_kg,
        "catalogue_valves_transfer_delta_kg": 0.0,
        "remove_station_MA_body_allowance_kg": -reserve_kg,
        "new_block_steel_and_attachments_kg": None,
        "new_block_pressure_and_return_oil_kg": None,
        "machine_A_delta_kg": None,
        "upper_new_block_hardware_plus_oil_kg_at_delta_limit": (
            INPUT["machine_delta_limit_kg"] + reserve_kg - cover_delta_kg - oil_delta_kg
        ),
        "mass_scope": "Резерв T29C относится к блоку сверх клапанов. Остаток бюджета условен до "
                      "сверки старых коллекторов и полостей T16-08, T16-19. Секции клапанов "
                      "переносятся из существующих строк.",
    }
    return valves, ledger


def write_params(path, original, baseline, cap_dead_L, oil_L, scope):
    contents, count = re.subn(r"(?m)^(    cap_dead_L: )[^\r\n]*",
                             lambda m: f"{m[1]}{cap_dead_L!r}  # {scope}", original)
    assert count == 1
    expected = deepcopy(baseline)
    expected["cycle_model"]["oil"]["cap_dead_L"] = cap_dead_L
    old_oil_L = baseline["cycle_model"]["tank"]["oil_L"]
    assert oil_L >= old_oil_L
    if oil_L > old_oil_L:
        contents, count = re.subn(r"(?m)^(    oil_L: )[^\r\n]*", lambda m: f"{m[1]}{oil_L!r}", contents)
        assert count == 1
        expected["cycle_model"]["tank"]["oil_L"] = oil_L
    put_text(path, contents)
    assert read_yaml(path) == expected


def run_gate(params, output):
    command = [sys.executable, "-B", "ops/gates/calc_gates.py", "--params", str(params.relative_to(ROOT)),
               "--criteria", str(source("criteria").relative_to(ROOT)), "--out", str(output)]
    process = subprocess.run(command, cwd=ROOT, capture_output=True, timeout=180)
    if process.returncode not in (0, 1):
        raise RuntimeError((process.stdout + process.stderr).decode(errors="replace"))
    gates = read_json(output)["gates"]
    assert tuple(gate["id"] for gate in gates) == GATE_IDS
    assert all(gate["status"] in {"PASS", "FAIL"} for gate in gates)
    cycle = gates[-1]
    detail = cycle["details"]
    summary = {
        "gate_status": {gate["id"]: gate["status"] for gate in gates},
        "exit_code": process.returncode,
        "cycle_s": cycle["value"],
        "rms_kW": detail["rms_power_kW"],
        "TF_required_oil_L": detail["fill"]["buffer_min_L"],
        "failed_cycle_checks": [name for name, value in detail["checks"].items() if not value],
    }
    return summary, detail


def cycle_cases(ma, interface, circuit, scratch):
    original = source("cycle").read_text(encoding="utf-8")
    baseline = read_yaml(source("cycle"))
    cfg = baseline["cycle_model"]
    cylinder = baseline["main_cylinder"]
    cap_swept_L = pi / 4 * cylinder["bore_mm"]**2 * cylinder["stroke_mm"] / 1e6
    rod_displaced_L = pi / 4 * cfg["mechanics"]["main_rod_mm"]**2 * cylinder["stroke_mm"] / 1e6
    base_oil_L = cfg["tank"]["oil_L"]
    base_dead_L = cfg["oil"]["cap_dead_L"]
    pilot_basis = read_json(source("ma_interface"))["pilot_replay"]
    pilot_shift_cm3 = pilot_basis["additional_shift_L"] * 1000
    pilot_leak_L_min = pilot_basis["extra_leak_L_min_at_100_bar"]
    unload_basis = read_yaml(source("unload_sources"))["engineering_screen"]
    guard_bar = read_yaml(source("interlocks"))["gate_cap_pressure"]["true_pressure_max_bar"]
    force_N = float(read_yaml(source("criteria"))["criteria"]["C-PFACE-01"]["nominal_force_min_N"])
    _, baseline_gate = run_gate(source("cycle"), scratch / "gate_baseline.json")
    reference_unload = screen_unload(baseline, baseline_gate, circuit, unload_basis, guard_bar, force_N)
    published = read_json(source("ma_interface"))["ejection_check"]
    replay = reference_unload["T29c_replay"]
    assert abs(replay["flow_time_to_eject_proof_s"] - published["time_to_proof_s"]) <= 1e-6
    assert abs(replay["pressure_at_unload_end_bar"] - published["p_cap_at_unload_end_bar"]) <= 1e-6
    cases = {}
    for name, block_oil_L in (
        ("cover_only", 0.0),
        ("MA_plus_block_target", interface["cover_and_block_target_L"] - ma["V_MA_L"]),
        ("block_0p5L", 0.5),
    ):
        assert block_oil_L >= 0
        cap_dead_L = base_dead_L + ma["cover_only_BRep_L"] + block_oil_L
        required_L = 1.5 * (cap_swept_L + cap_dead_L) + rod_displaced_L
        oil_L = max(base_oil_L, ceil(required_L * 1000) / 1000)
        if name == "cover_only":
            params_path, output_path = PARAMS, GATES
            scope = "T-2.2k STOP, нижняя оценка по телу крышки без блока MA"
        else:
            params_path, output_path = scratch / "params_target.yaml", scratch / "gate_target.json"
            scope = f"T-2.2k, объём блока {block_oil_L:.6f} л для анализа чувствительности"
        write_params(params_path, original, baseline, cap_dead_L, oil_L, scope)
        summary, details = run_gate(params_path, output_path)
        params = read_yaml(params_path)
        unload = screen_unload(params, details, circuit, unload_basis, guard_bar, force_N)
        assert abs(required_L - summary["TF_required_oil_L"]) < 1e-9
        if name == "cover_only":
            pilot = pilot_power_replay(params, details, pilot_shift_cm3, pilot_leak_L_min)
        else:
            pilot = None
        cases[name] = {
            **summary, "V_block_sensitivity_L": block_oil_L, "cap_dead_L": cap_dead_L,
            "tank_oil_L": oil_L, "oil_delta_kg": (oil_L - base_oil_L) * cfg["oil"]["density_kg_m3"] / 1000,
            "TF_gross_L": cfg["tank"]["gross_L"], "TF_gas_at_max_oil_level_L": cfg["tank"]["gross_L"] - oil_L,
            "TF_oil_margin_L": oil_L - required_L,
            "task_cycle_time_ok": summary["cycle_s"] <= INPUT["cycle_limit_s"],
            "task_gate_rms_ok": summary["rms_kW"] <= INPUT["rms_limit_kW"],
            "T29c_ZSF_pilot_replay_rms_kW": pilot["rms_kW"] if pilot else None,
            "unload": unload,
        }
    return cases, reference_unload


def fea_reference(prior_design, ma):
    prior = prior_design["cover"]["strength"]
    files = sorted((HERE / "cap_fea").glob("oblique_fluted_*.json"))
    expected_dir = ROOT / "calc/T-2.2j/cap_fea"
    assert len(files) == 3
    for path in files:
        assert path.read_bytes() == (expected_dir / path.name).read_bytes()
    rows = [read_json(path)["regions"]["global"] for path in files]
    assert all(abs(row["static_VM_MPa"] - value) <= 1e-6
               for row, value in zip(rows, prior["zones_convergence"]["global"]["static_VM_MPa"], strict=True))
    inner_mm = ma["d_mm"] / 2
    outer_mm = inner_mm + ma["ligaments"]["minimum_mm"]
    hoop_MPa = 31.5 * (outer_mm**2 + inner_mm**2) / (outer_mm**2 - inner_mm**2)
    # Closed-end Lamé at the bore: hoop, radial and axial principal stresses.
    axial_MPa = 31.5 * inner_mm**2 / (outer_mm**2 - inner_mm**2)
    radial_MPa = -31.5
    vm_MPa = (((hoop_MPa - radial_MPa)**2 + (radial_MPa - axial_MPa)**2
               + (axial_MPa - hoop_MPa)**2) / 2)**0.5
    return {
        "scope": "Архив T-2.2j. Крепёж и реальные нагрузки блока MA отсутствуют.",
        "peak_VM_MPa_mesh_sequence": [row["static_VM_MPa"] for row in rows],
        "peak_xyz_mm": rows[-1]["static_xyz_mm"],
        "static_factor_Rp650": 650 / rows[-1]["static_VM_MPa"],
        "static_factor_Rp600": 600 / rows[-1]["static_VM_MPa"],
        "fkm_factor": rows[-1]["fkm_factor"],
        "fkm_xyz_mm": rows[-1]["fkm_xyz_mm"],
        "peak_last_change_pct": prior["peak_last_change_pct"],
        "max_new_zone_peak_change_pct": prior["max_new_zone_peak_change_pct"],
        "archived_M36_preload_each_N": 4704314.921670358 / 16,
        "archived_M27_preload_each_N": read_json(files[-1])["modelled_valve_preload_each_N"],
        "static_limit_margin_MPa": 650 / 1.5 - rows[-1]["static_VM_MPa"],
        "lame_bore_hoop_MPa": hoop_MPa,
        "lame_bore_VM_MPa": vm_MPa,
        "kirsch_Kt3_screen_VM_MPa": 3 * vm_MPa,
        "t22k_with_block_calculated": False,
    }


def evaluate():
    prior = read_json(ROOT / "calc/T-2.2j/results.json")
    prior_design = read_yaml(source("prior_geometry"))
    cover = read_yaml(source("cover"))["cover"]
    circuit = read_yaml(source("circuit"))
    interface = read_json(source("ma_interface"))["ma_interface"]
    assert interface["design_flow_L_min"] == 731
    density_kg_L = read_yaml(source("cycle"))["cycle_model"]["oil"]["density_kg_m3"] / 1000
    with TemporaryDirectory(prefix="screen-", dir=HERE) as scratch_dir:
        scratch = Path(scratch_dir)
        ma = geometry(cover, INPUT["ma_channels"], HERE / "oblique_volume.geo")
        ma28 = geometry(cover, {**INPUT["ma_channels"], "d_mm": 28}, scratch / "diameter_28.geo")
        valves, mass = inventory(circuit, interface, prior, ma, density_kg_L)
        window = mounting_window(cover, valves)
        cycles, reference_unload = cycle_cases(ma, interface, circuit, scratch)
    assert ma["ligaments"]["minimum_mm"] >= INPUT["ligament_required_mm"]
    assert ma["ligaments"]["max_radius_mm"] < INPUT["M36_PCD_mm"] / 2
    assert ma["cover_mass_kg"] <= INPUT["cover_mass_limit_kg"] < ma28["cover_mass_kg"]
    assert abs(ma["cover_mass_kg"] - prior["mass"]["finished_cover_kg"]) < 1e-6
    assert ma["area_mm2"] >= 3466 and ma["cover_only_difference_pct"] <= 2
    assert reference_unload["T29c_replay"]["eject_proof_pass"]
    assert all(not case["unload"]["OR8_only_released_start"]["guard_pass"] for case in cycles.values())
    cover_case = cycles["cover_only"]
    unload_bound = cover_case["unload"]["OR8_only_released_start"]
    axial_min_MA_L = interface["minimum_total_area_mm2"] * cover["thickness_mm"] / 1e6
    MA_and_block_budget_L = (unload_bound["cap_dead_upper_bound_L"]
                             - cover_case["cap_dead_L"] + ma["V_MA_L"])
    assert MA_and_block_budget_L < axial_min_MA_L
    return {
        "status": "STOP",
        "stop_condition": "Штатная ветвь MD/OR8 не достигает порога pA ≤ 3 бар в окне unload даже без объёма и потерь блока.",
        "geometry_scope": "Крышка T-2.2j круг 2. Окончательная привалка и крепление блока не определены.",
        "ma_channels": ma,
        "alternative_d28": ma28,
        "reference_ma_interface": interface,
        "mounting_window": window,
        "block_valves": valves,
        "compact_valve_screen": SETUP["compact_valve_screen"],
        "block_mass_kg": None, "V_block_L": None, "V_cover_L": None, "V_cover_L_method2": None,
        "mass_ledger": mass,
        "cycle_cases": cycles,
        "reference_unload_T29c": reference_unload,
        "unload_vs_cover_geometry": {
            "max_MA_and_block_L_with_released_start_OR8_only": MA_and_block_budget_L,
            "min_MA_L_at_required_area_in_all_axial_sections": axial_min_MA_L,
            "nominal_gate_margin_s": INPUT["cycle_limit_s"] - cover_case["cycle_s"],
            "earliest_guard_wait_past_unload_s": unload_bound["wait_past_unload_s"],
        },
        "fea_reference": fea_reference(prior_design, ma),
    }


def write_deliverables(results):
    ma, case = results["ma_channels"], results["cycle_cases"]["cover_only"]
    put_json(HERE / "results.json", results)
    put_json(ROOT / "metrics.json", {
        "status": results["status"],
        "stop_condition": results["stop_condition"],
        "ma_channels": ma["n"], "ma_channel_diameter_mm": ma["d_mm"], "ma_area_mm2": ma["area_mm2"],
        "ligament_min_mm": ma["ligaments"]["minimum_mm"], "block_valves": list(results["block_valves"]),
        "block_mass_kg": None, "block_envelope_mm": None, "V_MA_L": ma["V_MA_L"], "V_block_L": None, "V_cover_L": None,
        "V_cover_L_method2": None, "V_cover_only_analytical_L": ma["cover_only_analytical_L"],
        "V_cover_only_BRep_L": ma["cover_only_BRep_L"], "cover_mass_kg": ma["cover_mass_kg"],
        "static_factor_Rp650": None, "static_factor_Rp600": None, "fkm_factor": None, "mesh_convergence": None,
        "reference_FEA": results["fea_reference"], "machine_A_delta_kg": None,
        "cycle_scope": "Крышка без блока MA, диагностическая нижняя граница cap_dead_L",
        "tank_oil_L": case["tank_oil_L"], "cap_dead_L": case["cap_dead_L"],
        "cycle_gate_s": case["cycle_s"], "rms_kW": case["rms_kW"],
        "unload_diagnostic_cover_only": case["unload"],
        "unload_vs_cover_geometry": results["unload_vs_cover_geometry"],
        "T29c_ZSF_pilot_replay_rms_kW": case["T29c_ZSF_pilot_replay_rms_kW"],
    })
    baseline = read_yaml(source("cover"))
    cover = baseline["cover"]
    cover_file = {
        "task": "T-2.2k", "status": "STOP", "accepted_for_CAD": False,
        "stop_condition": results["stop_condition"],
        "design_basis": ["D-GK-08", "D-GK-25", "D-GK-26", "D-GK-29", "D-OP-25", "D-OP-26", "D-OP-27"],
        "cover": {
            **{key: cover[key] for key in ("OD_mm", "thickness_mm", "material", "material_requirements",
                                          "through_ZSF_ID_mm", "through_ZSF_entry_blend_R_mm",
                                          "M36_angles_from_Gmsh_X_deg", "ZSF_blind_tap_count",
                                          "ZSF_blind_hole_depth_mm", "ZSF_recess_depth_mm",
                                          "ZSF_recess_diameter_at_surface_mm")},
            "M36_PCD_mm": INPUT["M36_PCD_mm"], "M36_diameter_mm": 36, "M36_clearance_hole_mm": 39,
            "MA": ma, "dry_pockets": INPUT["dry_pockets"], "mass_kg": ma["cover_mass_kg"],
            "strength_reference_only": results["fea_reference"],
        },
        "ZSF": {"baseline": "design/main_cylinder_rear.t22.yaml#ZSF",
                "service_fasteners": "D-GK-08, 8 × M27 с гайками MJT Ø60", "return": "T-2.9c, CYM.A → ZSF → TF"},
        "MA_block": {
            "status": "STOP_UNLOAD", "mounting_window_round_1": results["mounting_window"],
            "valves": results["block_valves"], "connections": results["reference_ma_interface"]["block_connections"],
            "compact_valve_screen": results["compact_valve_screen"],
            "block_oil_L": None, "block_mass_kg": None, "block_envelope_mm": None,
        },
        "cycle_diagnostic": case,
    }
    put_text(ROOT / "design/main_cylinder_rear.t22k.yaml",
             yaml.safe_dump(cover_file, allow_unicode=True, sort_keys=False, width=103))
    put_text(ROOT / "report.md", render_report(results))


def main():
    first = evaluate()
    write_deliverables(first)
    artifacts = (HERE / "results.json", PARAMS, GATES)
    checksums = {path.relative_to(ROOT).as_posix(): sha256(path.read_bytes()).hexdigest() for path in artifacts}
    second = evaluate()
    write_deliverables(second)
    assert all(sha256(path.read_bytes()).hexdigest() == checksums[path.relative_to(ROOT).as_posix()]
               for path in artifacts)
    case = second["cycle_cases"]["cover_only"]
    put_json(ROOT / "self_check.json", {
        "task": "T-2.2k", "status": "STOP",
        "double_run_byte_equal": True, "sha256": checksums,
        "diagnostic_gate_command": f"{sys.executable} -B ops/gates/calc_gates.py --params "
                                   "calc/T-2.2k/params/params.t22k.yaml --criteria "
                                   "ops/criteria/design_criteria.yaml --out gates.t22k.json",
        "gates_scope": "Крышка без блока MA. Диагностика нижней границы cap_dead_L.",
        "gates": case["gate_status"], "gate_exit_code": case["exit_code"],
        "allowed_parameter_differences": ["cycle_model.oil.cap_dead_L"],
        "diagnostic_params_diff_verified": True,
        "Gmsh_OCC_rebuilt_twice": True, "sharp_channel_volume_check": "PASS",
        "FEA_reference_files_equal_to_T22j": True, "FEA_reference_global_values_tol_1e_6": "PASS",
        "T29c_decompression_reference_reproduced_tol_1e_6": "PASS",
        "T22k_cover_only_unload_interlock": "FAIL",
        "T22k_cover_only_OR8_only_bound": "FAIL",
        "T22k_unload_volume_vs_minimum_axial_MA": "FAIL",
        "FEA_T22k_with_block": "NOT_RUN_STOP_UNLOAD",
        "installed_block_validation": "NOT_RUN_STOP_UNLOAD",
    })


if __name__ == "__main__":
    main()
