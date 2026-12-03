"""Reproduce T-1.8 estimates and run the unmodified G-CYCLE on research copies."""

from copy import deepcopy
from hashlib import sha256
from math import ceil, exp, expm1, fsum, pi, prod, sqrt
from pathlib import Path
import json
import re
from statistics import median
import subprocess
import sys

from pypdf import PdfReader
import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CONFIG = yaml.safe_load((HERE / "sources.yaml").read_bytes())
FILES = CONFIG["inputs"]
SCREEN = CONFIG["screens"]
STEEL = SCREEN["steel_density_kg_mm3"]
OIL = SCREEN["oil_density_kg_L"]


def read(path):
    return yaml.safe_load((ROOT / path).read_bytes())


def area_mm2(diameter_mm):
    return pi * diameter_mm**2 / 4


def write_json(path, obj):
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=True,
                              allow_nan=False) + "\n", encoding="utf-8")


def station_tree(station):
    group_ids = {
        "main_motor": {"T25-M1"},
        "pumps_and_pilot_drive": {"T25-P1", "T16-20", "T29B-PC", "T29B-MPC", "T29B-PC-VFD"},
        "cartridges_2WRCE": {"T16-07"},
        "fill_NG100": {"T16-10"},
        "regen_NG25_pilots_NG6": {"T26-regen_valves", "T26-regen_pilots",
                                  "T26-regen_housings", "T29C-XZV"},
        "accumulators_AX_LP": {"T25-AX", "T25B-LP", "T25B-LP_fit"},
        "main_tank_and_oil": {"T16-02", "T16-03"},
        "feed_tank_TF": {"T25-TF_dry", "T25-TF_oil", "T16-15", "T16-18"},
        "module_frame_and_mounts": {"T16-06"},
    }
    rows = {}
    for row in station["mass_rows"]:
        tag = row["id"]
        group = next((key for key, ids in group_ids.items() if tag in ids), None)
        if group is None:
            if tag.startswith("T29G-"):
                group = "decompression_tank_and_lines"
            elif tag.startswith("T25B-"):
                group = "cooling_water_and_air_interfaces"
            else:
                group = "other_valves_lines_controls_and_allowances"
        rows.setdefault(group, []).append(row)
    return {key: {"mass_kg": fsum(row["mass_kg"] for row in items), "rows": items}
            for key, items in rows.items()}


