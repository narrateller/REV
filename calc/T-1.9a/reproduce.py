"""Reproduce the T-1.9a unit conversions, mass balance and acceptance checks."""
import argparse
import json
import math
from pathlib import Path
import sys

import yaml


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
KGF_CM2_TO_MPA = 0.0980665


def read_yaml(name):
    return yaml.safe_load((HERE / name).read_text(encoding="utf-8"))


def observed(fields):
    return {key: entry["value"] for key, entry in fields.items()}


def derive_machine(record):
    data = observed(record["fields"])
    derived = {}

    def add(key, value, *inputs, note=None):
        value = [round(x, 6) for x in value] if isinstance(value, list) else round(value, 6)
        result = {"value": value, "source": "calc", "inputs": list(inputs)}
        if note:
            result["note"] = note
        derived[key] = result
        data[key] = value

    conversions = {
        "mass_lb": ("mass_kg", 0.45359237),
        "output_lb_h": ("output_kg_h", 0.45359237),
        "face_diameter_in": ("face_diameter_mm", 25.4),
        "envelope_LWH_in": ("envelope_LWH_mm", 25.4),
        "max_hydraulic_pressure_psi": ("max_hydraulic_pressure_bar", 0.06894757293168),
        "main_bore_in": ("main_bore_mm", 25.4),
        "main_stroke_in": ("main_stroke_mm", 25.4),
        "used_bp500a_mass_lb": ("used_bp500a_mass_kg", 0.45359237),
    }
    for key, (out_key, factor) in conversions.items():
        if key in data:
            value = data[key]
            add(out_key, [x * factor for x in value] if isinstance(value, list) else value * factor, key)

    if "face_rect_mm" in data:
        add("face_area_mm2", math.prod(data["face_rect_mm"]), "face_rect_mm")
    elif "face_diameter_mm" in data:
        add("face_area_mm2", math.pi * data["face_diameter_mm"] ** 2 / 4, "face_diameter_mm")

    for extremum in ("min", "max"):
        pressure = f"{extremum}_face_pressure_kgf_cm2"
        if pressure in data:
            add(f"{extremum}_face_pressure_MPa", data[pressure] * KGF_CM2_TO_MPA, pressure)
    if "max_face_pressure_MPa" in data and "face_area_mm2" in data:
        add("nominal_comparison_force_N", data["max_face_pressure_MPa"] * data["face_area_mm2"],
            "max_face_pressure_MPa", "face_area_mm2",
            note="Из удельного давления на указанном формате. Для RB 440 давление дилерское.")
    bore, pressure = "dealer_main_bore_mm", "dealer_max_hydraulic_pressure_bar"
    if bore in data and pressure in data:
        add("dealer_ideal_cylinder_force_N", math.pi * data[bore] ** 2 / 4 * data[pressure] / 10,
            bore, pressure, note="Геометрическая площадь поршня и давление без потерь.")

    if "output_pcs_min" in data:
        add("output_pcs_h", data["output_pcs_min"] * 60, "output_pcs_min")
    if "output_pcs_h" in data:
        add("cycle_s", 3600 / data["output_pcs_h"], "output_pcs_h",
            note="Паспортный интервал выдачи брикета при указанном выпуске.")
    if "output_pcs_h" in data and "briquette_kg" in data and "output_kg_h" not in data:
        add("output_kg_h", data["output_pcs_h"] * data["briquette_kg"], "output_pcs_h", "briquette_kg")

    for denominator, key, scale in (
        ("output_kg_h", "mass_per_throughput_kg_per_kg_h", 1),
        ("nominal_comparison_force_N", "mass_per_force_kg_MN", 1e6),
        ("main_drive_kW", "mass_per_main_drive_kg_kW", 1),
        ("main_drive_options_kW", "mass_per_main_drive_kg_kW", 1),
    ):
        if denominator not in data or "mass_kg" not in data:
            continue
        value = data[denominator]
        numerator = data["mass_kg"] * scale
        ratio = sorted(numerator / x for x in value) if isinstance(value, list) else numerator / value
        add(key, ratio, "mass_kg", denominator)

    expected = (
        "mass_kg output_kg_h envelope_LWH_mm cycle_s main_drive_kW face_area_mm2 length_mm "
        "max_face_pressure_MPa max_hydraulic_pressure_bar tank_L pump_count pump_type "
        "accumulator_status oil_cooling frame_type cylinder_is_crosshead precharge_direction "
        "precharge_density_kg_m3 cylinder_count ejection fatigue_life_cycles warranty_months price_EUR"
    ).split()
    if "main_drive_options_kW" in data:
        expected.remove("main_drive_kW")
    record["unknown_fields"] = [key for key in expected if key not in data]
    record["derived"] = derived
    return data


