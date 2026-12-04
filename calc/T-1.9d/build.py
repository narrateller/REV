"""Assemble the T-1.9d engineering base and acceptance artifacts."""

from copy import deepcopy
import json
from math import fsum
from pathlib import Path
from statistics import mean
import sys

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "calc/T-1.9")]
from engineering import (CLEAR_SPAN_MM, PLATE_HEIGHT_MM, PLATE_WIDTH_MM,
                         PITCH_MM, cylinder_screen, envelope_screen, frame_screen)

from ops.gates.gate_report import load_yaml
from plate_fea import plate


TASK = "TASK.md"
OLD = "calc/T-1.9c"
FRAME = "calc/T-1.9/engineering.py"
FRAME_COST = "calc/T-1.9b/frame.py"
CRITERIA = "ops/criteria/design_criteria.yaml"
PARAMS = "calc/T-1.9d/params/params.a2-0_base.yaml"
ORIGINAL_PARAMS = f"{OLD}/params/params.p180m37.s37.lc40.yaml"
WEAR = "calc/T-1.9b/wear_parts.yaml"
RESULTS = "calc/T-1.9d/results.json"
MASS = "calc/T-1.9d/mass_tree.json"
ESTIMATE = "calc/T-1.9d/estimate.yaml"
BOM = "calc/T-1.9d/bom.yaml"
SOURCES = "calc/T-1.9d/sources.yaml"
DATE = "2026-12-04"
MODEL_KEY = "m37_180"
FRONT_REFERENCE = f"{OLD}/plate_fea/narrow_155_mesh.json"
GATE_TAGS = {
    "baseline.90": ORIGINAL_PARAMS,
    "a2-0_base.90": PARAMS,
    "a2-0_base.160": PARAMS.removesuffix(".yaml") + ".160.yaml",
}
ACCEPTANCE = (
    "КЭ задней плиты на 3 сетках со сходимостью; прогиб ≤ 0,15 мм; статика и усталость 10⁷ с запасами; контроль передней плиты воспроизведён",
    "мотор с паспортом и URL, масса ≤ 319 кг или компенсация; смета исправлена",
    "масса A2-0 ≤ 4300 кг (дерево масс); компенсация, если была, — с Δкг, Δ₽ и проверкой",
    "a2-0_base.yaml: все числа с источниками; G-PFACE, G-DOSE, G-CYCLE PASS на v7 при 90 и 160 кг/м³",
    "self_check: двойной прогон — те же results.json и гейты; report.md и metrics.json в UTF-8 через Python encoding='utf-8', 0 пар знаков вопроса",
)
DN_MOTOR = "https://dn.ru/elektrodvigateli/obshchepromyshlennye/aikon"
CATALOG = "https://dn.ru/storage/certificates/aikon/catalog_elektrodvigateli_nizkovoltnye_aikon.pdf"
MOTOR_SOURCES = {
    "motor_performance": dict(url=f"{CATALOG}#page=13", locator="Aikon YE3, 4 полюса, строка 225S-4"),
    "motor_mount": dict(url=f"{CATALOG}#page=16", locator="Aikon IM B3, строка 225S, 4 полюса"),
    "motor_torque": dict(url="https://aikon.nt-rt.ru/images/manuals/aikon_ye2_ye3_catalog.pdf#page=8",
                         locator="Aikon каталог YE3, строка 225S-4, номинальный момент"),
    "motor_37_DN_2025": dict(url=f"{DN_MOTOR}/ye3-225s/4", identifier="D300-05244",
                             model="Aikon YE3-225S-4", date_price="2025-10-29", price_RUB=381770.23),
    "motor_30_DN_2025": dict(url=f"{DN_MOTOR}/ye3-200l/4", identifier="D300-05243",
                             model="Aikon YE3-200L-4", date_price="2025-10-29", price_RUB=349705.68),
    "motor_37_DN_2026": dict(
        url="https://dn.ru/elektrodvigateli/tip-elektrodvigatelya-asinxronnyi-ff3/power-kotly-37kvt-ff3/chastota-vrashcheniya-1480obmin-ff3",
        identifier="D300-05244", date_price="2026-09-28", price_RUB=436623.97),
    "motor_30_DN_2026": dict(url=f"{DN_MOTOR}/ye3-200l", identifier="D300-05243",
                             date_price="2026-11-11", price_RUB=392164.12),
}