def mass_tree(station_data, cylinder_data, chamber_data, hydraulics, frame):
    station = station_tree(station_data)
    station_kg = fsum(row["mass_kg"] for row in station.values())
    circuit = read(FILES["circuit"])["elements"]
    package_kg = read(FILES["hydraulics_sources"])["catalogs"]["WRC"]["mass_kg"]
    wrc_by_ng = {}
    for name, valve in circuit.items():
        series = valve.get("series", "")
        if "2WRCE" in series and valve.get("size", "").startswith("NG"):
            ng = int(valve["size"][2:])
            group = wrc_by_ng.setdefault(ng, {})
            group[name] = package_kg[ng] + valve.get("catalogue_mass_extra_kg", 0)
    wrc_group = station["cartridges_2WRCE"]
    wrc_group["by_ng"] = {ng: dict(count=len(parts), parts_kg=parts, mass_kg=fsum(parts.values()))
                          for ng, parts in wrc_by_ng.items()}
    assert abs(fsum(group["mass_kg"] for group in wrc_group["by_ng"].values()) - wrc_group["mass_kg"]) < 1e-6
    station_base = read(FILES["station_t29c"])
    base_mass_kg = station_base["mass_kg"]
    reference = station_data["mass_reconciliation_t29c"]["machine_A_variants"]
    breaks = station_data["mass_reconciliation_t25c"]["machine_A_variants"]
    chamber_mass = read(chamber_data["analysis_data"])["variants"]["nose_x225"]["mass"]
    base_cyl = cylinder_data["cylinders"]
    upstream = hydraulics["mass"]["machine_rows"]
    upstream_kg = {row["node"]: row["round2_kg"] for row in upstream}
    d1_kg = frame["mass_budget"]["nominal_kg"]
    narrative = (ROOT / FILES["d1"]).read_text(encoding="utf-8")
    summary = re.search(r"Бюджет .*?\*\*Итого", narrative, flags=re.S)[0]
    rounded_summary_kg = fsum(int(x) for x in re.findall(r"(?: |≈)(\d+)(?=;|\.)", summary))
    t17c_path = frame["mass_budget"]["baseline_source"].split(" / ")[0]
    t17c = read(t17c_path)["mass"]
    delta_c = {row["item"]: row["delta_kg"] for row in t17c["delta_rows"]}
    delta_d = {row["item"]: row["delta_kg"] for row in frame["mass_budget"]["delta_rows"]}
    frame_d1_kg = next(r["mass_kg"] for r in t17c["baseline_rows"] if r["node"] == "Силовая рама")
    frame_d1_kg += fsum(delta_c[name] for name in ("Упоры зоны падения", "Четыре колонны Ø70",
                                                  "Прежняя вставка", "Отливка, карман"))
    frame_d1_kg += delta_d["Оконная плита и рёбра"] + delta_d["Четыре гладких участка колонн Ø70"]
    slide_d1_kg = base_cyl[2]["filled_mass_each_kg"] + upstream_kg["Плита шибера"]
    slide_d1_kg += fsum(delta_c[name] for name in ("Новая вставка", "Оконный шибер, дельта",
                                                  "Вставные направляющие R20"))
    slide_d1_kg += delta_d["Прижимы и упоры сменной кассеты"]
    fittings_kg = delta_c["Сервисный выход, крепёж, датчики"]
    fittings_kg += delta_d["Увеличенные порты, линия ГА НД к A, демпфирование, датчик хвоста"]
    t22 = read(FILES["rear_cover"])["mass"]
    rear_kg = t22["A_delta_kg"] + t22["B_delta_kg"]
    drive_delta_kg = read(FILES["t25_results"])["station_mass"]["reference_mass_checks"]["A4VSO_package_delta_vs_T16_kg"]
    assert abs(d1_kg + drive_delta_kg + rear_kg - t22["nominal_machine_AB_kg"]) < 0.2

    def node(mass_kg, driver, source):
        return dict(mass_kg=mass_kg, driver=driver, source=source)

    result = {}
    for label, source in chamber_mass.items():
        inherited = {r["part"]: r["mass_kg"] for r in source["fixed_machine_rows"]}
        nodes = {
            "station": node(station_kg, "Q, pressure, thermal duty; separate TF and pilots", FILES["station"]),
            "frame": node(frame_d1_kg + inherited["columns"], "315 bar proof, fatigue, span",
                          FILES["d1"] + " §2 + T-2.2i columns"),
            "main_cylinder": node(base_cyl[0]["filled_mass_each_kg"] + inherited["main_cylinder_filled"] + rear_kg,
                                  "bore and installed stroke 396 mm", FILES["cylinders"] + " + T-2.2 + T-2.2i"),
            "rapid_cylinders_pair": node(2 * base_cyl[1]["filled_mass_each_kg"]
                                         + inherited["rapid_cylinders_filled"],
                                         "fast-fill stroke and flow", FILES["cylinders"] + " + T-2.2i"),
            "prepress_cylinder": node(upstream_kg["ГЦ подпрессовки с маслом"], "vertical force and stroke",
                                      FILES["hydraulics_results"]),
            "slide_gate": node(slide_d1_kg, "54 mm plate, cassette, actuator, clearance", FILES["d1"] + " §2"),
            "service_parts": node(fittings_kg, "discharge, sensors, fittings, damping", t17c_path + " + frame.t17d"),
            "chamber_shoe_lock": node(
                fsum(r["mass_kg"] for r in source["reference_chamber_rows"] + source["delta_rows"]),
                "lateral pressure, roof 90 mm, nose locking and thrust transfer", chamber_data["analysis_data"]),
            "crosshead_punch": node(upstream_kg["Траверса с пуансоном"], "axial load, crosshead guides",
                                    FILES["hydraulics_results"]),
            "hopper_infeed": node(upstream_kg["Подача и бункер"], "bulk feed volume and throughput",
                                  FILES["hydraulics_results"]),
            "guards": node(upstream_kg["Ограждения"], "guarded envelope", FILES["hydraulics_results"]),
            "electrical": node(upstream_kg["Электрика"], "cabinet, controls, wiring", FILES["hydraulics_results"]),
            "H2_allowance": node(inherited["H2_max"], "inherited engineering allowance", chamber_data["analysis_data"]),
        }
        outside_kg = breaks[label]["outside_station_kg"]
        calculated_kg = fsum(row["mass_kg"] for row in nodes.values())
        expected_kg = outside_kg + station_kg
        result[label] = dict(
            nodes=nodes, mass_kg=calculated_kg, reference_t29g_kg=expected_kg,
            reference_t29c_kg=reference[label]["t29c_kg"],
            residual_kg=expected_kg - calculated_kg,
            error_pct=100 * (calculated_kg / expected_kg - 1),
            baseline_inherited_vs_d1_kg=inherited["baseline"] - d1_kg,
        )
        assert abs(outside_kg + base_mass_kg - reference[label]["t29c_kg"]) < 1e-6
        assert abs(expected_kg - calculated_kg) < 0.1
        assert abs(100 * ((calculated_kg - station_kg + base_mass_kg) / reference[label]["t29c_kg"] - 1)) < 1
    return dict(station=station, station_kg=station_kg, station_t29c_kg=base_mass_kg,
                variants=result, d1_rounded_summary_kg=rounded_summary_kg, d1_ledger_kg=d1_kg,
                d1_summary_error_kg=rounded_summary_kg - d1_kg, mass_range_kg=sorted([min(r["reference_t29g_kg"] for r in result.values()),
                                                       max(r["reference_t29g_kg"] for r in result.values())]))


