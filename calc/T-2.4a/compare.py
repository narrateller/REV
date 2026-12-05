"""Normalise the catalogue comparison and reprice the released frame allowance."""

import argparse
import json
from math import fsum, pi, prod
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def load_yaml(path):
    return yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))


def write_yaml(path, data):
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8", newline="\n")


def compare(frame_mass_kg):
    lbf_N = 4.4482216152605
    lb_kg = .45359237
    force_MN = 1.737
    reference_force_MN = 200 * 2000 * lbf_N / 1e6
    catalogues = [
        dict(model="Simplex ID20013", frame_type="H-frame", force_MN=reference_force_MN,
             mass_without_pump_lb=2984, cylinder_lb=440, complete_lb=3180,
             outer_base_front_width_in=50, colspan_in=None,
             sources=["simplex_press", "simplex_cylinder"]),
        dict(model="Power Team SPX20013D", frame_type="H-frame", force_MN=reference_force_MN,
             mass_without_pump_lb=3112, cylinder_lb=356, complete_lb=3276,
             opening_definition="Dimension G of the front view, clearance between the uprights", colspan_in=50,
             sources=["spx_press", "spx_cylinder"]),
    ]
    for row in catalogues:
        row["frame_and_bed_upper_kg"] = (row["mass_without_pump_lb"]-row["cylinder_lb"]) * lb_kg
        row["frame_and_bed_upper_kg_per_MN"] = row["frame_and_bed_upper_kg"] / row["force_MN"]
        row["complete_kg_per_MN"] = row["complete_lb"] * lb_kg / row["force_MN"]
        span_in = row.pop("colspan_in")
        row["colspan_mm"] = None if span_in is None else span_in * 25.4
        row["plate_thickness_mm"] = None
        row["ratio_pct"] = 100 * frame_mass_kg / force_MN / row["frame_and_bed_upper_kg_per_MN"]
    reference_kg_per_MN = fsum(row["frame_and_bed_upper_kg_per_MN"] for row in catalogues) / len(catalogues)
    catalogues.append(dict(model="FCP-160", frame_type="4 columns", force_MN=1.6,
                           complete_kg=7000, complete_kg_per_MN=7000/1.6, table_mm=[720,620],
                           frame_and_bed_upper_kg=None, plate_thickness_mm=None, colspan_mm=None,
                           sources=["fcp_press"]))
    allowed_class_kg = 1.15 * reference_kg_per_MN * force_MN
    return dict(analogues=catalogues, force_MN=force_MN, mean_H_frame_upper_kg_per_MN=reference_kg_per_MN,
                summary_basis="Раму с подвижным столом оценили сверху по массе комплектации без насоса и ГЦ. Остаток включает лебёдку, шкалу и крепёж. FCP-160 имеет опубликованную массу машины в сборе и в среднее рам не входит.",
                frame_kg_per_MN=frame_mass_kg/force_MN, class_ratio_pct=100*frame_mass_kg/force_MN/reference_kg_per_MN,
                frame_at_115_pct_kg=allowed_class_kg, saving_to_115_pct_kg=frame_mass_kg-allowed_class_kg,
                plate_thickness_over_column_centres=[200/460,155/460], column_centres_mm=[460,460],
                net_column_span_mm=460-76, column_nominal_MPa=force_MN*1e6/(4*pi*76**2/4),
                plate_mass_share_pct=100*(499.04750989028724 + 491.33086654091886)/frame_mass_kg)