def read_yaml(path):
    return load_yaml((ROOT / path).read_bytes(), path)


def read_json(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def write_json(path, data):
    (ROOT / path).write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                             encoding="utf-8", newline="\n")


class BaseDumper(yaml.SafeDumper):
    def ignore_aliases(self, data):
        return True


def write_yaml(path, data):
    (ROOT / path).write_text(yaml.dump(data, Dumper=BaseDumper, allow_unicode=True, sort_keys=False,
                                      width=115), encoding="utf-8", newline="\n")


def sourced(source, values):
    return {"source": source, "values": values}


def prepare_params(mass_kg=None):
    legacy = (ROOT / ORIGINAL_PARAMS).read_text(encoding="utf-8")
    old_density = "    bulk_density_kg_m3: 90\n"
    assert legacy.count(old_density) == 1
    metadata = "# T-1.9d; CAD metadata and filled mass are in ../a2-0_base.yaml.\n"
    if mass_kg is not None:
        motor = motor_record()
        metadata += (f"# Motor: {motor['model']}, {motor['mass_kg']} kg, see ../sources.yaml.\n"
                     f"# Filled mass: {mass_kg:.6f} kg, see ../mass_tree.json.\n")
    for density, tag in ((90, "a2-0_base.90"), (160, "a2-0_base.160")):
        path = ROOT / GATE_TAGS[tag]
        path.parent.mkdir(exist_ok=True)
        body = legacy.replace(old_density, f"    bulk_density_kg_m3: {density}\n", 1)
        path.write_text(metadata + body, encoding="utf-8", newline="\n")
    verify_params()


def verify_params():
    revised = read_yaml(PARAMS)
    assert revised == read_yaml(ORIGINAL_PARAMS)
    alternate = read_yaml(GATE_TAGS["a2-0_base.160"])
    assert alternate["cycle_model"]["process"]["bulk_density_kg_m3"] == 160
    alternate["cycle_model"]["process"]["bulk_density_kg_m3"] = 90
    assert revised == alternate


def motor_record():
    motor = {
        "model": "Aikon YE3-225S-4",
        "manufacturer": "Aikon / CNP",
        "supplier": "DN.ru",
        "country": "КНР",
        "mount": "IM B3",
        "duty": "S1",
        "nominal_kW": 37,
        "mass_kg": 306,
        "catalog_rpm": 1480,
        "rated_current_A": 69.6,
        "voltage_V": 380,
        "frequency_Hz": 50,
        "rated_torque_Nm": 236,
        "efficiency_fraction": .939,
        "power_factor": .86,
        "locked_rotor_current_ratio": 7.4,
        "envelope_L_AC_HD_mm": [865, 470, 560],
        "foot_centers_A_B_mm": [356, 286],
        "shaft_axis_height_H_mm": 225,
        "shaft_D_E_mm": [60, 140],
        "foot_hole_K_mm": 18.5,
        "shaft_shoulder_to_first_foot_C_mm": 149,
        "source_ids": ["motor_performance", "motor_mount", "motor_torque", "motor_37_DN_2025"],
    }
    prices = {k: v["price_RUB"] for k, v in MOTOR_SOURCES.items() if "price_RUB" in v}
    motor["cost_range_RUB"] = [prices["motor_37_DN_2025"], prices["motor_37_DN_2026"]]
    motor["paired_DN_delta_RUB"] = round(prices["motor_37_DN_2025"] - prices["motor_30_DN_2025"], 2)
    motor["latest_DN_delta_RUB"] = round(prices["motor_37_DN_2026"] - prices["motor_30_DN_2026"], 2)
    return motor