def passport_metrics():
    checked = {}
    for label, source in CONFIG["passports"].items():
        path = ROOT / source["pdf"]
        reader = PdfReader(path)
        pages = [page.extract_text() or "" for page in reader.pages]
        checked[label] = dict(pages=len(pages), extracted_pages=sum(bool(p.strip()) for p in pages))
        text = " ".join(" ".join(pages).split())
        if label == "BP500":
            assert all(mark in text for mark in ("3050 kg", "three cylinders", "two hydraulic pumps",
                                                  "300 bar", "30 kW", "2601", "600 units", "1700 kg/cm 2"))
            checked[label]["accumulator_mentions"] = re.findall(r"\baccumul\w*", text, flags=re.I)
        elif label == "Prodeco E55":
            assert all(mark in text for mark in ("E55 Kg 600", "150 bar", "7.5 HP", "D120, d.95"))
        elif label == "Weima TH200":
            assert all(mark in text for mark in ("500 kg", "5,5 kW", "30 - 50 kg/h"))

    bp, e55, th = (CONFIG["passports"][key] for key in ("BP500", "Prodeco E55", "Weima TH200"))
    face_MPa = bp["face_kgf_cm2"] * 9.80665 / 100
    force_N = face_MPa * prod(bp["section_mm"])
    capacity_kg_h = bp["briquettes_h"] * bp["briquette_kg"]
    e55_force_ideal_N = area_mm2(e55["main_piston_mm"]) * e55["pressure_max_bar"] / 10
    return dict(
        pdf_checks=checked,
        BP500=dict(force_N=force_N, face_MPa=face_MPa, capacity_kg_h=capacity_kg_h,
                   cycle_s=3600 / bp["briquettes_h"], kg_per_MN=bp["mass_kg"] * 1e6 / force_N,
                   kg_per_kW=bp["mass_kg"] / bp["motor_kW"],
                   kg_per_kg_h=bp["mass_kg"] / capacity_kg_h),
        Prodeco_E55=dict(ideal_force_at_pressure_limit_N=e55_force_ideal_N,
                          kg_per_MN_at_ideal_pressure_limit=e55["mass_kg"] * 1e6 / e55_force_ideal_N,
                          kg_per_kW_range=sorted(e55["mass_kg"] / (e55["motor_hp"] * kW_per_hp)
                                                 for kW_per_hp in (0.73549875, 0.745699872)),
                          kg_per_kg_h=None),
        Weima_TH200=dict(kg_per_MN=None, kg_per_kW=th["mass_kg"] / th["motor_kW"],
                         kg_per_kg_h_range=[th["mass_kg"] / q for q in reversed(th["throughput_kg_h"])]),
    )


