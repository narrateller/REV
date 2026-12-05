"""Compare four-column duty and report bounds where publishers omit frame mass."""

import json
from math import pi
from pathlib import Path

import yaml


HERE = Path(__file__).resolve().parent
FORCE_N = 1_737_000
ANALOGUES = (
    dict(model="ГП4К-160, исполнение 1270 × 1000", force_N=1_600_000, overall_kg=4000,
         clearance_mm=[1000, 730], column_OD_mm=95, thickness_mm=None, scope="пресс без отдельной гидростанции",
         url="https://eng.18ps.ru/upload/uf/c39/prays-2025.pdf#page=2", page="Прайс 2025, PDF с. 2–3, 2-й столбец"),
    dict(model="Hidralmac PH4C 160T", force_N=160_000*9.80665, overall_kg=7000,
         clearance_mm=None, column_OD_mm=160, thickness_mm=None, scope="машина, около 7 т",
         url="https://www.werktuigen.com/hidralmac-viers%C3%A4ulenpresse/wt-483-7626",
         page="Карточка машины 2016 г., Description, стол 1200 × 800 мм"),
)


def main():
    mass = json.loads((HERE / "mass.json").read_text(encoding="utf-8"))
    frame_kg = mass["frame_mass_kg"]
    force_N = FORCE_N
    own_kg_MN = frame_kg/(force_N/1e6)
    own_stress_MPa = force_N/(pi*76**2)
    ratios = []
    for data in ANALOGUES:
        analogue = dict(data)
        stress_MPa = data["force_N"]/(pi*data["column_OD_mm"]**2)
        kg_MN = data["overall_kg"]/(data["force_N"]/1e6)
        ratios.append(dict(analogue, nominal_F_over_4A_MPa=stress_MPa, whole_press_kg_MN=kg_MN,
                           A20_stress_ratio_pct=100*own_stress_MPa/stress_MPa,
                           A20_normalized_frame_mass_ratio_lower_bound_pct=100*own_kg_MN/kg_MN,
                           analogue_frame_kg=None, analogue_frame_kg_MN=None,
                           analogue_frame_kg_where_A20_reaches_115_pct=own_kg_MN*(data['force_N']/1e6)/1.15,
                           inferred_column_centres_mm=([dim+data['column_OD_mm'] for dim in data['clearance_mm']]
                                                       if data['clearance_mm'] is not None else None)))
    front_displacement_mm = .14849  # plate.py, first round, 5 mm.
    thickness_mm = 155
    required_mm = thickness_mm*(front_displacement_mm/.15)**(1/3)
    own_plate_mass_kg = sum(row["cad_kg"] for key, row in mass["rows"].items() if key.endswith("_plate"))
    report = dict(accessed_on="2026-12-05", A20=dict(frame_kg=frame_kg, frame_kg_MN=own_kg_MN, force_N=force_N,
        nominal_F_over_4A_MPa=own_stress_MPa, column_OD_mm=76, center_distance_mm=[460, 460],
        clear_distance_mm=[384, 384], rear_t_mm=200, front_t_mm=thickness_mm,
        rear_t_over_center_distance=200/460, front_t_over_center_distance=thickness_mm/460,
        plate_share_pct=100*own_plate_mass_kg/frame_kg,
        front_deflection_screen_mm=front_displacement_mm, front_deflection_limit_mm=.15,
        front_stiffness_kN_mm=force_N/1000/front_displacement_mm,
        limiting_front_thickness_t_cubed_screen_mm=required_mm),
        analogues=ratios, class_ratio_pct=None,
        reference_H_press=dict(ratio_pct=126.57, interpretation="Сравнение круга 1 со станинами другого типа"),
        stiffness_method_source=dict(authors="Клинков и др., ТГТУ", section="Раздел 2, формулы 2.1–2.2",
                                     url="https://www.tstu.ru/book/elib/pdf/2011/klinkov.pdf#page=19"),
        note="По аналогам опубликованы общая масса и диаметры, масса рам и толщина траверс отсутствуют. "
             "Доли от нормированной массы машин дают нижние границы отношения рама/рама. "
             "F/(4A) приведено как единый индекс без преднатяга и без предположения о силовой функции направляющих.")
    (HERE/"class_compare.yaml").write_text(yaml.safe_dump(report, allow_unicode=True, sort_keys=False), encoding="utf-8")


if __name__ == "__main__":
    main()