def load_case_name(row):
    preload_N = row["sleeve_assembly_N"]
    fraction = row["column_load_fraction"]
    if (preload_N, fraction) == (plate.ASSEMBLY_PRELOAD_N, plate.COLUMN_LOAD_FRACTION):
        return "upper_preload"
    if (preload_N, fraction) == (448000., .18):
        return "lower_preload"
    if (preload_N, fraction) == (plate.ASSEMBLY_PRELOAD_N, .18):
        return "upper_preload_low_fraction"
    if (preload_N, fraction) == (448000., .35):
        return "lower_preload_high_fraction"
    raise ValueError(f"Unknown load case ({preload_N} N, {fraction})")


def summarize_mesh(files, criteria):
    rows = [row for file in files for row in read_json(file)["rear"]]
    keys = {(r["thickness_mm"], r["mesh_mm"], load_case_name(r)) for r in rows}
    assert len(rows) == len(keys)
    thicknesses = sorted({r["thickness_mm"] for r in rows})
    groups = {t: {key: sorted((r for r in rows if r["thickness_mm"] == t and load_case_name(r) == key),
                              key=lambda r: -r["mesh_mm"])
                  for key in ("upper_preload", "lower_preload")} for t in thicknesses}
    limit_mm = .15
    static_minimum = criteria["C-STR-01"]["min_safety_factor_yield"]
    mesh_limit_mm = .002  # T-1.9c budget.archive_frame
    front_rows = read_json("calc/T-1.9d/plate_fea/front_control.json")
    front_exact = front_rows == read_json(FRONT_REFERENCE)
    trials = []
    for thickness_mm, cases in groups.items():
        summaries = {}
        for case, group in cases.items():
            if not group:
                continue
            medium, fine = group[-2:] if len(group) > 1 else group * 2
            strength_envelope = {}
            for key, fine_stress in fine["stress"].items():
                last_two = [medium["stress"][key], fine_stress]
                strength_envelope[key] = dict(
                    sigma_1_max_MPa=max(stress["sigma_1_max_MPa"] for stress in last_two),
                    von_mises_max_MPa=max(stress["von_mises_max_MPa"] for stress in last_two),
                    static_margin=min(stress["static_margin"] for stress in last_two),
                    fatigue_margin=min(stress["fatigue_margin"] for stress in last_two))
            stress = strength_envelope["whole_plate"]
            deltas = {key: abs(fine["stress"][key]["von_mises_max_MPa"] /
                               medium["stress"][key]["von_mises_max_MPa"]-1)
                      for key in fine["stress"]}
            summaries[case] = dict(mesh_mm=[r["mesh_mm"] for r in group], fine=fine,
                                   strength_envelope=strength_envelope,
                                   deflection_mm=max(fine["flange_deflection_mm"], medium["flange_deflection_mm"]),
                                   static_margin=stress["static_margin"], fatigue_margin=stress["fatigue_margin"],
                                   medium_fine_deflection_delta_mm=abs(fine["flange_deflection_mm"]-medium["flange_deflection_mm"]),
                                   medium_fine_von_mises_relative_delta=deltas)
        peak_disp = max(summaries.values(), key=lambda c: c["deflection_mm"])
        peak_stress = min(summaries.values(), key=lambda c: c["static_margin"])
        peak_fatigue = min(summaries.values(), key=lambda c: c["fatigue_margin"])
        strength_envelopes = [item["strength_envelope"]["whole_plate"] for item in summaries.values()]
        displacement_delta_mm = max(r["medium_fine_deflection_delta_mm"] for r in summaries.values())
        trial = dict(thickness_mm=thickness_mm, mesh_mm=peak_disp["mesh_mm"],
                     deflection_mm=peak_disp["deflection_mm"],
                     sigma_max_MPa=max(r["sigma_1_max_MPa"] for r in strength_envelopes),
                     von_mises_max_MPa=peak_stress["strength_envelope"]["whole_plate"]["von_mises_max_MPa"],
                     static_margin=peak_stress["static_margin"], fatigue_margin=peak_fatigue["fatigue_margin"],
                     medium_fine_deflection_delta_mm=displacement_delta_mm, load_cases=summaries)
        trial["checks"] = {
            "deflection": trial["deflection_mm"] <= limit_mm,
            "static": trial["static_margin"] >= static_minimum,
            "fatigue": trial["fatigue_margin"] >= 1.,
            "three_meshes": all(len(x["mesh_mm"]) >= 3 for x in summaries.values()) and len(summaries) == 2,
            "deflection_converged": displacement_delta_mm <= mesh_limit_mm,
        }
        trial["passed"] = all(trial["checks"].values())
        trials.append(trial)
    chosen = next((trial for trial in trials if trial["passed"]), None)
    if chosen:
        thinner = [t for t in trials if t["thickness_mm"] < chosen["thickness_mm"]]
        expected = list(range(min(groups), chosen["thickness_mm"], 5))
        assert [t["thickness_mm"] for t in thinner] == expected
        resolved = ("deflection", "static", "fatigue")
        minimum_verified = all(not all(t["checks"][k] for k in resolved) for t in thinner)
    else:
        minimum_verified = False
    cross_checks = [r for r in rows if load_case_name(r) not in ("upper_preload", "lower_preload")]
    return dict(limit_mm=limit_mm, mesh_delta_limit_mm=mesh_limit_mm, static_limit=static_minimum,
                fatigue_cycles=int(criteria["C-FAT-01"]["min_cycles"]), fatigue_margin_limit=1.,
                plate_proof_N=plate.DRIVE_PROOF_N, Rp_min_MPa=plate.RP_MPA, Rm_min_MPa=plate.RM_MPA,
                fatigue_limit_MPa=plate.FATIGUE_LIMIT_MPA, tests=trials, source_files=files,
                rear_200_mm=groups[200], cross_checks=cross_checks,
                front_rows=front_rows, front_reproduced=front_exact,
                minimum_verified=minimum_verified, selected=chosen)