def bp500_bounds(passports, frame, casts, station, limits):
    cfg = SCREEN["bp500"]
    bp = CONFIG["passports"]["BP500"]
    p_stat_MPa = limits["C-HYD-01"]["max_relief_bar"] / 10
    p_fat_MPa = bp["pressure_max_bar"] / 10
    static_factor = limits["C-STR-01"]["min_safety_factor_yield"]
    cycles = float(limits["C-FAT-01"]["min_cycles"])
    force_N = passports["BP500"]["force_N"]
    piston_mm2 = force_N / (cfg["main_eta"] * p_fat_MPa)
    radius_mm = sqrt(piston_mm2 / pi)
    gross_stat_N, gross_fat_N = piston_mm2 * p_stat_MPa, piston_mm2 * p_fat_MPa
    frame_data = frame["columns"]
    count = frame_data["quantity"]
    span_mm = frame_data["square_pitch_mm"]
    phi = max(frame_data["per_end_load_fraction"].values())
    tie_allow_MPa = 0.5 * 63 * (2e6 / cycles)**(1 / 3)
    tie_static_N = frame_data["preload_N_per_end"] * (1 + frame_data["preload_scatter_fraction"])
    tie_static_N += phi * gross_stat_N / count
    tie_mm2 = max(tie_static_N / (cfg["steel_Rp02_MPa"] / static_factor),
                  phi * gross_fat_N / (2 * count * tie_allow_MPa))
    beam_b_mm = cfg["traverse_width_mm"]
    rp_MPa = frame["traverses"]["cylinder"]["yield_min_MPa"]
    # Infer the nominal T-1.7 fatigue range from the governing net-section check.
    fatigue_range_MPa = casts["nominal_cylinder_net_cyclic_MPa"] * casts["fatigue_factors"]["cylinder_body"]
    h_frame_mm = sqrt(max(6 * gross_stat_N * span_mm / 4 / (beam_b_mm * rp_MPa / static_factor),
                          6 * gross_fat_N * span_mm / 4 / (beam_b_mm * fatigue_range_MPa)))
    frame_kg = STEEL * (count * tie_mm2 * cfg["frame_tie_length_mm"]
                        + 2 * beam_b_mm * span_mm * h_frame_mm)

    # Lamé, closed ends: VM at the bore = sqrt(3)*p*Ro²/(Ro²-Ri²).
    # Fatigue is a zero-to-peak stress range screened at the same allowable as the casting.
    shell_r_mm = radius_mm / sqrt(1 - max(sqrt(3) * p_stat_MPa * static_factor / rp_MPa,
                                         sqrt(3) * p_fat_MPa / fatigue_range_MPa))
    cap_t_mm = radius_mm * sqrt(cfg["cap_support_factor"] *
                                max(p_stat_MPa * static_factor / rp_MPa, p_fat_MPa / fatigue_range_MPa))
    stroke_mm = cfg["main_min_stroke_mm"]
    rod_mm2 = max(gross_stat_N * static_factor / cfg["steel_Rp02_MPa"],
                  gross_fat_N / fatigue_range_MPa)
    rod_buckling_N = pi**2 * 210000 * rod_mm2**2 / (4 * pi * (2 * stroke_mm)**2)
    assert rod_buckling_N > static_factor * gross_stat_N
    main_kg = STEEL * (pi * (shell_r_mm**2 - radius_mm**2) * stroke_mm
                       + 2 * pi * shell_r_mm**2 * cap_t_mm + rod_mm2 * stroke_mm)
    main_kg += (piston_mm2 * stroke_mm / 1e6) * OIL + cfg["main_cylinder_parts_allowance_kg"]
    pressure_wall_MPa = 0.45 * gross_fat_N / prod(bp["section_mm"])
    wall_span_mm = cfg["chamber_wall_support_mm"]
    wall_t_mm = wall_span_mm * sqrt(0.75 * pressure_wall_MPa / fatigue_range_MPa)
    roof_length_mm = SCREEN["friction"]["max_loaded_length_mm"]
    chamber_kg = STEEL * 2 * sum(bp["section_mm"]) * roof_length_mm * wall_t_mm

    rows = {r["id"]: r["mass_kg"] for r in station["mass_rows"]}
    # Bare, no separate station frame: the passport specifies a shared frame.
    tank_dims_mm = (900 * (260 / 252)**(1 / 3), 700 * (260 / 252)**(1 / 3),
                    400 * (260 / 252)**(1 / 3))
    a_mm, b_mm, c_mm = tank_dims_mm
    tank_kg = 2 * (a_mm * b_mm + a_mm * c_mm + b_mm * c_mm) * 4 * STEEL + 15
    station_nodes = dict(tank=tank_kg, oil=190 / 252 * bp["hydraulic_tank_L"] * OIL,
                         motor=cfg["motor_proxy_kg"], pumps=rows["T29B-PC"] + rows["T25-P1"] * 70 / 270,
                         valves_filtration=3 * rows["T16-16"] + rows["T16-09"],
                         cooler=rows["T25B-HX"] + rows["T25B-HX_mount"], separate_frame=0)
    lower = dict(station=fsum(station_nodes.values()), frame=frame_kg, main_cylinder=main_kg,
                 chamber=chamber_kg, gate_and_prepress=24.63 + 101.34,
                 feed_guards_electrical=cfg["ancillary_kg"])
    # Each residual spends the whole unassigned mass on one node.
    unassigned_kg = bp["mass_kg"] - fsum(lower.values())
    assert unassigned_kg > 0
    return dict(model=cfg["description"], station_lower_nodes_kg=station_nodes,
                gross_static_force_N=gross_stat_N, gross_fatigue_force_N=gross_fat_N,
                piston_bore_mm=2 * radius_mm, fatigue_range_MPa=fatigue_range_MPa,
                tie_net_area_each_mm2=tie_mm2, traverse_depth_mm=h_frame_mm,
                shell_wall_mm=shell_r_mm - radius_mm, cap_thickness_mm=cap_t_mm,
                rod_buckling_N=rod_buckling_N, chamber_wall_mm=wall_t_mm,
                unassigned_kg=unassigned_kg,
                bounds_kg={key: [mass_kg, mass_kg + unassigned_kg] for key, mass_kg in lower.items()},
                strength_path_kg=[frame_kg + main_kg + chamber_kg,
                                   frame_kg + main_kg + chamber_kg + unassigned_kg])



def janssen_factor(K, mu, length_mm, section_mm):
    hydraulic_diameter_mm = 2 * prod(section_mm) / sum(section_mm)
    q = 4 * K * mu * length_mm / hydraulic_diameter_mm
    return (-expm1(-q) / q if q else 1.0), exp(-q)


def mean_pressure_MPa(curve, density_kg_m3, bulk_kg_m3):
    low, high = curve["density_domain_kg_m3"]
    if not low <= density_kg_m3 <= high:
        raise ValueError(f"Density {density_kg_m3} outside T-1.1 domain [{low}, {high}]")
    params = curve["models"]["power"]
    formula = curve["formula"]
    t = min(1, max(0, (density_kg_m3 - bulk_kg_m3) / (formula["rho_join_kg_m3"] - bulk_kg_m3)))
    delta_kg_m3 = max(0, density_kg_m3 - formula["rho_ref_kg_m3"])
    return params["scale_MPa"] * (delta_kg_m3 / 1000)**params["exponent"] * t * (2 - t)


