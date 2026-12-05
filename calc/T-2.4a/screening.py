"""Round-two lifting, mass changes and budgetary estimate."""

from math import pi, sqrt
from pathlib import Path

import yaml

from compare import estimate as round_one_estimate


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
STEEL_KG_MM3 = 7850e-9


def lift_screen(machine_limit_kg):
    gravity_m_s2 = 9.80665
    vertical_per_eye_N = machine_limit_kg*gravity_m_s2/2
    pull_per_eye_N = sqrt(2)*vertical_per_eye_N
    wll_N = 5.3*1000*gravity_m_s2
    # 90-degree WLL bounds 45 degrees. Plate thread screen includes the maximum
    # external catalogue eye height as the overturning lever about the flange.
    threaded_mm, pitch_mm, inner_circle_mm = 35, 3.5, 27.73
    shear_area_mm2 = pi*inner_circle_mm*(threaded_mm-2*pitch_mm)/2
    stud_uplift_N = vertical_per_eye_N*(1+96.5/33)
    thread_von_mises_MPa = sqrt(3)*stud_uplift_N/shear_area_mm2
    bearing_MPa = vertical_per_eye_N/(inner_circle_mm*(threaded_mm-2*pitch_mm))
    return dict(load_basis_kg=machine_limit_kg, effective_legs=2, angle_to_vertical_deg=45,
                per_eye_N=pull_per_eye_N, single_eye_WLL_90deg_N=wll_N, rating_ratio=wll_N/pull_per_eye_N,
                plate_thread_uplift_N=stud_uplift_N, plate_thread_approx_MPa=thread_von_mises_MPa,
                plate_thread_static_screen=265/thread_von_mises_MPa, plate_bearing_MPa=bearing_MPa,
                plate_bearing_static_screen=265/bearing_MPa, installed_thread_mm=threaded_mm,
                ligament_to_column_bore_mm=970-40-(880+41),
                limitations="Рым съёмный. Углы вывода строп, центр масс подъёмной сборки и фактическое резьбовое гнездо требуют КД.")


def lightening_screen(base, mass):
    corner_leg_mm = 80
    corner_mass_kg = 4*corner_leg_mm**2/2*(155+200)*STEEL_KG_MM3
    smallest_normal_mm = (110+90-corner_leg_mm)/sqrt(2)
    return dict(confirmed_kg=0.,
        corners=dict(candidate_reduction_kg=corner_mass_kg, projected_delta_RUB=2800,
                     initial_seating_width_mm=base["bearing_width_mm"],
                     remaining_seating_width_mm=base["bearing_width_after_plate_corner_cuts_mm"],
                     front_washer_OD_mm=170, washer_clearance_to_cut_mm=smallest_normal_mm-85,
                     bearing_width_reduction_pct=100*(1-base["bearing_width_after_plate_corner_cuts_mm"]/base["bearing_width_mm"]),
                     manufacture="Восемь прямолинейных срезов, оценка T-1.9f. Геометрия эскиза без срезов.",
                     status="REJECTED"),
        pockets=dict(candidate_reduction_kg=12.246, projected_delta_RUB=2800,
                     required_height_mm=base["pocket_height_required_mm"], available_height_mm=base["cheek_height_mm"],
                     max_kg_with_zero_ligament=base["pocket_max_theoretical_kg"],
                     manufacture="Дополнительные контуры резки и зачистка. Путь между опорами разрывается.", status="REJECTED"),
        base_CAD_delta_kg=mass["rows"]["frame.base_and_mounts"]["delta_kg"],
        base_note="Разница между эскизным сварным основанием и эквивалентной квотой скелета. В резерв не зачтена.")


def front_stiffness_gap(deflection_mm, limit_mm, spring_deflection_mm, mass):
    thickness_mm = 155.
    excess_mm = deflection_mm-limit_mm
    kg_per_mm = mass["rows"]["frame.front_plate"]["reference_kg"]/thickness_mm
    thickness_all_bending_mm = thickness_mm*(deflection_mm/limit_mm)**(1/3)
    contact_increment_mm = deflection_mm-spring_deflection_mm
    thickness_fixed_contact_mm = thickness_mm*(spring_deflection_mm/(limit_mm-contact_increment_mm))**(1/3)
    added_mass_kg = (thickness_all_bending_mm-thickness_mm)*kg_per_mm
    return dict(excess_mm=excess_mm, required_stiffness_increase_pct=100*excess_mm/limit_mm,
                minimum_bending_only_thickness_screen_mm=thickness_all_bending_mm,
                minimum_bending_only_added_kg=added_mass_kg,
                frame_if_added_kg=mass["frame_mass_kg"]+added_mass_kg,
                remaining_budget_kg=mass["frame_budget_kg"]-mass["frame_mass_kg"],
                thickness_at_fixed_contact_increment_screen_mm=thickness_fixed_contact_mm,
                added_kg_at_fixed_contact_increment=(thickness_fixed_contact_mm-thickness_mm)*kg_per_mm,
                scope="Масштабирование по t³. Граничные условия и посадки в CAD без изменений. Толщина относится к решению ГК.")