def assemble_mass_and_cost(selected_mm, motor, mass_limit_kg):
    original = read_json(f"{OLD}/mass_tree.json")["variants"][MODEL_KEY]
    parts = deepcopy(original["items"])
    rear_old_kg = parts["frame"]["rear_plate"]
    parts["frame"]["rear_plate"] = rear_old_kg * selected_mm / 200
    columns_old_kg = parts["frame"]["columns"]
    old_col_mm = frame_screen("columns")[0]["columns"][1][2] - 15
    column_mm = old_col_mm + selected_mm - 200
    parts["frame"]["columns"] = columns_old_kg * column_mm / old_col_mm
    parts["station"]["main_motor"] = motor["mass_kg"]
    groups = {name: fsum(group.values()) for name, group in parts.items()}
    total_kg = fsum(groups.values())
    mass = dict(source=f"{OLD}/mass_tree.json#variants.{MODEL_KEY}", items=parts,
                groups_kg=groups, total_kg=total_kg, max_kg=mass_limit_kg,
                reserve_kg=mass_limit_kg-total_kg, previous_total_kg=original["total_kg"],
                delta_kg=total_kg-original["total_kg"], column_length_mm=column_mm,
                column_previous_length_mm=old_col_mm, filled=True)

    old_bom = read_yaml(f"{OLD}/bom.yaml")
    positions = deepcopy(old_bom["variants"][MODEL_KEY])
    positions["motor"].update(model=motor["model"], mass_kg=motor["mass_kg"], checked_on=DATE,
                              unit_cost_RUB=motor["cost_range_RUB"], source="motor_performance",
                              price_sources=["motor_37_DN_2025", "motor_37_DN_2026"],
                              method="две опубликованные цены DN.ru для одного артикула",
                              note="IM B3, 306 кг, IE3 S1, 1480 об/мин, 69,6 А, 236 Н·м")
    positions["pump180"]["note"] = "D-GK-45: 37,0 кВт; паспортные P/Q и перекладку подтвердить на стенде."
    bom = dict(date=DATE, currency="RUB", scope=old_bom["scope"], source=f"{OLD}/bom.yaml#variants.{MODEL_KEY}",
               priority_and_prefill_qualified=old_bom["priority_and_prefill_qualified"], positions=positions)

    old_estimate = read_yaml(f"{OLD}/estimate.yaml")
    old_calc = old_estimate["calculated"]
    old_base = old_calc["variants"][MODEL_KEY]
    rates = old_estimate["rates"]
    station = deepcopy(old_base["station"])
    frame_cost = deepcopy(old_calc["frame_columns"])
    mass_and_cost_delta = {}
    for metal in frame_cost["metal"]:
        name = metal["part"]
        if name not in ("rear_plate", "columns"):
            continue
        category = "plate" if name == "rear_plate" else "alloy"
        kg = parts["frame"][name]
        stock_kg = kg * (1 + rates["stock_waste_fraction"][category])
        cost_RUB = stock_kg * rates["steel_RUB_kg"][category]
        mass_and_cost_delta[name] = dict(delta_kg=kg-metal["finished_kg"],
                                         delta_stock_kg=stock_kg-metal["stock_kg"],
                                         delta_RUB=cost_RUB-metal["cost_RUB"],
                                         rate_source=f"{OLD}/estimate.yaml#rates")
        metal.update(finished_kg=kg, stock_kg=stock_kg, cost_RUB=cost_RUB)
    delta_frame_RUB = fsum(row["delta_RUB"] for row in mass_and_cost_delta.values())
    for operation in frame_cost["contractor"]:
        operation["mass_kg"] = fsum(parts["frame"][key] for key in operation["parts"])
    frame_cost.update(parts_kg={k: v for k, v in parts["frame"].items() if k != "wire_deposited"},
                      mass_kg=groups["frame"], total_RUB=frame_cost["total_RUB"]+delta_frame_RUB)
    for stale in ("checks", "min_yield_factor", "min_fatigue_factor", "deflection_ok"):
        frame_cost.pop(stale, None)
    frame_cost["total_RUB_kg"] = frame_cost["total_RUB"]/frame_cost["mass_kg"]
    mass.update(changes=mass_and_cost_delta, mass_compensation_required=total_kg > mass_limit_kg)
    purchased = []
    for key, row in positions.items():
        amount = row["unit_cost_RUB"]
        lo, hi = amount if isinstance(amount, list) else (amount, amount)
        purchased.append(dict(position=key, qty=row["qty"], total_RUB=[lo*row["qty"], hi*row["qty"]]))
    subtotals = old_base["subtotals"] | dict(
        purchased_RUB=[fsum(row["total_RUB"][i] for row in purchased) for i in range(2)],
        frame_RUB=frame_cost["total_RUB"])
    fabricated = deepcopy(old_base["fabricated"])
    total_range_RUB = [fsum(v[i] if isinstance(v, list) else v for v in subtotals.values()) for i in range(2)]
    ancillary_RUB = [fsum(row["cost_RUB"][i] for key, row in old_calc["drive_delta"].items()
                          if key not in {"motor", "total"}) for i in range(2)]
    estimate = dict(date=DATE, currency="RUB", basis=old_estimate["basis"],
                    original=f"{OLD}/estimate.yaml#calculated.variants.{MODEL_KEY}",
                    rates=rates, cost_range_RUB=total_range_RUB, cost_RUB=mean(total_range_RUB),
                    cost_delta_vs_T19c_RUB=[total_range_RUB[i]-old_base["cost_range_RUB"][i] for i in range(2)],
                    subtotals=subtotals, purchased=purchased, fabricated=fabricated,
                    contractor=old_base["contractor"], extras=old_base["extras"], frame_columns=frame_cost,
                    station=station, frame_and_station_delta=mass_and_cost_delta,
                    drive_comparison=dict(motor_price_sources=[k for k in MOTOR_SOURCES if "DN" in k],
                                          same_date_same_series_delta_RUB=motor["paired_DN_delta_RUB"],
                                          newer_different_date_delta_RUB=motor["latest_DN_delta_RUB"],
                                          ancillary_delta_RUB=ancillary_RUB,
                                          paired_total_drive_delta_RUB=[v+motor["paired_DN_delta_RUB"] for v in ancillary_RUB]))
    return mass, bom, estimate


