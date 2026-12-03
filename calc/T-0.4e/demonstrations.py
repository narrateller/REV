"""Generate the three fixed A2-0 inputs and the +55 mm budget estimate."""

from copy import deepcopy
import json
from math import pi
from pathlib import Path

import yaml


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BASE = ROOT / "calc/T-1.9/params/params.a2-0.yaml"
EXTRA_TRAVEL_MM = 55.
FREEBOARD_MM = 5.
PRIORITY_DROP_BAR = 5.


def demonstration_inputs():
    base = yaml.safe_load(BASE.read_bytes())
    mechanics = base["cycle_model"]["mechanics"]
    _, roof_z_mm = base["chamber"]["section_mm"]
    park_z_mm = roof_z_mm + mechanics["shoe_travel_mm"]
    sources = yaml.safe_load((HERE / "sources.yaml").read_bytes())["sources"]
    overlap = {
        "enabled": True,
        "feed_inlet_top_z_mm": park_z_mm - FREEBOARD_MM,
        "inlet_geometry_source": (
            "T-1.9 report, «Цикл и допущения»: прежний порог z=312,407 мм "
            "принят верхом проёма для демонстрации. Фактический размер проёма требует чертежа."
        ),
        "shoe_park_z_mm": park_z_mm,
        "freeboard_mm": FREEBOARD_MM,
        "punch_top_z_mm": roof_z_mm,
        "punch_geometry_source": (
            "T-1.9 report, «Цикл и допущения»: пуансон в сечении 150 × 60 мм под "
            "плоскостью окна z=60 мм. Окно x=5…205 мм, ход прямолинейный."
        ),
        "interlocks": {
            "shoe_parked": "T-2.9g_interlocks.yaml: feed.conditions, shoe_mm <= 1, верхний датчик башмака",
            "feed_complete": (
                "T-2.9g_interlocks.yaml, feed.conditions, doser_ready. Для A2 требуется "
                "подтверждение завершения выдачи дозы и закрытия отсечки от дозатора в ПЛК"
            ),
            "main_home": "T-2.9g_interlocks.yaml: feed.conditions, ram_mm <= 1, датчик хода ГЦ",
            "gate_closed": "T-2.9g_interlocks.yaml: feed.conditions, gate_closed, концевик закрытия шибера",
        },
        "justification": [{key: row[key] for key in ("url", "accessed_on", "locator", "paraphrase_ru")}
                          for row in sources],
    }
    base["cycle_model"]["sequence"] = {"feed_overlap": overlap}
    yield "a2-0_overlap", deepcopy(base)

    base["cycle_model"]["sequence"]["tail_oil_priority"] = {
        "order": ["pre", "main", "gate"],
        "hardware": {
            "kind": "three_way_pressure_compensated_priority_valve",
            "location": "Приоритетный выход общей напорной линии питает подъём башмака, остаток идёт к ГЦ и шиберу",
            "pressure_drop_bar": PRIORITY_DROP_BAR,
            "source": "Расчётная уставка компенсатора 5 бар при рабочем расходе. Паспорт и стенд требуются.",
        },
    }
    yield "a2-0_overlap_pre", deepcopy(base)

    mechanics["shoe_travel_mm"] += EXTRA_TRAVEL_MM
    overlap["shoe_park_z_mm"] += EXTRA_TRAVEL_MM
    yield "a2-0_overlap_pre_h55", base


def h55_budget(params):
    costs = yaml.safe_load((ROOT / "calc/T-1.9/cost_inputs.yaml").read_bytes())
    width_mm, length_mm = params["precompaction"]["section_mm"]
    ram = params["precompaction"]["cylinder"]
    bore_mm, rod_mm = ram["bore_mm"], ram["rod_mm"]
    cap_mm2 = pi * bore_mm**2 / 4
    rod_mm2 = pi * rod_mm**2 / 4
    steel_kg_mm3 = 7850 / 1e9
    oil_kg_L = params["cycle_model"]["oil"]["density_kg_m3"] / 1000
    # Straight extensions of two mount straps and four 10 mm chamber walls.
    frame_area_mm2 = 2 * 120 * 15 + (width_mm + length_mm) * 2 * 10
    frame_kg = frame_area_mm2 * EXTRA_TRAVEL_MM * steel_kg_mm3
    # Optional longer cylinder if the existing stroke reserve is unavailable.
    barrel_od_mm = 120.
    cylinder_kg = (pi * barrel_od_mm**2 / 4 - cap_mm2 + rod_mm2) * EXTRA_TRAVEL_MM * steel_kg_mm3
    down_oil_L = cap_mm2 * EXTRA_TRAVEL_MM / 1e6
    up_oil_L = (cap_mm2 - rod_mm2) * EXTRA_TRAVEL_MM / 1e6
    inventory_kg = down_oil_L * oil_kg_L
    labor_EUR_h = costs["labor"]["EU_2025_EUR_h"] * costs["labor"]["shop_rate_multiplier"]
    overhead = 1 + costs["manufacturing_overhead_fraction"]

    def fabrication_EUR(mass_kg, name):
        row = costs["fabricated"][name]
        return mass_kg * (row["material_multiplier"] * costs["plate_EUR_kg"] + row["shop_h_kg"] * labor_EUR_h) * overhead

    frame_EUR = fabrication_EUR(frame_kg, "plain_weldment")
    cylinder_EUR = fabrication_EUR(cylinder_kg, "hydraulic_cylinders")
    inventory_EUR = inventory_kg * costs["purchased"]["oil"]["cost_EUR_kg"] * overhead
    return dict(extra_shoe_travel_mm=EXTRA_TRAVEL_MM, extra_down_oil_L=down_oil_L, extra_up_oil_L=up_oil_L,
                remaining_cylinder_stroke_mm=ram["stroke_mm"] - params["cycle_model"]["mechanics"]["shoe_travel_mm"],
                frame_kg=frame_kg, frame_EUR=frame_EUR, extra_oil_kg=inventory_kg, extra_oil_EUR=inventory_EUR,
                reused_cylinder_delta_kg=0., reused_cylinder_delta_EUR=0.,
                longer_cylinder_barrel_od_mm=barrel_od_mm, longer_cylinder_delta_kg=cylinder_kg,
                longer_cylinder_delta_EUR=cylinder_EUR,
                total_delta_kg=frame_kg + inventory_kg, total_delta_EUR=frame_EUR + inventory_EUR,
                total_with_longer_cylinder_delta_kg=frame_kg + inventory_kg + cylinder_kg,
                total_with_longer_cylinder_delta_EUR=frame_EUR + inventory_EUR + cylinder_EUR)


def main():
    (HERE / "params").mkdir(exist_ok=True)
    for name, params in demonstration_inputs():
        path = HERE / "params" / f"params.{name}.yaml"
        path.write_text(yaml.safe_dump(params, sort_keys=False, allow_unicode=True), encoding="utf-8", newline="\n")
    budget = json.dumps(h55_budget(params), indent=2, ensure_ascii=False)
    (HERE / "h55_budget.json").write_text(budget + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