def c1_sensitivity(params, casts, limits):
    main = params["main_cylinder"]
    nominal_face_MPa = limits["C-PFACE-01"]["min_MPa"]
    nominal_N = nominal_face_MPa * prod(params["chamber"]["section_mm"])
    system_nominal_bar = 10 * nominal_N / (area_mm2(main["bore_mm"]) * main["eta"])
    p_max_bar = limits["C-HYD-01"]["max_working_bar"]
    static_min = limits["C-STR-01"]["min_safety_factor_yield"]
    rows_kg = [row["mass_kg"] for row in casts["mass"]["frame_rows"][:2]]
    options = {}
    for hi_fraction in (0, 0.01, 0.05, 1):
        m = 5  # Sensitivity slope, no measured event histogram.
        equiv_bar = ((1 - hi_fraction) * system_nominal_bar**m + hi_fraction * p_max_bar**m)**(1 / m)
        fatigue_ratio = equiv_bar / p_max_bar
        mass_kg = 0
        for part, mass in zip(("cylinder", "chamber"), rows_kg, strict=True):
            static = casts["static_factors"][part + "_local_elastic"]
            section_ratio = max(static_min / static, fatigue_ratio)
            mass_kg += mass * (sqrt(section_ratio) - 1)  # M/W, W ~ b*t² at unchanged width
        options[str(hi_fraction)] = dict(pressure_equivalent_bar=equiv_bar,
                                         frame_traverses_delta_kg=mass_kg)
    return dict(options=options, static_bar=main["p_relief_bar"],
                face_MPa=nominal_face_MPa, force_N=nominal_N,
                system_nominal_bar=system_nominal_bar, current_D1_nominal_bar=main["p_work_bar"],
                delta_cycle_s=0, delta_rms_kW=0,
                basis="T-1.7 cast traverses only; no credit for same-dimension joints/cylinder or flank deflection",
                qualification="Mass sensitivity; needs fatigue spectrum, deflection, FEA and proof at 315 bar")


def c2_sensitivity(params, curve, body, mass_record):
    cfg = SCREEN["friction"]
    ref = params["cycle_model"]["material"]
    main = params["main_cylinder"]
    section_mm = params["chamber"]["section_mm"]
    a_mm2 = prod(section_mm)
    final_length_mm = cfg["max_loaded_length_mm"]
    mean_ref, _ = janssen_factor(ref["lateral_K"], ref["wall_mu"], final_length_mm, section_mm)
    force_at_relief_N = main["p_relief_bar"] * area_mm2(main["bore_mm"]) / 10
    pre_section_mm = params["precompaction"]["section_mm"]
    pre_density_kg_m3 = params["precompaction"]["post_precompaction_density_kg_m3"]
    pre_mean_MPa = mean_pressure_MPa(curve, pre_density_kg_m3, 90)

    def loads(K, mu):
        mean_ratio, end_ratio = janssen_factor(K, mu, final_length_mm, section_mm)
        p_mean_MPa = force_at_relief_N * mean_ratio / a_mm2
        pre_mean_ratio, _ = janssen_factor(K, mu, section_mm[1], pre_section_mm)
        pre_force_N = pre_mean_MPa / pre_mean_ratio * prod(pre_section_mm)
        return dict(K=K, mu=mu, roof_N=K * p_mean_MPa * final_length_mm * section_mm[0],
                    sidewalls_total_N=2 * K * p_mean_MPa * final_length_mm * section_mm[1],
                    gate_N=force_at_relief_N * end_ratio,
                    axial_friction_N=force_at_relief_N * (1 - end_ratio),
                    punch_for_same_mean_N=main["nominal_force_N"] * mean_ref / mean_ratio,
                    prepress_drive_N=pre_force_N + params["cycle_model"]["mechanics"]["pre_guide_N"],
                    lateral_prepress_shoe_reaction_N=pre_force_N)

    reference = loads(ref["lateral_K"], ref["wall_mu"])
    trial = loads(cfg["K_trial"], median(cfg["steel_point_mu"]))
    load_cases = [loads(K, mu) for K in (.35, .60) for mu in (.20, .30)]
    envelope = {key: [min(r[key] for r in load_cases), max(r[key] for r in load_cases)]
                for key in ("roof_N", "sidewalls_total_N", "gate_N", "axial_friction_N")}
    ring_kg = next(r["mass_kg"] for r in mass_record["reference_chamber_rows"]
                   if r["part"] == "ring_and_structural_liner")
    delta_kg = ring_kg * (sqrt(trial["roof_N"] / reference["roof_N"]) - 1)
    return dict(reference=reference, trial=trial, envelope=envelope,
                roof_ring_optimistic_delta_kg=delta_kg, credited_delta_kg=0,
                estimated_axial_work_ratio=trial["punch_for_same_mean_N"] / main["nominal_force_N"],
                gate_rms_and_cycle_at_unchanged_params=True,
                lock_basis="A: final compression under fixed roof; lock retains prepress only. Values are shoe reactions, not individual nose/lock reactions.",
                static_pressure_bar=body["limits"]["static_proof_bar"])