def estimate(mass, purchased):
    result = round_one_estimate()
    sheets = result["stock"]
    shop_data = yaml.safe_load((ROOT/"calc/T-1.9e/estimate.yaml").read_text(encoding="utf-8"))["frame_columns"]
    parts = {item["id"]: item for item in purchased["items"]}
    lift = parts["swivel_lifting_point"]["price_reference"]
    anchor = parts["floor_anchor"]["price_reference"]
    washer_kg = mass["rows"]["frame.nuts_and_washers"]["delta_kg"]
    washer_allowance = sheets["nuts_and_washers"]["cost_RUB"]/sheets["nuts_and_washers"]["finished_kg"]
    base_delta_kg = mass["rows"]["frame.base_and_mounts"]["delta_kg"]
    base_allowance = sheets["base_and_mounts"]["cost_RUB"]/sheets["base_and_mounts"]["finished_kg"]
    base_credit_RUB = base_delta_kg*base_allowance
    sleeve_delta_kg = mass["rows"]["frame.sleeves"]["cad_kg"]-sheets["sleeves"]["finished_kg"]
    sleeve_allowance = sheets["sleeves"]["cost_RUB"]/sheets["sleeves"]["finished_kg"]
    # Added preparation, four closing plates and welded seams. Existing
    # operations use the inherited project rates per hour.
    average_shop_RUB_h = shop_data["shop_cost_RUB"]/(shop_data["cutting_h"]+shop_data["welding_h"])
    changes = [
        dict(item="Четыре передние шайбы увеличенного сечения, металл", delta_RUB=washer_kg*washer_allowance,
             source="T-1.9e, удельная строка заготовок гаек и шайб"),
        dict(item="Разница металла сварного основания", delta_RUB=base_credit_RUB,
             source="CAD и удельная строка заготовок основания T-1.9e"),
        dict(item="Удлинение втулок с 470 до 561 мм", delta_kg=sleeve_delta_kg,
             delta_RUB=sleeve_delta_kg*sleeve_allowance,
             source="Фактическая масса T-2.10 и удельная строка трубчатых заготовок T-1.9e"),
        dict(item="Четыре торцевые стенки; подготовка и сварка", added_h=2, delta_RUB=2*average_shop_RUB_h,
             source="Бюджетное допущение 0,5 нормочаса на стенку; средняя ставка T-1.9e"),
        dict(item="Обработка увеличенных шайб", added_h=1, delta_RUB=2500,
             source="Бюджетное допущение +0,25 нормочаса на шайбу, тариф токарных работ T-1.9e"),
        dict(item="Четыре гнезда рымов и расточки", added_h=1, delta_RUB=3200,
             source="Бюджетное допущение +0,25 нормочаса на гнездо, тариф плит T-1.9e"),
        dict(item="Четыре поворотных рыма", delta_RUB=4*lift["RUB_each"], source=lift["url"], date="2024"),
        dict(item="Четыре анкера, покупная упаковка 5 шт.", delta_RUB=anchor["pack_RUB"],
             source=anchor["url"], date=purchased["accessed_on"]),
    ]
    sum_RUB = sum(row["delta_RUB"] for row in changes)
    new_upper_RUB = result["machine_upper_priced_scenario_RUB"]+sum_RUB
    for key in ("sleeves","base_and_mounts","nuts_and_washers"):
        source = sheets[key].copy()
        reference_kg = source["finished_kg"]
        new_kg = mass["rows"][f"frame.{key}"]["cad_kg"]
        sheets[key].update(finished_kg=new_kg, stock_kg=source["stock_kg"]*new_kg/reference_kg,
                           cost_RUB=source["cost_RUB"]*new_kg/reference_kg,
                           previous_finished_kg=reference_kg)
    for key in ("rear_plate","front_plate","columns"):
        sheets[key]["finished_kg"] = mass["rows"][f"frame.{key}"]["cad_kg"]
    result.update(cost_type="Оценка порядка, мерный отрез, до RFQ",
                  r1_changes=changes, round1_to_round2_delta_RUB=sum_RUB,
                  frame_cost_RUB=result["frame_priced_subtotal_RUB"]+sum_RUB,
                  machine_cost_max_RUB=new_upper_RUB,
                  round2_machine_range_RUB=[x+sum_RUB for x in result["machine_priced_range_RUB"]],
                  round2_delta_vs_T19f_RUB=new_upper_RUB-result["baseline_machine_range_RUB"][1],
                  priced_reserve_RUB=result["BP500_used_low_RUB"]-new_upper_RUB,
                  risk_full_sheet_machine_upper_RUB=new_upper_RUB+result["full_sheet_extra_RUB"])
    result["open_rows"] += ["Фактические цены сертифицированного мерного листа 155/200 мм, габарит поставки и припуски",
                            "Проверить цену H-Lift, монтажные нагрузки и замену анкера по результату КЭ"]
    return result
