"""Measure the connected bores analytically and by their FreeCAD union."""

from collections import defaultdict
import math
import os
from pathlib import Path
import sys

import FreeCAD as App
import Part

HERE = Path(__file__).resolve().parent
CAD = HERE.parents[1] / "cad/T-2.10"
sys.path.insert(0, str(CAD))
sys.dont_write_bytecode = True
from build_skeleton import load_layout, save_fcstd, tag, write_json


def area_mm2(diameter_mm):
    return math.pi * diameter_mm**2 / 4


def half_crossing_mm3(r, R):
    # One bore stops at the crossing centreline, one runs through it.
    # With y = r*sin(t) Simpson integration has a smooth endpoint.
    n = 512
    step = math.pi/(2*n)
    terms = []
    for i in range(n+1):
        t = i*step
        value = 4*(r*math.cos(t))**2*math.sqrt(max(0, R**2-(r*math.sin(t))**2))
        weight = 1 if i in (0,n) else 4 if i%2 else 2
        terms.append(weight*value)
    return math.fsum(terms)*step/3


def intersection_corrections(groups):
    # The named layout channels intersect only at the released bore
    # junctions. Three terminating elbows are quarter Steinmetz solids.
    expected = {"P0":1,"HP":1,"MH":1,"MA":1,"MD_A":3,"PF_B":5}
    if {key:len(value) for key,value in groups.items()} != expected:
        raise ValueError("Requalify the analytical junction model for the changed topology")
    pf_r = groups["PF_B"][0]["ID_mm"]/2
    return {
        "HP":4/3*(groups["HP"][0]["ID_mm"]/2)**3,
        "MA":4/3*(groups["MA"][0]["ID_mm"]/2)**3,
        "MD_A":4/3*(groups["MD_A"][0]["ID_mm"]/2)**3,
        "PF_B":2*(4/3*pf_r**3)+half_crossing_mm3(pf_r, groups["PF_B"][3]["ID_mm"]/2),
    }


def calculate():
    hydraulics = load_layout()["hydraulics"]
    doc = App.newDocument("OilCoresA20")
    groups = defaultdict(list)
    cores = defaultdict(list)
    for line in hydraulics["routes"]:
        if not line["counts_in_V_out"]:
            continue
        name = line["element"]
        groups[name].append(line)
        a, b = [App.Vector(*point) for point in line["points_mm"]]
        direction = b-a
        shape = Part.makeCylinder(line["ID_mm"]/2, direction.Length, a, direction)
        if not shape.isValid() or shape.Volume <= 0:
            raise ValueError(f"{name}: invalid oil core")
        cores[name].append(shape)

    corrections = intersection_corrections(groups)
    by_element = {}
    previous = None
    for name, segments in groups.items():
        gross_mm3 = math.fsum(area_mm2(s["ID_mm"])*math.dist(*s["points_mm"]) for s in segments)
        shape, *others = cores[name]
        if others:
            shape = shape.fuse(others).removeSplitter()
        difference = shape if previous is None else shape.cut(previous)
        by_element[name] = {
            "gross_L":gross_mm3/1e6, "junction_overlap_L":corrections.get(name,0)/1e6,
            "analytical_L":(gross_mm3-corrections.get(name,0))/1e6,
            "solid_incremental_L":difference.Volume/1e6,
        }
        obj = doc.addObject("Part::Feature", "Oil_"+name)
        obj.Shape = difference
        tag(obj, "OilCircuit", "App::PropertyString", name)
        previous = shape if previous is None else previous.fuse(shape).removeSplitter()

    analytical = math.fsum(row["analytical_L"] for row in by_element.values())
    cad = previous.Volume/1e6
    comp = hydraulics["compliance"]
    cylinder = hydraulics["cylinder_dead_L"]
    output = dict(V_out_L=analytical,V_out_L_method2=cad,method_delta_pct=100*abs(cad/analytical-1),
                  lines=by_element,compliance=comp,unswept_bore_L=cylinder,
                  cap_dead_base_L=hydraulics["base_cap_dead_L"],
                  cap_dead_geometry_L=cylinder+cad,
                  cap_dead_with_frame_compliance_L=cylinder+cad+comp["V_comp_L"],
                  sources=[hydraulics["volume_reference"],"design/layout.a20.yaml#hydraulics"],
                  boundary="P0/HP/MH/MA, MD до седла, PF после седла; быстрые полости разгружены при прессовании.")
    save_fcstd(doc, CAD/"oil_cores.FCStd")
    App.closeDocument(doc.Name)
    return output


if __name__ == "__main__" or any(Path(arg).resolve() == Path(__file__).resolve() for arg in sys.argv[1:]):
    try:
        write_json(Path(os.environ["REV_T210_OIL_JSON"]), calculate())
    except Exception:
        import traceback

        traceback.print_exc()
        os._exit(1)
    os._exit(0)