def c3_geometry(params, curve, t12, chamber, limits):
    model = params["cycle_model"]
    mechanics = model["mechanics"]
    width_mm, height_mm = params["chamber"]["section_mm"]
    nominal_kg = params["raw"]["dose_kg"]
    fill_mm = mechanics["feed_length_mm"]
    shoe_travel_mm = mechanics["shoe_travel_mm"]
    cyl = params["precompaction"]["cylinder"]
    working = chamber["working_chamber"]
    upper_kg = working["dose_block_setpoint_kg"] * (1 + working["dose_upper_tolerance_fraction"])
    pressure_available_MPa = (limits["C-HYD-01"]["max_working_bar"] - 7) / 10
    base_rho = nominal_kg * 1e9 / (width_mm * height_mm * fill_mm)
    cases = {}
    for density_kg_m3 in (base_rho, 600, 700):
        pre_volume_L = nominal_kg * 1000 / density_kg_m3
        new_length_mm = fill_mm * base_rho / density_kg_m3
        new_area_mm2 = new_length_mm * width_mm
        reduction_mm = fill_mm - new_length_mm
        new_shoe_stroke_mm = (shoe_travel_mm + height_mm) * fill_mm / new_length_mm - height_mm
        max_density_kg_m3 = upper_kg * 1e9 / (new_area_mm2 * height_mm)
        new_section = [width_mm, new_length_mm]
        K, mu = model["material"]["lateral_K"], model["material"]["wall_mu"]

        def force_N(rho_kg_m3):
            material = mean_pressure_MPa(curve, rho_kg_m3, model["process"]["bulk_density_kg_m3"])
            mean_ratio, _ = janssen_factor(K, mu, height_mm, new_section)
            return material / mean_ratio * new_area_mm2 + t12["precompaction"]["guide_force_N"]

        max_force_N = force_N(max_density_kg_m3)
        force_design_N = max(70_000, 2 * max_force_N)
        rod_mm2 = area_mm2(cyl["rod_mm"])
        min_bore_mm = sqrt(4 / pi * (force_design_N / cyl["eta"] - 0.3 * rod_mm2) / pressure_available_MPa)
        bore_mm = max(cyl["bore_mm"], ceil(min_bore_mm / 5) * 5)
        stroke_mm = params["main_cylinder"]["stroke_mm"] - reduction_mm
        case = dict(post_density_kg_m3=density_kg_m3, post_volume_L=pre_volume_L,
                    upper_dose_density_kg_m3=max_density_kg_m3, feed_area_mm2=new_area_mm2,
                    feed_length_mm=new_length_mm,
                    feed_area_pass=new_area_mm2 >= limits["C-FEEDPATH-01"]["min_window_area_mm2"] - 1e-8,
                    dose_needed_at_current_window_kg=density_kg_m3 * width_mm * height_mm * fill_mm / 1e9,
                    post_height_at_current_window_mm=pre_volume_L * 1e6 / (width_mm * fill_mm),
                    pre_shoe_stroke_mm=new_shoe_stroke_mm,
                    pre_cylinder_installed_stroke_mm=cyl["stroke_mm"] + new_shoe_stroke_mm - shoe_travel_mm,
                    pre_force_N=force_N(density_kg_m3), pre_upper_dose_force_N=max_force_N,
                    pre_min_bore_mm=min_bore_mm, pre_trial_bore_mm=bore_mm,
                    main_delta_stroke_mm=-reduction_mm, main_installed_stroke_mm=stroke_mm,
                    main_working_stroke_mm=stroke_mm - mechanics["main_cushion_mm"],
                    main_body_length_mm=chamber["main_cylinder"]["body_length_mm"] - reduction_mm,
                    main_working_oil_L=area_mm2(params["main_cylinder"]["bore_mm"])
                    * (stroke_mm - mechanics["main_cushion_mm"]) / 1e6,
                    pre_shoe_swept_oil_L=area_mm2(bore_mm) * new_shoe_stroke_mm / 1e6)
        cases[str(round(density_kg_m3))] = case
    return cases


def copy_for_c3(baseline, case):
    p = deepcopy(baseline)
    ref = baseline["cycle_model"]["mechanics"]
    mechanics = p["cycle_model"]["mechanics"]
    mechanics["feed_length_mm"] = case["feed_length_mm"]
    mechanics["shoe_travel_mm"] = case["pre_shoe_stroke_mm"]
    pre = p["precompaction"]
    delta_mm = mechanics["shoe_travel_mm"] - ref["shoe_travel_mm"]
    pre["section_mm"][0] = case["feed_length_mm"]
    for key in ("stroke_mm", "loose_fill_length_mm"):
        pre[key] += delta_mm
    pre["post_precompaction_density_kg_m3"] = case["post_density_kg_m3"]
    pre["cylinder"].update(bore_mm=case["pre_trial_bore_mm"],
                           stroke_mm=case["pre_cylinder_installed_stroke_mm"])
    main = p["main_cylinder"]
    main["stroke_mm"] = case["main_installed_stroke_mm"]
    main["working_range_mm"] += case["main_delta_stroke_mm"]
    p["chamber"]["length_mm"] += case["main_delta_stroke_mm"]
    return p


