"""Generate inputs for independent calculations and the unchanged project gates."""

from copy import deepcopy
from math import pi, sqrt
from pathlib import Path

import yaml


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BASE = ROOT / "calc/T-2.10/params/params.a20_skeleton.yaml"


def load(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def write(path, data):
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def area_mm2(diameter_mm):
    return pi * diameter_mm**2 / 4


def params(variant, density_kg_m3, rod_mm=200, *, gate_input=False, priority=True):
    data = deepcopy(load(BASE))
    model = data["cycle_model"]
    main = data["main_cylinder"]
    model["process"]["bulk_density_kg_m3"] = density_kg_m3
    if priority:
        # Keep the skeleton loss solely for sensitivity. No qualifying
        # cartridge was established for this operating point.
        model["sequence"]["tail_oil_priority"]["hardware"]["source"] = (
            "Диагностический расчёт функции. 5 бар из T-2.10, паспортная точка отсутствует. "
            "Назначение изделия остановлено, см. sources.yaml#priority."
        )
    else:
        model["sequence"].pop("tail_oil_priority")
    fast_bore_mm = {"a_std": 110, "a_std.125": 125}.get(variant)
    if fast_bore_mm:
        # A fixed stem subtracts its area from the cap face. Preserve the
        # physical annulus by subtracting it from the equivalent rod area too.
        bore_mm, rod_mm = 280, 200
        stem_mm = 70
        effective_bore_mm = sqrt(bore_mm**2 - stem_mm**2)
        effective_rod_mm = sqrt(rod_mm**2 - stem_mm**2)
        rapid = model["rapid_pair"]
        rapid.update(count=1, bore_mm=fast_bore_mm, rod_mm=stem_mm)
        fast_cap_mm2, fast_rod_mm2 = map(area_mm2, (fast_bore_mm, stem_mm))
        valve_limits = {
            "rapid_feed_metering_L_min": (fast_rod_mm2, 0.42),
            "rapid_out_metering_L_min": (fast_cap_mm2, 0.42),
            "rapid_back_metering_L_min": (fast_cap_mm2 - fast_rod_mm2, 0.43),
        }
        for key, (section_mm2, speed_m_s) in valve_limits.items():
            model["valves"][key] = min(model["valves"][key], 0.06 * section_mm2 * speed_m_s)
        model["oil"]["cap_dead_L"] += 15 * (
            area_mm2(effective_bore_mm) - area_mm2(main["bore_mm"])
        ) / 1e6
    else:
        bore_mm = effective_bore_mm = 280
        effective_rod_mm = rod_mm
        # G-CYCLE has no input for these single-cylinder routes.
        physical = data.pop("cycle_model")
        for key in ("rapid_pair", "pump"):
            del physical[key]
        physical["tandem"] = load(HERE / "tandem.yaml")
        data["drive"]["pump_max_flow_L_min"] = physical["tandem"]["line_limit_L_min"]
        data["independent_cycle"] = physical

    p_cap_bar = main["nominal_force_N"] / (0.1 * area_mm2(effective_bore_mm) * main["eta"])
    main.update(bore_mm=effective_bore_mm, rod_mm=effective_rod_mm, p_work_bar=p_cap_bar)
    model["mechanics"]["main_rod_mm"] = effective_rod_mm
    priority_note = "чувствительность с приоритетом, картридж не подтверждён" if priority else "контроль без приоритета"
    data["description"] = f"T-2.9h {variant}, {density_kg_m3} кг/м³, {priority_note}"
    data["physical_main_cylinder"] = dict(bore_mm=bore_mm, rod_mm=rod_mm, stroke_mm=main["stroke_mm"])
    if fast_bore_mm:
        data["physical_main_cylinder"].update(fast_bore_mm=fast_bore_mm, fixed_rod_mm=stem_mm)
    if gate_input and fast_bore_mm:
        del data["physical_main_cylinder"]
    return data


if __name__ == "__main__":
    for variant in ("a_std", "a_std.125", "b"):
        for density_kg_m3 in (90, 160):
            suffix = "" if density_kg_m3 == 90 else ".160"
            write(HERE / "params" / f"params.{variant}{suffix}.yaml", params(variant, density_kg_m3, gate_input=True))

            if variant.startswith("a"):
                write(HERE / "params" / f"params.{variant}.no_priority{suffix}.yaml",
                      params(variant, density_kg_m3, gate_input=True, priority=False))