def extract_gates():
    output = {}
    for tag, params in GATE_TAGS.items():
        path = f"gates.t19d.{tag}.json"
        proof = read_json(path)
        assert proof["input"].replace("\\", "/") == params
        index = {entry["id"]: entry for entry in proof["gates"]}
        cycle = index["G-CYCLE"]
        dose_kg = read_yaml(params)["raw"]["dose_kg"]
        by_density = {
            row["bulk_density_kg_m3"]: dict(status=row["status"], cycle_s=row["cycle_s"],
                                            throughput_kg_h=3600*dose_kg/row["cycle_s"],
                                            rms_power_kW=row["rms_kW"], peak_power_kW=row["peak_kW"],
                                            oil_heat_kW=row["oil_heat_kW"])
            for row in cycle["details"]["feed_overlap_by_density"]
        }
        output[tag] = dict(source=path, criteria_version=proof["criteria_version"],
                           criteria_sha256=proof["criteria_sha256"],
                           gates={key: row["status"] for key, row in index.items()}, cycle_s=cycle["value"],
                           pressure_MPa=index["G-PFACE"]["value"], stroke_mm=index["G-DOSE"]["value"],
                           throughput_kg_h=3600*dose_kg/cycle["value"], by_density=by_density,
                           governing_bulk_density_kg_m3=cycle["details"]["feed_overlap_cycle_governing_bulk_kg_m3"],
                           **{key: cycle["details"][key] for key in (
                               "installed_kW", "rms_power_kW", "peak_drive_power_kW", "max_pressure_bar")})
    return output