def copy_for_c4(params, *, exact):
    p = deepcopy(params)
    model = p["cycle_model"]
    model["lp"]["routes"] = []
    p["drive"].pop("accumulator")
    for phase in p["cycle"]:
        phase.pop("use_accumulator", None)
    if exact:
        model["lp"]["shell_L"] = 0
        model["pilot"]["gas_volume_L"] = 0
        pump = model["pump"]
        screen = SCREEN["pumps"]
        low_flow = screen["LP_flow_L_min_at_1500rpm"]
        high_flow = screen["HP_flow_L_min_at_1500rpm"]
        start_bar, end_bar = screen["blend_start_bar"], screen["blend_end_bar"]
        # Approximate two-pump flow bound, not a DFE1Z map.
        # Set absorbed full-flow power from hydraulic power with assumed 0.85 and 2 kW idle.
        pump["curve"] = []
        for p_bar in (0, 14, 50, 65, 100, 150, 200, 250, 300, 350):
            fraction = min(1, max(0, (end_bar - p_bar) / (end_bar - start_bar)))
            flow_L_min = high_flow + fraction * low_flow
            pump["curve"].append([p_bar, flow_L_min, 2 + p_bar * flow_L_min / (600 * .85), 2])
    return p


def gate_run(name, params):
    params_path = HERE / "params" / f"{name}.yaml"
    if name == "baseline":
        params_path.write_bytes((ROOT / FILES["gate_params"]).read_bytes())
    else:
        params_path.write_text(yaml.safe_dump(params, sort_keys=False, allow_unicode=True), encoding="utf-8")
    out = HERE / f"{name}.gates.json"
    cmd = [sys.executable, "-B", "ops/gates/calc_gates.py", "--params",
           params_path.relative_to(ROOT).as_posix(), "--criteria", FILES["criteria"],
           "--gates", "G-CYCLE", "--out", out.relative_to(ROOT).as_posix()]
    proc = subprocess.run(cmd, cwd=ROOT, check=False)
    if proc.returncode not in (0, 1, 2) or not out.exists():
        raise RuntimeError(f"G-CYCLE failed to produce {out.name}: {proc.returncode}")
    gate = json.loads(out.read_bytes())["gates"][0]
    details = gate["details"]
    return dict(status=gate["status"], cycle_s=gate["value"],
                rms_kW=details.get("rms_power_kW"), returncode=proc.returncode,
                failed_checks=[key for key, passed in details.get("checks", {}).items() if not passed],
                error=details.get("error"),
                dp_dt_bar_ms=details.get("decompression_hp", {}).get("dp_dt_bar_ms"),
                report=out.relative_to(ROOT).as_posix())


