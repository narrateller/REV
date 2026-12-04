"""FreeCAD 1.1.4 B-reps for the pressure channels and round 2 stack."""

import json
from pathlib import Path
import sys

import FreeCAD as App
import Part


HERE = Path.cwd() / 'calc/T-1.9e'


def load(name):
    return json.loads((HERE / name).read_text(encoding='utf-8'))


def cylinder(x0, x1, y, z, diameter):
    return Part.makeCylinder(diameter / 2, x1 - x0, App.Vector(x0, y, z), App.Vector(1, 0, 0))


def ring(interval, OD, ID):
    return cylinder(*interval, 0, 0, OD).cut(cylinder(*interval, 0, 0, ID))


def box(x0, x1, y0, y1, z0, z1):
    return Part.makeBox(x1-x0, y1-y0, z1-z0, App.Vector(x0, y0, z0))


def oil_check():
    cfg = load('volume/channels.json')
    shapes = []
    for c in cfg['channels']:
        A, B = App.Vector(*c['A_mm']), App.Vector(*c['B_mm'])
        solid = Part.makeCylinder(c['diameter_mm']/2, (B-A).Length, A, B-A)
        assert solid.isValid()
        shapes.append(solid)
    union = shapes[0].fuse(shapes[1:]).removeSplitter()
    assert union.isValid()
    cad_L = union.Volume / 1e6
    return dict(V_out_L=cad_L, analytical_L=cfg['V_out_L'],
                method_delta_pct=abs(1-cad_L/cfg['V_out_L'])*100,
                method='CAD-стержни с объединением пересечений прямых сверлений и полости PF_B.',
                limit='Совпадение объёмов геометрии. Развилка PF и полость клапана требуют чертежа и обмера.')


def stack_check():
    s = load('stack_geometry.json')
    f = s['fixed']
    dr, df = f['rear_plate_X_mm'], f['front_plate_X_mm']
    rear = box(*dr, -340, 340, -320, 320).cut(cylinder(*dr, 0, 0, f['rear_plate_bore_mm']))
    front = box(*df, -340, 340, -320, 320).cut(box(*df, -79, 79, -32.5, 32.5))
    neck = ring(f['neck_X_mm'], f['neck_OD_mm'], f['neck_ID_mm'])
    collar = ring(f['main_collar_X_mm'], f['main_collar_OD_mm'], f['neck_OD_mm'])
    cap = cylinder(*f['main_bottom_cover_X_mm'], 0, 0, f['main_cap_OD_mm'])
    main_gland = ring(f['main_gland_X_mm'], f['main_cap_OD_mm'], f['nose_guide_ID_mm'])
    chamber = (box(*f['chamber_X_mm'], -132.5, 132.5, -100, 95)
               .cut(box(*f['chamber_X_mm'], -75, 75, -30, 30)))
    fast_piston = cylinder(*f['fast_piston_X_mm'], 0, 0, f['fast_bore_mm'])
    records = {}
    for name, p in s['poses'].items():
        nose, face = p['punch_body_X_mm']
        piston_rear, piston_front = p['piston_X_mm']
        blind = p['fast_advance_oil_X_mm'][1]
        rod = ring([piston_front, blind], f['main_rod_OD_mm'], f['fast_bore_mm']).fuse(
            cylinder(blind, nose, 0, 0, f['main_rod_OD_mm']))
        piston = ring([piston_rear, piston_front], f['main_bore_mm']-1, f['fast_bore_mm'])
        internal_gland = ring(p['fast_gland_X_mm'], f['fast_bore_mm'], f['fast_stem_OD_mm'])
        punch = box(nose, face, -74.8, 74.8, -29.8, 29.8)
        gate_offset = -100 if name in ('eject', 'installed_end') else 0
        gate = box(*f['gate_X_mm'], -85, 85, -60+gate_offset, 45+gate_offset)
        pairs = [(rod, front, 'rod_front'), (rod, chamber, 'rod_chamber'),
                 (rod, rear, 'rod_rear'), (rod, neck, 'rod_neck'), (punch, collar, 'punch_collar'),
                 (punch, gate, 'punch_gate'), (punch, chamber, 'punch_chamber'), (punch, front, 'punch_front'),
                 (fast_piston, cap, 'fast_piston_cap'), (fast_piston, internal_gland, 'fast_piston_inner_gland'),
                 (fast_piston, rod, 'fast_piston_rod'), (piston, cap, 'main_piston_cap'),
                 (piston, main_gland, 'main_piston_gland'), (neck, rear, 'neck_rear')]
        records[name] = {label: abs(a.common(b).Volume) for a, b, label in pairs}
    return records


if __name__ == '__main__' or any(Path(arg).resolve() == Path(__file__).resolve() for arg in sys.argv[1:]):
    try:
        data = dict(freecad_version='.'.join(App.Version()[:3]), volume=oil_check(), common_volume_mm3=stack_check())
        (HERE/'volume/cad_results.json').write_text(json.dumps(data, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    except Exception:
        import os
        import traceback
        traceback.print_exc()
        os._exit(1)
    import os
    os._exit(0)