def assemble_base(frame_fea, thickness_mm, params, criteria, gates, mass, bom, estimate, motor):
    mech = params["cycle_model"]
    _, cyl = cylinder_screen()
    _, frame_checks = frame_screen("columns")
    stack = envelope_screen()
    # Envelope budget in T-1.9 uses an axial station/press allowance; reserve
    # the inherited envelope until assembly dimensions are available.
    stack["rear_plate_stack_delta_mm"] = thickness_mm - 200
    stack["estimated_mm"][0] += stack["rear_plate_stack_delta_mm"]
    stack["limit_mm"] = criteria["C-ENV-01"]["max_mm"]
    fits = plate.COLLAR_RADIUS_MM + plate.RAPID_RADIUS_MM - plate.RAPID_CENTER_MM
    wear = read_yaml(WEAR)
    station_source = "calc/T-1.9b/estimate.yaml#station"
    station_construction = {k: v for k, v in read_yaml(station_source.split("#")[0])["station"].items()
                            if k.startswith(("tank_", "vented_tank_", "support_", "oil_suction_", "oil_headspace_"))}
    return {
        "base": "A2-0", "criteria": {"version": 7, "file": CRITERIA},
        "decisions": ["D-GK-44", "D-GK-45", "D-OP-36", "D-OP-37"],
        "limits": sourced(CRITERIA, {key: criteria[key] for key in
                          ("C-ENV-01", "C-MASS-01", "C-PERF-01", "C-PWR-01", "C-HYD-01", "C-STR-01", "C-FAT-01")}),
        "gate_params": sourced(PARAMS, params),
        "gate_results": gates,
        "motor": sourced(SOURCES, motor),
        "pump": {"catalog": sourced(f"{BOM}#positions.pump180", bom["positions"]["pump180"]),
                 "settings": sourced(f"{PARAMS}#cycle_model.pump", mech["pump"])},
        "valves": {"parts": {key: sourced(f"{BOM}#positions.{key}", bom["positions"][key])
                            for key in ("spool", "lc25", "lc40", "decompression", "prefill", "priority",
                                        "pilot_small", "pilot_block")},
                   "model": sourced(PARAMS, dict(metering=mech["valves"], relief_bar=params["main_cylinder"]["p_relief_bar"],
                                                  decompression=mech["decompression"]["path"]))},
        "cylinders": {"main": sourced(f"{PARAMS}#main_cylinder", params["main_cylinder"]),
                      "main_body": sourced(FRAME+"#cylinder_screen", cyl),
                      "rapid": sourced([f"{PARAMS}#cycle_model.rapid_pair", f"{BOM}#positions.rapid_cylinders"],
                                        mech["rapid_pair"] | dict(stroke_mm=params["main_cylinder"]["stroke_mm"])),
                      "shoe": sourced(f"{PARAMS}#precompaction.cylinder", params["precompaction"]["cylinder"]),
                      "slide_gate": sourced(f"{PARAMS}#drive.slide_gate_cylinder", params["drive"]["slide_gate_cylinder"])},
        "frame": {
            "rear": sourced([TASK, RESULTS, FRAME], dict(
                plate_mm=[PLATE_WIDTH_MM, PLATE_HEIGHT_MM, thickness_mm],
                bore_mm=2*plate.BORE_RADIUS_MM, rapid_port_mm=2*plate.RAPID_RADIUS_MM,
                rapid_centers_xy_mm=[[-plate.RAPID_CENTER_MM, 0], [plate.RAPID_CENTER_MM, 0]],
                rapid_port_count=2, main_collar_ID_OD_mm=[cyl["barrel_dimensions_mm"][0], 2*plate.COLLAR_RADIUS_MM],
                main_collar_axial_mm=70, elastic_modulus_MPa=plate.front.E_MPA, poisson_ratio=plate.front.POISSON,
                local_axis="z=0 со стороны гаек, z=t со стороны бурта ГЦ и распорных втулок",
                effective_contact_nominal_ID_OD_mm=[2*plate.BORE_RADIUS_MM, 2*plate.COLLAR_RADIUS_MM],
                projected_overhang_at_rapid_hole_mm=fits, material="09Г2С",
                required_certified_Rp_min_MPa=plate.RP_MPA, required_certified_Rm_min_MPa=plate.RM_MPA,
                peak_deflection_mm=frame_fea["selected"]["deflection_mm"] if frame_fea["selected"] else None)),
            "front": sourced([FRONT_REFERENCE, FRAME], dict(plate_mm=[PLATE_WIDTH_MM, PLATE_HEIGHT_MM, 155],
                             stock_mm=160, opening_mm=[158, 65], proof_contact_ID_OD_mm=[180, 265],
                             peak_deflection_mm=frame_fea["front_rows"][-1]["deflection_mm"])),
            "columns": sourced([FRAME, FRAME_COST, MASS], dict(
                material="40Х", quantity=4, nominal_body_diameter_mm=76, stock_length_mm=mass["column_length_mm"],
                clear_support_span_mm=CLEAR_SPAN_MM, square_pitch_mm=PITCH_MM,
                plate_hole_mm=2*plate.front.HOLE_RADIUS_MM, thread="М72×4", thread_diameter_mm=72, thread_pitch_mm=4,
                preload_per_N=frame_checks["VDI_2230_screen"]["preload_per_rod_N"],
                sleeve_OD_ID_mm=[132, 82], washer_OD_ID_thickness_mm=[132, 78, plate.WASHER_THICKNESS_MM],
                plate_bearing_ID_OD_mm=[2*plate.front.HOLE_RADIUS_MM, 2*plate.front.SUPPORT_RADIUS_MM],
                nut_depth_mm=50, nut_calculation_OD_mm=109, thread_process="накатка до ТО")),
            "envelope_budget": sourced([FRAME+"#envelope_screen", CRITERIA+"#C-ENV-01", RESULTS], stack),
        },
        "station": {
            "thermal_and_volumes": sourced(f"{ESTIMATE}#station", estimate["station"]),
            "construction": sourced([station_source, MASS], station_construction),
            "pilot": sourced(f"{PARAMS}#cycle_model.pilot", mech["pilot"]),
            "open_tank_discharge": sourced(f"{PARAMS}#cycle_model.decompression.discharge",
                                           mech["decompression"]["discharge"]),
            "architecture": sourced(["DECISIONS.md#D-GK-44", "DECISIONS.md#D-GK-45"],
                                    dict(main_pumps=1, pilot_pump_sections=2, working_accumulators=0,
                                         pilot_accumulators=bom["positions"]["pilot_acc"]["qty"], tanks=2, valve_count_ge_NG25=11)),
            "drive_start": sourced(f"{BOM}#positions.starter", bom["positions"]["starter"]),
            "shaft_connection": sourced(f"{BOM}#positions.bellhousing_and_coupling",
                                         bom["positions"]["bellhousing_and_coupling"]),
        },
        "wear_parts": sourced(WEAR, wear),
        "mass": sourced(MASS, mass),
        "estimate": sourced(ESTIMATE, {k: estimate[k] for k in ("cost_RUB", "cost_range_RUB", "subtotals")}),
        "bom": BOM,
        "sources": SOURCES,
        "cad_status": "эскизная база; интерфейсы бурта, быстрых цилиндров и шайб требуют проверки по КД",
    }


