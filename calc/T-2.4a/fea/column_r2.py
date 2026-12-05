"""M72×4 stack, r8 relief and analytical component checks for round 2."""

import argparse
import json
from math import pi, sqrt
from pathlib import Path

from scipy.integrate import quad
import yaml

from joints import E_MPa, HERE, ROOT, area_mm2, groove_kt, joints
from plates import fatigue_margin, technological_size_factor
import numpy as np


ROOT_DIAMETER_MM = 66.3  # DIN 76-1 relation for P=4, used as existing relief trial datum.
RADIUS_MM = 8.
WASHER_FRONT_MM = 25.


def transition_run_mm(diameter_mm):
    depth_mm = (diameter_mm-ROOT_DIAMETER_MM)/2
    return sqrt(2*RADIUS_MM*depth_mm-depth_mm**2)


def relief_volume_mm3(diameter_mm):
    def area(x_mm):
        radius_mm = ROOT_DIAMETER_MM/2+RADIUS_MM-sqrt(RADIUS_MM**2-x_mm**2)
        return area_mm2(diameter_mm, 2*radius_mm)
    return quad(area, 0, transition_run_mm(diameter_mm))[0]


def evaluate(column, press_N, return_N):
    result = joints(column, press_N, return_N)
    source = result.pop("groove_trial")
    result.pop("groove_qualification")
    area = area_mm2(ROOT_DIAMETER_MM)
    shoulder_mm = column["nominal_body_diameter_mm"]
    tension_N = result["max_tension_N"]
    Rp_MPa = 650.
    kt = groove_kt(shoulder_mm, ROOT_DIAMETER_MM, RADIUS_MM)
    peak_MPa = kt*tension_N/area
    # FKM 3.3.1 axial groove screen. Perfectly plastic net section in tension.
    # Kp = F_pl/F_el, using F_pl = Rp*A_net and F_el = Rp*A_net/Kt.
    kp = kt
    # Provisional minimum allowable local strain, based on a certified ductile material.
    # The required threshold for the reported support is also exported for the certificate.
    critical_strain = .01
    n_pl = min(kp, sqrt(E_MPa*critical_strain/Rp_MPa))
    front_gross_mm = min(column["nut_depth_mm"]-(WASHER_FRONT_MM-12),
                         column["nut_depth_mm"]-transition_run_mm(72.))
    pitch_mm = column["thread_pitch_mm"]
    front_effective_mm = front_gross_mm-2*pitch_mm
    pitch_diameter_mm = column["thread_diameter_mm"]-.649519*pitch_mm
    front_shear_area_mm2 = pi*pitch_diameter_mm*front_effective_mm/2
    front_required_MPa = 1.5*sqrt(3)*tension_N/front_shear_area_mm2
    rear_gross_mm = column["nut_depth_mm"]-transition_run_mm(72.)
    rear_shear_mm2 = pi*pitch_diameter_mm*(rear_gross_mm-2*pitch_mm)/2
    nut_stress_MPa = sqrt(3)*tension_N/front_shear_area_mm2
    nut_assumed_Rp02_MPa = 650.
    result["front_thread_engagement"] = dict(gross_mm=front_gross_mm, net_mm=front_effective_mm,
        shear_area_mm2=front_shear_area_mm2, required_Rp0_2_MPa=front_required_MPa,
        rear_gross_mm=rear_gross_mm, rear_required_Rp02_MPa=1.5*sqrt(3)*tension_N/rear_shear_mm2,
        nut_assumed_Rp02_MPa=nut_assumed_Rp02_MPa, nut_static_factor_if_certified=nut_assumed_Rp02_MPa/nut_stress_MPa)
    result["phi_axial_round_2"] = (result["clamp_compliance_mm_N"]+(WASHER_FRONT_MM-12)/
                                   (E_MPa*area_mm2(109,82)))
    result["phi_axial_round_2"] /= result["phi_axial_round_2"]+result["bolt_compliance_mm_N"]
    result["phi_en_derivation"] = (
        "Пружины колонны и пакета при осевой нагрузке, затем консервативная вилка T-1.9 для ввода силы. "
        "Для раскрытия 0,18, для максимума и амплитуды колонны 0,35. "
        "Неравномерность 1,15; разброс натяга ±10 %; осадка 20 кН.")
    result["Phi_en_allowable_by_thread_fatigue"] = result["phi_en_interval"][1]*result["thread_fatigue_screen"]
    compression_MPa = result["sleeve_stress_MPa"]
    compressive_range_MPa = result["sleeve_stress_range_MPa"]
    sleeve_OD_mm, sleeve_ID_mm = column["sleeve_OD_ID_mm"]
    wall_mm = (sleeve_OD_mm-sleeve_ID_mm)/2
    tensors = np.array([np.diag([-compression_MPa,0,0]),
                        np.diag([-compression_MPa+compressive_range_MPa,0,0])])
    result["sleeve_fatigue_screen"] = fatigue_margin(tensors, 450., technological_size_factor(wall_mm))
    result["sleeve_fatigue_assumptions"] = dict(Rm_MPa=450, wall_mm=wall_mm, surface_Rz_um=25,
                                                detail="Номинальное сжатие бесшовной втулки. Кромки и центровка по КД.")
    result["transition"] = dict(radius_mm=RADIUS_MM, diameter_mm=ROOT_DIAMETER_MM, Kt=kt, Kp=kp,
        peak_MPa=peak_MPa, critical_strain_assumed=critical_strain, plastic_support=n_pl,
        FKM_static_factor=Rp_MPa*n_pl/peak_MPa,
        critical_strain_for_margin_1_5=(1.5*peak_MPa/Rp_MPa)**2*Rp_MPa/E_MPa,
        fatigue_amp_MPa=source["FKM_amp_MPa"]*kt/source["kt"],
        fatigue_mean_MPa=source["FKM_mean_MPa"]*kt/source["kt"],
        FKM_fatigue_factor=source["FKM_screen"]*source["kt"]/kt,
        travel_on_shoulder_mm=transition_run_mm(shoulder_mm), travel_on_thread_blank_mm=transition_run_mm(72.),
        relief_only_delta_kg=-8*7850e-9*(relief_volume_mm3(shoulder_mm)+relief_volume_mm3(72.)),
        limitations="Изолированная кольцевая проточка. Проверка взаимодействия с первым витком и подтверждение пластичности/накатки открыты.")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=HERE / "column_r2.json")
    args = parser.parse_args()
    base = yaml.safe_load((ROOT/"calc/T-1.9e/a2-0_base.yaml").read_text(encoding="utf-8"))
    layout = yaml.safe_load((ROOT/"design/layout.a20.yaml").read_text(encoding="utf-8"))
    loads = layout["interfaces"]["I02"]["loads_at_315_bar_N"]
    result = evaluate(base["frame"]["columns"]["values"], loads["press_in_compression"], loads["reverse_at_gland_flange"])
    args.out.write_text(json.dumps(result, indent=2, allow_nan=False, ensure_ascii=False)+"\n", encoding="utf-8")


if __name__ == "__main__":
    main()