def main():
    limits = read(FILES["criteria"])["criteria"]
    params = read(FILES["gate_params"])
    station = read(FILES["station"])
    design_frame = read(FILES["frame"])
    chamber = read(FILES["chamber"])
    cylinders = read(FILES["cylinders"])
    casts = read(FILES["frame_results"])["variants"]["cast"]
    hydraulics = read(FILES["hydraulics_results"])
    curve = read(FILES["curve"])
    t12 = read(FILES["t12"])
    machine = mass_tree(station, cylinders, chamber, hydraulics, design_frame)
    passports = passport_metrics()
    bp = bp500_bounds(passports, design_frame, casts, station, limits)
    c1 = c1_sensitivity(params, casts, limits)
    chamber_ledger = read(chamber["analysis_data"])["variants"]["nose_x225"]["mass"]["without_end_collar"]
    c2 = c2_sensitivity(params, curve, chamber, chamber_ledger)
    c3 = c3_geometry(params, curve, t12, chamber, limits)

    c4_config = SCREEN["pumps"]
    station_rows = {row["id"]: row["mass_kg"] for row in station["mass_rows"]}
    remove_kg = fsum(station_rows[row_id] for row_id in c4_config["integrated_ga_mass_ids"])
    add_kg = station_rows[c4_config["extra_pump_mass_proxy_id"]] + station_rows[c4_config["extra_unloading_mass_proxy_id"]]
    c4_delta_kg = add_kg - remove_kg
    base_c3 = c3["461"]
    base_frame_length_mm = design_frame["geometry"]["frame_axial_length_mm"]
    gov = machine["variants"]["without_end_collar"]["nodes"]
    mech = {row["part"]: row["mass_kg"] for row in chamber_ledger["fixed_machine_rows"]}
    main_stroke_increment_mm = (params["main_cylinder"]["stroke_mm"]
                                - cylinders["cylinders"][0]["stroke_installed_mm"])
    # T-2.2i increment over the t17d installed 306 mm.
    assert main_stroke_increment_mm == 90
    frame_and_cyl_kg_per_mm = fsum(mech[k] for k in ("columns", "main_cylinder_filled", "rapid_cylinders_filled")) / main_stroke_increment_mm
    c1_delta_kg = c1["options"]["0.01"]["frame_traverses_delta_kg"]
    c2_delta_kg = c2["roof_ring_optimistic_delta_kg"]
    gate_summary = {}
    combinations = {str(rho): {} for rho in (461, 600, 700)}
    for rho in (461, 600, 700):
        case = c3[str(rho)]
        new_params = params if rho == 461 else copy_for_c3(params, case)
        branch = f"rho{rho}"
        gate_summary[branch] = gate_run("baseline" if rho == 461 else branch, new_params)
        gate_summary[branch + "_no_lp"] = gate_run(branch + "_no_lp", copy_for_c4(new_params, exact=False))
        gate_summary[branch + "_two_pump"] = gate_run(branch + "_two_pump", copy_for_c4(new_params, exact=True))

        case["frame_axial_length_mm"] = base_frame_length_mm + main_stroke_increment_mm + case["main_delta_stroke_mm"]
        case["frame_main_rapid_delta_kg"] = frame_and_cyl_kg_per_mm * case["main_delta_stroke_mm"]
        # Same-pressure geometric similarity D², cylinder length = stroke plus fixed guide/closure allowance.
        pre_stroke_extra_mm = 250
        pre_mass_ratio = (case["pre_trial_bore_mm"] / base_c3["pre_trial_bore_mm"])**2 * (
            (case["pre_cylinder_installed_stroke_mm"] + pre_stroke_extra_mm)
            / (base_c3["pre_cylinder_installed_stroke_mm"] + pre_stroke_extra_mm))
        case["pre_cylinder_delta_kg"] = gov["prepress_cylinder"]["mass_kg"] * (pre_mass_ratio - 1)
        c3_delta_kg = case["frame_main_rapid_delta_kg"] + case["pre_cylinder_delta_kg"]
        case["combined_delta_kg"] = c3_delta_kg
        for label, mass_delta_kg in (
            ("C3", c3_delta_kg), ("C1+C2+C3", c1_delta_kg + c2_delta_kg + c3_delta_kg),
            ("C3+C4", c3_delta_kg + c4_delta_kg),
            ("C1+C2+C3+C4", c1_delta_kg + c2_delta_kg + c3_delta_kg + c4_delta_kg),
        ):
            combinations[str(rho)][label] = dict(
                delta_kg=mass_delta_kg, machine_range_kg=[m + mass_delta_kg for m in machine["mass_range_kg"]],
                feed_area_pass=case["feed_area_pass"],
                qualification="screen_only",
                hydraulic_screen=branch + ("_no_lp" if "C4" in label else ""),
            )
    total_kg = CONFIG["passports"]["BP500"]["mass_kg"]
    strength_A_kg = [fsum(row["nodes"][key]["mass_kg"] for key in ("frame", "main_cylinder", "chamber_shoe_lock"))
                     for row in machine["variants"].values()]
    bp_strength_min_kg, bp_strength_max_kg = bp["strength_path_kg"]
    bp_station_min_kg, bp_station_max_kg = bp["bounds_kg"]["station"]
    evidence = dict(
        total_excess_kg=[m - total_kg for m in machine["mass_range_kg"]],
        station_excess_conditional_kg=[machine["station_kg"] - bp_station_max_kg,
                                       machine["station_kg"] - bp_station_min_kg],
        strength_excess_conditional_kg=[min(strength_A_kg) - bp_strength_max_kg,
                                       max(strength_A_kg) - bp_strength_min_kg],
        bookkeeping_excess_physical_kg=0,
        current_qualified_reduction_kg=0,
    )
    result = dict(
        task="T-1.8", evidence=evidence, machine_A=machine, reference_metrics=passports, BP500=bp,
        C1=c1, C2=c2, C3=c3,
        C3_mass_model=dict(length_kg_per_mm=frame_and_cyl_kg_per_mm, pre_cylinder_end_allowance_mm=250,
                           reference_installed_stroke_mm=392),
        C4=dict(delta_kg=c4_delta_kg, removed_kg=remove_kg, added_kg=add_kg,
                estimated_station_kg=machine["station_kg"] + c4_delta_kg,
                true_two_pumps_model_supported=False, screen_keeps_AX_and_A4VSO180=True),
        C5=dict(delta_kg=-59, credited_delta_kg=0, fatigue_factors=[.56, .88, .74],
                source=FILES["integration"]),
        combinations=combinations, gates=gate_summary,
        sources_sha256=sha256((HERE / "sources.yaml").read_bytes()).hexdigest(),
    )
    write_json(HERE / "results.json", result)


if __name__ == "__main__":
    main()