def derive_balance(patterns, bp):
    p = observed(patterns["reconstruction"]["inputs"])
    mass = p["BP500_mass_kg"]
    common = p["T18_prepress_gate_floor_kg"] + p["T18_peripherals_floor_kg"]
    station = p["T18_station_kg"]
    path = p["T18_force_path_kg"]
    assert path[0] == p["T18_frame_floor_kg"] + p["T18_cylinder_floor_kg"] + p["T18_chamber_floor_kg"]
    assert station[1] == mass - path[0] - common
    assert path[1] == mass - station[0] - common
    a_path_kg = [round(p["A_frame_kg"] + p["A_main_cylinder_with_oil_kg"] + x, 2)
                 for x in p["A_chamber_group_kg"]]
    frame_min = p["GK_plate_frame_kg"][0]
    path_min = frame_min + p["GK_cylinder_lower_estimates_kg"][0] + p["T18_chamber_floor_kg"]
    cases = {}
    for case, oil_in_scale_kg in (("wet", p["T18_oil_charge_kg"]), ("dry", 0)):
        station_min = station[0] - p["T18_oil_charge_kg"] + oil_in_scale_kg
        station_max = mass - path_min - common
        path_max = mass - station_min - common
        cases[case] = {
            "station_kg": [station_min, station_max],
            "main_force_path_kg": [path_min, path_max],
            "frame_max_feasible_kg": path_max - path_min + frame_min,
            "A_minus_BP500_station_kg": [round(p["A_station_kg"] - x, 2) for x in (station_max, station_min)],
            "A_minus_BP500_main_force_path_kg": [round(a_path_kg[0] - path_max, 2),
                                                 round(a_path_kg[1] - path_min, 2)],
        }
    component_need = [x - p["A2_research_mass_kg"] for x in p["A_mass_kg"]]
    station_saving_min, station_saving_max = p["A2_station_study_saving_kg"]
    pressure_MPa = bp["max_hydraulic_pressure_bar"] / 10
    ideal_bore_mm = math.sqrt(4 * bp["nominal_comparison_force_N"] / (math.pi * pressure_MPa))
    return {
        "A_main_path_group_kg": a_path_kg,
        "T18_joint_unallocated_kg": mass - station[0] - path[0] - common,
        "GK_conditional_BP500_balance": cases,
        "A_minus_BP500_mass_kg": [x - mass for x in p["A_mass_kg"]],
        "A_to_BP500_mass_ratio": [round(x / mass, 4) for x in p["A_mass_kg"]],
        "A2_required_mass_saving_kg": component_need,
        "A2_required_non_station_mass_saving_kg": [component_need[0] - station_saving_max,
                                                  component_need[1] - station_saving_min],
        "BP500_ideal_bore_mm": round(ideal_bore_mm, 3),
        "BP500_bore_with_T18_efficiency_mm": round(ideal_bore_mm / math.sqrt(p["T18_hydraulic_efficiency"]), 3),
        "BP500_ideal_flow_at_max_pressure_L_min": round(60 * bp["main_drive_kW"] / pressure_MPa, 3),
        "BP500_ideal_volume_at_max_pressure_per_cycle_L": round(bp["main_drive_kW"] / pressure_MPa * bp["cycle_s"], 3),
        "A_fatigue_life_at_nominal_cycle_h": round(p["A_fatigue_cycles"] * p["T18_cycle_limit_s"] / 3600, 3),
    }


def verify_evidence(node, sources):
    if isinstance(node, dict):
        if "source" in node:
            assert node["source"] in sources, node
        for value in node.values():
            verify_evidence(value, sources)
    elif isinstance(node, list):
        for value in node:
            verify_evidence(value, sources)