def publish(files):
    criteria_doc = read_yaml(CRITERIA)
    assert criteria_doc["version"] == 7
    criteria = criteria_doc["criteria"]
    params = read_yaml(PARAMS)
    fea = summarize_mesh(files, criteria)
    thickness_mm = fea["selected"]["thickness_mm"] if fea["selected"] else 200
    motor = motor_record()
    assert motor["catalog_rpm"] == params["cycle_model"]["pump"]["rated_motor_rpm"]
    assert motor["nominal_kW"] == params["drive"]["motor_kW"]
    mass, bom, estimate = assemble_mass_and_cost(thickness_mm, motor, criteria["C-MASS-01"]["max_kg"])
    gate_rows = extract_gates()
    base = assemble_base(fea, thickness_mm, params, criteria, gate_rows, mass, bom, estimate, motor)
    src = read_yaml(f"{OLD}/sources.yaml")
    src["sources"].update({key: value | {"accessed_on": DATE} for key, value in MOTOR_SOURCES.items()})
    src["local_sources"] = {
        "rear_fea": ["TASK.md", FRAME, FRAME_COST, "calc/T-1.9d/plate_fea/plate.py", *files],
        "front_fea": [FRONT_REFERENCE, f"{OLD}/plate_fea/plate.py"],
        "fatigue": ["calc/T-1.9/engineering.py#beam_screen", "ops/criteria/design_criteria.yaml#C-FAT-01",
                    "Budynas & Nisbett, Shigley's Mechanical Engineering Design, 10th ed., ch. 6, modified Goodman"],
        "motor_prices": list(MOTOR_SOURCES),
        "frozen_gate_input": ORIGINAL_PARAMS,
        "mass_and_estimate": [f"{OLD}/mass_tree.json", f"{OLD}/estimate.yaml", f"{OLD}/bom.yaml", FRAME_COST],
        "wear": WEAR,
    }
    result = dict(criteria_version=criteria_doc["version"], plate=fea, motor=motor,
                  mass={k: mass[k] for k in ("total_kg", "delta_kg", "reserve_kg", "changes")},
                  estimate={k: estimate[k] for k in ("cost_RUB", "cost_range_RUB", "cost_delta_vs_T19c_RUB",
                                                    "drive_comparison")}, gates=gate_rows)
    write_json(MASS, mass)
    write_yaml(BOM, bom)
    write_yaml(ESTIMATE, estimate)
    write_yaml(SOURCES, src)
    write_yaml("calc/T-1.9d/a2-0_base.yaml", base)
    write_json(RESULTS, result)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--params-only"]:
        prepare_params(float(sys.argv[2]) if len(sys.argv) > 2 else None)
    else:
        publish(sys.argv[1:])