def estimate():
    current = load_yaml("calc/T-1.9f/estimate.yaml")
    inherited = load_yaml("calc/T-1.9e/estimate.yaml")["frame_columns"]
    sources = load_yaml("calc/T-2.4a/sources.yaml")["procurement"]
    layout = load_yaml("design/layout.a20.yaml")
    rear_stock_mm = layout["bodies"]["RearPlate"]["shape"]["stock"]["box_mm"][3:]
    rear_stock_kg = prod(rear_stock_mm) * 7850e-9
    baseline_rear_delta_RUB = current["rows"][0]["delta_RUB"][1]
    baseline_frame_RUB = inherited["total_RUB"] + baseline_rear_delta_RUB
    metal = {row["part"]:dict(row) for row in inherited["metal"]}
    metal["rear_plate"].update(finished_kg=499.04750989028724, stock_kg=rear_stock_kg,
                               cost_RUB=rear_stock_kg*sources["plate200"]["RUB_t"]/1000,
                               source="plate200", note="Пропорциональная цена заготовки, если поставщик отпускает мерный остаток.")
    stock_round_kg = 4*1.04*pi*0.08**2/4*7850
    metal["columns"].update(finished_kg=146.68267002251105, stock_kg=stock_round_kg,
                             cost_RUB=stock_round_kg*sources["round40x"]["RUB_t"]/1000,
                             source="round40x", note="Чистая длина 1040 мм; припуск торцов и кратность резки открыты.")
    metal_cost_RUB = fsum(row["cost_RUB"] for row in metal.values())
    contractor_RUB = fsum(row["cost_RUB"] for row in inherited["contractor"])
    washer_hardening_lot_RUB = sources["washer_hardening"]["minimum_order_RUB"]
    subtotal_RUB = metal_cost_RUB + inherited["shop_cost_RUB"] + contractor_RUB + washer_hardening_lot_RUB
    delta_RUB = subtotal_RUB - baseline_frame_RUB
    scenario_upper_RUB = current["cost_range_RUB"][1] + delta_RUB
    BP500_RUB = current["used_BP500_range_RUB"][0]
    full_sheet_kg = 200*2000*3000*7850e-9
    full_sheet_extra_RUB = (full_sheet_kg-rear_stock_kg)*sources["plate200"]["RUB_t"]/1000
    return dict(currency="RUB", baseline="calc/T-1.9f/estimate.yaml", baseline_frame_RUB=baseline_frame_RUB,
                baseline_machine_range_RUB=current["cost_range_RUB"], frame_priced_subtotal_RUB=subtotal_RUB,
                priced_delta_RUB=delta_RUB, machine_priced_range_RUB=[value+delta_RUB for value in current["cost_range_RUB"]],
                machine_upper_priced_scenario_RUB=scenario_upper_RUB, BP500_used_low_RUB=BP500_RUB,
                priced_reserve_RUB=BP500_RUB-scenario_upper_RUB, full_sheet_kg=full_sheet_kg,
                full_sheet_extra_RUB=full_sheet_extra_RUB,
                upper_full_sheet_scenario_RUB=scenario_upper_RUB+full_sheet_extra_RUB,
                frame_cost_RUB=None, machine_cost_max_RUB=None, stock=metal,
                shop=dict(cutting_h=inherited["cutting_h"], welding_h=inherited["welding_h"],
                          together_RUB=inherited["shop_cost_RUB"], source="shop"),
                contractor=inherited["contractor"], washer_hardening_lot_RUB=washer_hardening_lot_RUB,
                open_rows=["Цена и минимальная партия сертифицированного листа 200 мм",
                           "Цена 8 специальных гаек М72×4 с опорой ≥109 мм при принятом маршруте",
                           "Фактическая цена закалки 8 шайб и партии, 4 рыма, 4 анкера, окончательные швы и опоры",
                           "Стоимость монтажа и проверки преднатяга по окончательному маршруту"])


def lightening(layout, reference):
    t_rear_mm, _, plate_height_mm = layout["bodies"]["RearPlate"]["shape"]["stock"]["box_mm"][3:]
    t_front_mm = layout["bodies"]["FrontPlate"]["shape"]["stock"]["box_mm"][3]
    saddle_width_mm = layout["bodies"]["BaseFrame"]["shape"]["compound"][1]["box_mm"][4]
    plate_width_mm = layout["bodies"]["FrontPlate"]["shape"]["stock"]["box_mm"][4]
    cut_leg_mm = 80
    lost_support_width_mm = 2*cut_leg_mm - (plate_width_mm-saddle_width_mm)
    cut_mass_kg = 4*(cut_leg_mm**2/2)*(t_rear_mm+t_front_mm)*7850e-9
    return dict(cuts_per_plate=4, cut_leg_mm=cut_leg_mm, cut_estimate_kg=cut_mass_kg,
                cut_estimate_delta_RUB=reference["delta_RUB"], plate_height_mm=plate_height_mm,
                saddle_width_mm=saddle_width_mm, lost_support_width_mm=lost_support_width_mm,
                lost_rear_support_area_mm2=t_rear_mm*lost_support_width_mm,
                lost_front_support_area_mm2=t_front_mm*lost_support_width_mm,
                corner_cut_granted=False, confirmed_kg=0., confirmed_delta_RUB=0.)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mass", type=Path, default=HERE / "mass.json")
    args = parser.parse_args()
    frame_mass_kg = json.loads(args.mass.read_text(encoding="utf-8"))["frame_mass_kg"]
    class_result = compare(frame_mass_kg)
    reserves = load_yaml("calc/T-1.9f/mass_reserves.yaml")["rows"]
    previous = next(row for row in reserves if row["item"].startswith("Рама: внешние углы"))
    class_result["lightening"] = lightening(load_yaml("design/layout.a20.yaml"), previous)
    write_yaml(HERE / "class_compare.yaml", class_result)
    write_yaml(HERE / "estimate.yaml", estimate())


if __name__ == "__main__":
    main()