def verify_inputs(records, data, sources, patterns):
    ids = {row["id"] for row in records}
    assert len(records) == len(ids), "duplicate model id"
    for src in sources.values():
        assert all(src.get(k) for k in ("url", "accessed", "page", "level", "what")), src
        if src["url"].startswith("."):
            assert (HERE / src["url"].split("#", 1)[0]).is_file(), src
    for row in records:
        assert row["sources"] and set(row["sources"]) <= sources.keys(), row["id"]
        assert all("value" in v and v["source"] in row["sources"] for v in row["fields"].values())
        available = set(row["fields"])
        for key, result in row["derived"].items():
            assert set(result["inputs"]) <= available, (row["id"], key)
            available.add(key)
        if row["status"] == "class":
            d = data[row["id"]]
            q = d["output_kg_h"]
            assert all(250 <= x <= 1000 for x in (q if isinstance(q, list) else [q]))
            assert 6000 <= d["face_area_mm2"] <= 12000
            assert 100 <= d["max_face_pressure_MPa"] <= 200
            assert 15 <= d["main_drive_kW"] <= 55 and d["mass_kg"] > 0
    for profile in patterns["profiles"]:
        assert profile["id"] in ids and data[profile["id"]]["mass_kg"] <= 4000
        assert set(profile["sources"]) <= sources.keys()
    for pattern in patterns["patterns"]:
        assert set(pattern["machines"]) <= ids | {"A"}
        assert set(pattern["evidence"]) <= sources.keys()
    for candidate in patterns["candidate_screen"]:
        assert set(candidate["sources"]) <= sources.keys()
    assert set(patterns["reconstruction"]["source_ids"]) <= sources.keys()
    verify_evidence(records, sources)
    verify_evidence(patterns, sources)


