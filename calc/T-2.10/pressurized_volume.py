"""Compute the cap-side oil inventory from centerlines and FreeCAD solids."""

import math
import os
from pathlib import Path
import sys

import FreeCAD as App
import Part


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CAD = ROOT / "cad/T-2.10"
sys.path.insert(0, str(CAD))
sys.dont_write_bytecode = True
from build_skeleton import load_layout, save_fcstd, tag, write_json


def area_mm2(diameter_mm):
    return math.pi * diameter_mm**2 / 4


def oil_core(points_mm, diameter_mm):
    points = [App.Vector(*point) for point in points_mm]
    profile = Part.Wire([Part.makeCircle(diameter_mm/2, points[0], points[1]-points[0])])
    centerline = Part.makePolygon(points)
    if len(points) == 2:
        return Part.Face(profile).extrude(points[1]-points[0])
    # Right-corner transition mitres the segment boundaries into one solid.
    return centerline.makePipeShell([profile], True, False, 1)


def compliance(hydraulics, cap_area_mm2):
    cfg = hydraulics["axial_compliance_inputs"]
    pressure_MPa = hydraulics["proof_bar"]/10
    thread_stress_diameter_mm = (cfg["column_thread_diameter_mm"] -
                                cfg["thread_stress_diameter_coefficient"]*cfg["column_thread_pitch_mm"])
    force_per_column_N = cap_area_mm2 * pressure_MPa / cfg["column_count"]
    extension_mm = force_per_column_N/cfg["E_MPa"] * (
        cfg["column_body_length_mm"]/area_mm2(cfg["column_body_diameter_mm"]) +
        cfg["column_thread_length_total_mm"]/area_mm2(thread_stress_diameter_mm))
    components_mm = {"columns": extension_mm, "rear_plate": cfg["rear_deflection_mm"],
                     "front_plate": cfg["front_deflection_mm"]}
    axial_mm = math.fsum(components_mm.values())
    equivalent_L = hydraulics["oil_bulk_modulus_Pa"]/(pressure_MPa*1e6)*cap_area_mm2*axial_mm/1e6
    return {"proof_pressure_MPa":pressure_MPa, "components_mm":components_mm, "V_comp_L":equivalent_L,
            "model":"Осевая верхняя оценка: полное приращение силы проходит через колонны. Прогибы плит из базы при 315 бар.",
            "cycle_use":"Учтено через cap_dead_L для фазы сжатия. Штатный множитель 2,0 в фазе разгрузки оставлен по карточке.",
            "limitations":"Структурная податливость гильзы, крышек и шлангов отдельно не измерена."}


def calculate():
    hydraulics = load_layout()["hydraulics"]
    doc = App.newDocument("OilCoresA20")
    rows = {}
    cores = []
    for name, line in hydraulics["routes"].items():
        length_mm = math.fsum(math.dist(a, b) for a,b in zip(line["points_mm"], line["points_mm"][1:]))
        row = dict(length_mm=length_mm, ID_mm=line["ID_mm"], counts_in_V_out=line["counts_in_V_out"])
        rows[name] = row
        if not line["counts_in_V_out"]:
            continue
        shape = oil_core(line["points_mm"], line["ID_mm"])
        if not shape.isValid() or len(shape.Solids) != 1 or shape.Volume <= 0:
            raise ValueError(f"{name}: invalid oil solid")
        obj = doc.addObject("Part::Feature", "Oil_"+name)
        obj.Shape = shape
        cores.append(shape)
        tag(obj, "OilCircuit", "App::PropertyString", name)
        tag(obj, "ID_mm", "App::PropertyFloat", line["ID_mm"])
        row.update(analytical_L=area_mm2(line["ID_mm"])*length_mm/1e6, solid_L=shape.Volume/1e6)
    sum_L = math.fsum(row.get("analytical_L", 0) for row in rows.values())
    joined = cores[0].fuse(cores[1:]).removeSplitter()
    if not joined.isValid() or joined.Volume <= 0:
        raise ValueError("Invalid oil core union")
    cad_L = joined.Volume/1e6
    cap_area_mm2 = area_mm2(hydraulics["main_bore_mm"])
    cylinder_dead_L = hydraulics["dead_bore_mm"]*cap_area_mm2/1e6
    comp = compliance(hydraulics, cap_area_mm2)
    volume = dict(
        V_out_L=sum_L, V_out_L_method2=cad_L, method_delta_pct=abs(cad_L/sum_L-1)*100,
        V_out_plus_comp_L=sum_L+comp["V_comp_L"],
        unswept_bore_L=cylinder_dead_L, cap_dead_base_L=hydraulics["base_cap_dead_L"],
        cap_dead_geometry_L=sum_L+cylinder_dead_L,
        cap_dead_with_frame_compliance_L=sum_L+cylinder_dead_L+comp["V_comp_L"],
        lines=rows, compliance=comp, outside_cylinder_definition=(
            "Аналитически сумма проходов P0/HP/MH/MA, PF после седла и MD до отсечки. "
            "CAD измеряет объединение с вычетом пересечений. Полости покупных клапанов и насоса требуют паспортов."),
    )
    save_fcstd(doc, CAD / "oil_cores.FCStd")
    App.closeDocument(doc.Name)
    return volume


if __name__ == "__main__" or any(Path(arg).resolve() == Path(__file__).resolve() for arg in sys.argv[1:]):
    try:
        output = Path(os.environ["REV_T210_OIL_JSON"])
        write_json(output, calculate())
    except Exception:
        import traceback

        traceback.print_exc()
        os._exit(1)
    os._exit(0)