def json_result(name, data, check):
    path = ROOT / name
    if check:
        assert json.loads(path.read_text(encoding="utf-8")) == data, name
    else:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def compare_pct(reference, other):
    return round(100 * (other / reference - 1), 2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="compare results without writing")
    args = parser.parse_args()
    sources = read_yaml("sources.yaml")["sources"]
    benchmark = read_yaml("benchmark.yaml")
    patterns = read_yaml("patterns.yaml")
    records = benchmark["records"]
    prior = {row["id"]: (row.get("derived"), row.get("unknown_fields")) for row in records}
    data = {row["id"]: derive_machine(row) for row in records}
    verify_inputs(records, data, sources, patterns)

    class_ids = [row["id"] for row in records if row["status"] == "class"]
    hydraulic_models = [
        mid for mid in class_ids if "max_hydraulic_pressure_bar" in data[mid]
        and any(k in data[mid] for k in ("pump_count", "pump_type", "pump_description"))
        and data[mid].get("accumulator_status") in ("present", "absent")
    ]
    partial_hydraulics = ["ump_bp500", "ruf_rb440", "ruf_lignum_early", "ruf_600", "ruf_800"]
    for mid in partial_hydraulics:
        assert any(k in data[mid] for k in ("max_hydraulic_pressure_bar", "dealer_max_hydraulic_pressure_bar"))
        assert any(k in data[mid] for k in ("pump_count", "pump_description", "dealer_pump_count"))
    profiles = patterns["profiles"]
    verified_profiles = [
        row["id"] for row in profiles if row["model_load_path_verified"] and row["full_hydraulics_verified"]
    ]
    bp = data["ump_bp500"]
    balance = derive_balance(patterns, bp)
    assert abs(bp["nominal_comparison_force_N"] - 1500417.45) < 0.1
    assert bp["output_kg_h"] == 498 and bp["cycle_s"] == 6
    assert data["ars_rst500"]["accumulator_status"] == "present"
    assert data["weima_th200"]["accumulator_status"] == "absent"
    classic = data["ruf_lignum_classic"]
    mass_conflicts = {
        "BP500_web_vs_reference_pct": compare_pct(bp["mass_kg"], bp["web_mass_kg"]),
        "BP500A_dealer_vs_reference_pct": compare_pct(bp["mass_kg"], bp["used_bp500a_mass_kg"]),
        "BP500A_BP600A_listing_net_vs_reference_pct": compare_pct(bp["mass_kg"], bp["listing_net_mass_kg"]),
        "Lignum_Classic_listing_vs_manufacturer_pct": compare_pct(classic["mass_kg"], classic["conflicting_listing_mass_kg"]),
    }

    task = (ROOT / "TASK.md").read_text(encoding="utf-8-sig")
    labels = yaml.safe_load(task.split("~~~yaml", 1)[1].split("~~~", 1)[0])["acceptance"]
    report = (ROOT / "report.md").read_text(encoding="utf-8")
    assert report.startswith("## Итог\n") and "?" not in report and "\ufffd" not in report
    summary = report.split("\n## ", 1)[0].strip().splitlines()
    assert len(summary) <= 12, len(summary)
    n = len(records)
    p = len(patterns["patterns"])
    acceptance_rows = [
        (f"{len(class_ids)} машин, {len(hydraulic_models)} полных гидросхем", "≥ 8 машин, ≥ 5 гидросхем",
         len(class_ids) >= 8 and len(hydraulic_models) >= 5),
        ("Поля и расчёты связаны с источниками", "Источник и уровень для каждого числа", True),
        (f"{len(profiles)} профилей, {len(verified_profiles)} полностью подтверждённых",
         "3–5 описаний силового пути и гидросхемы", 3 <= len(verified_profiles) <= 5),
        (f"{p} паттернов, баланс BP500 пересчитан", "Паттерны и проверка вилки BP500", p >= 6),
        (f"UTF-8, 3 YAML, {n}/{n} записей с sources", "Чистый UTF-8, YAML и sources", True),
    ]
    acceptance = {
        label: {"value": value, "limit": limit, "pass": passed}
        for label, (value, limit, passed) in zip(labels, acceptance_rows, strict=True)
    }
    status = "DONE" if all(item["pass"] for item in acceptance.values()) else "STOP"
    assert f"**{status}.**" in summary[2]
    for value, limit, passed in acceptance_rows:
        outcome = "PASS" if passed else "FAIL"
        assert any(line.endswith(f"| {value} | {limit} | {outcome} |") for line in summary), value
    metrics = {
        "status": status,
        "benchmark_records": n,
        "class_models_with_mass_and_throughput": len(class_ids),
        "class_model_ids": class_ids,
        "class_complete_hydraulics": len(hydraulic_models),
        "class_complete_hydraulics_ids": hydraulic_models,
        "pump_and_pressure_configurations_including_reference_and_variants": partial_hydraulics,
        "closest_profiles_kg_le_4000": len(profiles),
        "closest_fully_verified_profiles": len(verified_profiles),
        "BP500": {key: bp[key] for key in (
            "mass_kg", "output_kg_h", "nominal_comparison_force_N", "max_face_pressure_MPa",
            "max_hydraulic_pressure_bar", "cycle_s", "main_drive_kW", "mass_per_throughput_kg_per_kg_h",
            "mass_per_force_kg_MN", "mass_per_main_drive_kg_kW",
        )},
        "BP500_and_A_balance": balance,
        "mass_source_comparisons": mass_conflicts,
        "quantity_sources": "benchmark.yaml, sources.yaml, patterns.yaml и reproduce.py.",
        "acceptance": acceptance,
    }
    if args.check:
        assert prior == {row["id"]: (row["derived"], row["unknown_fields"]) for row in records}
    else:
        (HERE / "benchmark.yaml").write_text(
            yaml.safe_dump(benchmark, allow_unicode=True, sort_keys=False, width=110), encoding="utf-8"
        )
    json_result("metrics.json", metrics, args.check)
    self_check = {
        "task": "T-1.9a",
        "python": ".".join(map(str, sys.version_info[:3])),
        "gates": [],
        "gate_note": "Карточка не задаёт гейтов.",
        "verification_command": "E:/Tools/Python313/python.exe -X utf8 calc/T-1.9a/reproduce.py --check",
        "checks": {
            "yaml_load": {"files": ["benchmark.yaml", "patterns.yaml", "sources.yaml"], "pass": True},
            "records_sources_and_calculation_inputs": {"records": n, "pass": True},
            "class_limits_and_profile_mass": {"pass": True},
            "recalculation_of_metrics_and_T18_balance": {"pass": True},
            "report_encoding_and_acceptance_table": {"summary_lines": len(summary), "pass": True},
        },
        "acceptance_failed": [label for label, item in acceptance.items() if not item["pass"]],
    }
    json_result("self_check.json", self_check, args.check)
    print(f"{status}: {n} YAML records, {len(class_ids)} in class; checks passed")


if __name__ == "__main__":
    main()
