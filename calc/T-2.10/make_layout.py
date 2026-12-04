"""Resolve the released A2-0 dimensions and write the standalone CAD input."""

import math
import json
from pathlib import Path

import yaml
from hydraulic_layout import make_hydraulics


ROOT = Path(__file__).resolve().parents[2]
BASE = "calc/T-1.9e/a2-0_base.yaml"
STACK = "calc/T-1.9e/stack.yaml"
CHANNELS = "calc/T-1.9e/volume/channels.json"
ENG = "calc/T-1.9/engineering.py"
GEOM = "calc/T-1.9/calculate.py"
KD = "docs/KD_requirements.md"
base = yaml.safe_load((ROOT / BASE).read_text(encoding="utf-8"))
plate = yaml.safe_load((ROOT / "calc/T-2.10/plate_sheet.yaml").read_text(encoding="utf-8"))
params = yaml.safe_load((ROOT / base["gate_params"]["source"]).read_text(encoding="utf-8"))
stack = yaml.safe_load((ROOT / STACK).read_text(encoding="utf-8"))
channels = json.loads((ROOT / CHANNELS).read_text(encoding="utf-8"))
fixed = stack["fixed"]
cfg = params["cycle_model"]
mass = base["mass"]["values"]["items"]
rear, front, columns = (base["frame"][key]["values"] for key in ("rear", "front", "columns"))
main, main_body, rapid, shoe, slide = (
    base["cylinders"][key]["values"] for key in ("main", "main_body", "rapid", "shoe", "slide_gate")
)


def refs(*keys):
    return [f"{BASE}#{key}" for key in keys]


def assigned(reason):
    return f"Назначено T-2.10 — {reason}"


def box(x, y, z, dx, dy, dz):
    return {"box_mm": [x, y, z, dx, dy, dz]}


def tube(x, y, z, od, length, inner=0, axis="X"):
    return {"cylinder_mm": [x, y, z, od, length, inner], "axis": axis}


def rounded(x, y, z, length, width, height, radius):
    return {"rounded_x_mm": [x, y, z, length, width, height, radius]}


def loft_y(x0, x1, sections):
    return {"loft_y_mm": {"x_limits_mm": [x0, x1], "sections_y_z0_z1_mm": sections}}


def cut(stock, *voids):
    return {"stock": stock, "voids": list(voids)}


def fuse(*pieces):
    return {"fuse": list(pieces)}


def compound(*pieces):
    return {"compound": list(pieces)}


def area_mm2(diameter_mm):
    return math.pi * diameter_mm**2 / 4


def make_layout():
    bodies = {}

    def body(name, group, shape, sources, *, row=None, material="steel", role=(),
             equiv=False, fraction=1, pair=None):
        record = {"group": group, "shape": shape, "sources": sources}
        record["roles"] = list(role) or ["machine"]
        if row:
            family, item = row.split(".")
            record.update(mass_row=row, base_share=fraction)
            if equiv and row != "new.punch_guide":
                record.update(material=f"equiv:{row}", equivalent_mass_kg=mass[family][item] * fraction)
                record["sources"] = [*sources, f"{BASE}#mass.values.items.{row}"]
            else:
                record.update(material=material, density_kg_m3=7850)
                record["sources"] = [*sources, f"{ENG}#STEEL_KG_PER_MM3"]
        if pair:
            record.update(pair=pair, stroke_axis=[1, 0, 0])
        bodies[name] = record

    def component(name, group, shape, row, why, *, sources=(), fraction=1, role=()):
        body(name, group, shape, [*sources, assigned(why)], row=row,
             equiv=True, fraction=fraction, role=role)

    # X of chamber zero follows the frame stack with a pocket for the gate
    # ahead of the front plate. The fixed cylinder dimensions are left visible.
    xr, yc, zc = 1025, 470, 650
    x_back = xr + fixed["rear_plate_X_mm"][0]
    xf, x_exit = (xr + x for x in fixed["front_plate_X_mm"])
    x_gate = xr + fixed["gate_X_mm"][0]
    gate_depth = xf - x_gate
    chamber = params["chamber"]
    w, h = chamber["section_mm"]
    x_home = xr + fixed["chamber_X_mm"][0]
    x_window = x_home + chamber["approach_stroke_mm"]
    win = cfg["mechanics"]["feed_length_mm"]
    x_roof = x_window + win
    roof = cfg["mechanics"]["roof_mm"]
    assert x_roof + roof == x_gate
    gap = chamber["clearance_per_side_mm"]
    r_mm = 1.0
    z_top = zc + h / 2
    axial = stack["poses"]
    press_mm, eject_mm, install_mm = (axial[pose]["travel_mm"] for pose in ("press_end", "eject", "installed_end"))
    gw = front["opening_mm"][0]
    gh = front["opening_mm"][1]
    rear_src = refs("frame.rear.values")
    front_src = refs("frame.front.values")
    col_src = refs("frame.columns.values")
    chamber_src = refs("gate_params.values.chamber", "gate_params.values.cycle_model.mechanics")
    y_front = yc - front["plate_mm"][0] / 2
    z_front = zc - front["plate_mm"][1] / 2
    pitch = columns["square_pitch_mm"]
    corners = [(yc + dy, zc + dz) for dy in (-pitch / 2, pitch / 2) for dz in (-pitch / 2, pitch / 2)]
    col_d = columns["plate_hole_mm"]
    t_rear = rear["plate_mm"][2]
    t_front = front["plate_mm"][2]
    body("RearPlate", "Frame", cut(
        box(x_back, yc - rear["plate_mm"][0] / 2, zc - rear["plate_mm"][1] / 2,
            *[t_rear, *rear["plate_mm"][:2]]),
        tube(x_back, yc, zc, rear["bore_mm"], t_rear),
        *(tube(x_back, y, z, col_d, t_rear) for y, z in corners)),
        rear_src + col_src + [KD + "#1"], row="frame.rear_plate", material=plate["material"])
    body("FrontPlate", "Frame", cut(
        box(xf, y_front, z_front, *[t_front, *front["plate_mm"][:2]]),
        box(xf, yc - gw / 2, zc - gh / 2, t_front, gw, gh),
        *(tube(xf, y, z, col_d, t_front) for y, z in corners)),
        front_src + col_src, row="frame.front_plate")
    wd, _, wt = columns["washer_OD_ID_thickness_mm"]
    nt = columns["nut_depth_mm"]
    nd = columns["nut_calculation_OD_mm"]
    mt = columns["thread_diameter_mm"]
    mid_d = columns["nominal_body_diameter_mm"]
    cl = columns["stock_length_mm"]
    span = columns["clear_support_span_mm"]
    x_col = x_back - nt - wt
    for i, (y, z) in enumerate(corners, 1):
        body(f"Column{i}", "Frame", fuse(tube(x_col, y, z, mt, nt),
             tube(x_col+nt, y, z, mid_d, cl-2*nt),
             tube(x_exit+wt, y, z, mt, nt)), col_src + [assigned(
                 "резьба по номинальному диаметру на длине гайки; под шайбой гладкая часть, сбег резьбы по КД")],
             row="frame.columns", material=columns["material"], fraction=.25)
        so, si = columns["sleeve_OD_ID_mm"]
        body(f"Sleeve{i}", "Frame", tube(xr, y, z, so, span, si), col_src,
             row="frame.sleeves", fraction=.25)
        for side, x_w, x_n in (("Rear", x_back - wt, x_col), ("Front", x_exit, x_exit + wt)):
            body(f"{side}Nut{i}", "Frame", tube(x_n, y, z, nd, nt, mt),
                 col_src + [KD + "#2", assigned("цилиндрическая огибающая опорной поверхности гайки")],
                 row="frame.nuts_and_washers", fraction=.125 * nt * (nd**2 - mt**2) /
                 (nt * (nd**2 - mt**2) + wt * (wd**2 - columns["washer_OD_ID_thickness_mm"][1]**2)))
            body(f"{side}Washer{i}", "Frame", {
                "washer_mm": [x_w, y, z, wd, wt, col_d, 2], "plate_face": "end" if side=="Rear" else "start"},
                 col_src + [KD + "#3"],
                 row="frame.nuts_and_washers", fraction=.125 * (1 - nt * (nd**2 - mt**2) /
                 (nt * (nd**2 - mt**2) + wt * (wd**2 - columns["washer_OD_ID_thickness_mm"][1]**2))))

    base_start = x_back - 45
    base_length = x_exit + 70 - base_start
    component("BaseFrame", "Frame", compound(box(base_start, 95, 10, base_length, 850, 105),
              box(x_back, 150, 115, t_rear, 640, z_front - 115),
              box(xf, 150, 115, t_front, 640, z_front - 115),
              box(base_start, 100, 0, base_length, 40, 10), box(base_start, 900, 0, base_length, 40, 10)),
              "frame.base_and_mounts", "огибающие сварной опоры и пятки на полу")
    component("BaseWelds", "Frame", box(xr+20, 155, 115, xf-xr-40, 10, 8),
              "frame.wire_deposited", "припуск швов на открытой верхней кромке основания")

    cyl_src = refs("cylinders.main_body.values", "cylinders.rapid.values") + [STACK + "#fixed"]
    x_cap, x_bore = (xr+x for x in fixed["main_bottom_cover_X_mm"])
    x_gland, x_gland_end = (xr+x for x in fixed["main_gland_X_mm"])
    bod, bore, barrel_l = main_body["barrel_dimensions_mm"]
    head_d, head_l, cap_pcd = main_body["head_OD_depth_PCD_mm"]
    rod_d, rod_l = main_body["rod_dimensions_mm"]
    stem_d, fast_d = fixed["fast_stem_OD_mm"], fixed["fast_bore_mm"]
    stem_a, stem_b = (xr+x for x in fixed["fast_stem_X_mm"])
    branch_centres = fixed["fast_feed_bore_centers_Y_mm"]
    feed_drill = fixed["fast_feed_bore_mm"]
    x_piston, x_piston_end = (xr+x for x in axial["press_end"]["piston_X_mm"])
    x_rod_end_home = xr + axial["home"]["rod_head_X_mm"]
    x_connection = x_rod_end_home + press_mm
    blind_end = xr + axial["press_end"]["fast_advance_oil_X_mm"][1]
    bush_a, bush_b = (xr+x for x in axial["press_end"]["fast_gland_X_mm"])
    fp_a, fp_b = (xr+x for x in fixed["fast_piston_X_mm"])
    collar_od = fixed["main_collar_OD_mm"]
    collar_id, neck_id = fixed["neck_OD_mm"], fixed["neck_ID_mm"]
    x_collar_end = xr + fixed["main_collar_X_mm"][1]
    radial_float = 2
    joint_depth = stack["punch_joint_engagement_mm"]
    joint_head_d = 64
    joint_stem_d = 40
    lip_mm = 10
    joint_head_len = 10
    mount = main_body["mount_to_rear_plate"]
    force_N = main_body["rapid_and_cover_screen"]["proof_force_N"]
    hyd = make_hydraulics(base, params, stack, channels, (xr, yc, zc))
    channel_tools = {
        name: [tube(seg["points_mm"][0][0], seg["points_mm"][0][1], seg["points_mm"][0][2],
                    seg["ID_mm"], seg["length_mm"], seg.get("bore_mm",0), seg["axis"])
               for seg in hyd["machining"] if seg["part"] == name]
        for name in ("cover", "pf", "ma", "md")
    }
    body("MainTube", "MainCylinder", tube(x_bore, yc, zc, bod, barrel_l, bore),
         cyl_src, row="main_cylinder.barrel")
    body("CylinderCollar", "MainCylinder", tube(xr, yc, zc, collar_od, x_collar_end-xr, collar_id),
         cyl_src + [KD+"#4"], row="main_cylinder.mounting_collar")
    body("CompressionNeck", "MainCylinder", tube(x_back, yc, zc, collar_id, x_collar_end-x_back, neck_id),
         cyl_src + [KD+"#4"], row="main_cylinder.compression_neck")
    cap_bolts = main_body["cover_bolts_quantity"]
    bolt_mm = main_body["rapid_and_cover_screen"]["pressure_cover_bolts"]["thread_mm"][0]
    bolt_centres = [(yc+cap_pcd/2*math.cos(math.tau*i/cap_bolts),
                     zc+cap_pcd/2*math.sin(math.tau*i/cap_bolts)) for i in range(cap_bolts)]
    bolt_bore = bolt_mm + 3
    body("RearHead", "MainCylinder", cut(tube(x_cap, yc, zc, head_d, head_l),
         *channel_tools["cover"], tube(x_cap, yc, zc, stem_d, head_l),
         *(tube(x_cap, yy, zz, bolt_bore, head_l) for yy, zz in bolt_centres)),
         cyl_src + [KD+"#10", CHANNELS+"#channels", assigned("гладкие отверстия с монтажным зазором для 12 M30")],
         row="main_cylinder.two_heads", fraction=.5)
    body("RodHead", "MainCylinder", tube(x_gland, yc, zc, head_d, head_l, fixed["nose_guide_ID_mm"]),
         cyl_src + [KD+"#4", assigned("задний опорный поясок буксы совмещён с крышкой в эскизе")],
         row="main_cylinder.two_heads", fraction=.5)
    component("HeadSmallParts", "MainCylinder",
              compound(*(tube(x_cap, yy, zz, bolt_mm, head_l) for yy, zz in bolt_centres)),
              "main_cylinder.fasteners_seals_and_small_parts",
              "стержни M30 в установочных отверстиях представляют квоту напорного крепежа, уплотнений и мелких деталей",
              sources=[KD+"#10"])
    body("MainRodAndPiston", "Ram", cut(
         fuse(tube(x_piston, yc, zc, rod_d, rod_l), tube(x_piston, yc, zc, bore-1, x_piston_end-x_piston, rod_d)),
         tube(x_piston, yc, zc, fast_d, blind_end-x_piston),
         tube(x_connection-joint_depth, yc, zc, joint_head_d+2*radial_float, joint_depth-lip_mm),
         tube(x_connection-lip_mm, yc, zc, joint_stem_d+2*radial_float, lip_mm)),
         cyl_src + [STACK+"#poses.press_end", KD+"#14–15", assigned("гнездо плавающего хвостовика, стык в торце штока")],
         row="main_cylinder.rod_and_piston", role=["moving"])
    body("RapidStemAndPiston", "MainCylinder", cut(
         fuse(tube(x_cap, yc, zc, stem_d, stem_b-x_cap), tube(fp_a, yc, zc, fast_d, fp_b-fp_a, stem_d)),
         *(tube(x_cap, yc+dy, zc, feed_drill, stem_b-x_cap) for dy in branch_centres)),
         cyl_src + [KD+"#11"], row="main_cylinder.nested_rapid", fraction=.83)
    body("RapidGland", "Ram", tube(bush_a, yc, zc, fast_d, bush_b-bush_a, stem_d),
         cyl_src + [STACK+"#poses.press_end.fast_gland_X_mm"], row="main_cylinder.nested_rapid",
         fraction=.17, role=["moving"])
    unswept_mm = axial["home"]["piston_X_mm"][0] - fixed["main_bore_X_mm"][0]
    component("MainOilAllowance", "MainCylinder", tube(x_bore, yc, zc, bore, unswept_mm, stem_d),
              "main_cylinder.oil", "эквивалент заправки в неизменном донном кармане; рабочие полости зависят от позы",
              sources=[CHANNELS+"#fixed_dead_L"])
    x_p = xr + axial["press_end"]["punch_face_X_mm"]
    wear = base["wear_parts"]["values"]["parts"]
    _, _, _, tip_l = wear["punch_tip"]["pieces_mm"][0]
    wp, hp = w - 2*gap, h - 2*gap
    punch_l = stack["punch_length_mm"]
    punch_src = chamber_src + [STACK+"#punch_length_mm", assigned("радиусы канала 1 мм и пуансона 0,8 мм")]
    body("Punch", "Ram", rounded(x_p-punch_l, yc, zc, punch_l, wp, hp, r_mm-gap),
         punch_src + refs("wear_parts.values.parts.punch_tip"), row="tooling.punch_and_carriage",
         role=["punch", "moving"], pair="DieLiner")
    tip_area_mm2 = wp*hp - (4-math.pi)*(r_mm-gap)**2
    bodies["Punch"]["nose"] = {"reference_row":"wear.punch_tip", "material":"MAGSTRONG H450",
                             "depth_mm":tip_l, "mass_kg":tip_area_mm2*tip_l*7850e-9}
    guide_length, guide_width, guide_height = 165, 260, 210
    guide_gap, guide_align = .05, .025
    guide_x = x_home-guide_length
    guide_land_mm = x_home-(xr+axial["installed_end"]["rod_head_X_mm"])-2
    guide_recess_ID_mm = fixed["nose_guide_ID_mm"]
    pre_wall = wear["prechamber"]["pieces_mm"][0][3]
    shell_w, shell_z_below, shell_z_above = 265, 100, 95
    cutback_x = x_window-pre_wall
    shell_top_z = zc+shell_z_above
    body("PunchGuide", "Chamber",
         cut(box(guide_x, yc-guide_width/2, zc-guide_height/2, guide_length, guide_width, guide_height),
             tube(guide_x, yc, zc, guide_recess_ID_mm, guide_length-guide_land_mm),
             box(cutback_x, yc-guide_width/2, shell_top_z, x_home-cutback_x,
                 guide_width, zc+guide_height/2-shell_top_z),
             rounded(guide_x, yc, zc, guide_length, wp+2*guide_gap, hp+2*guide_gap, r_mm-gap+guide_gap)),
         [KD+"#14", STACK+"#poses.installed_end", assigned(
             "расточка пропускает головку с осевым запасом 2 мм; уступ по подошве съёмного вкладыша предкамеры")],
         row="new.punch_guide", fraction=.98)
    axial_joint_gap = .10
    joint_x = x_connection-lip_mm-joint_head_len-axial_joint_gap
    body("FloatingCoupling", "Ram", fuse(
         tube(joint_x, yc, zc, joint_head_d, joint_head_len),
         tube(joint_x+joint_head_len, yc, zc, joint_stem_d, x_connection-joint_x-joint_head_len)),
         [KD+"#14–15", STACK+"#punch_joint_engagement_mm",
          assigned("Т-образный хвостовик с радиальной свободой; сжатие по торцу штока, возврат через разъёмное кольцо")],
         row="new.punch_guide", fraction=.02, role=["moving"])
    dl = wear["die_and_channel"]["pieces_mm"][0][3]
    die_box = box(x_home, yc - w/2-dl, zc - h/2-dl, chamber["length_mm"], w+2*dl, h+2*dl)
    body("DieLiner", "Chamber", cut(
        die_box, rounded(x_home, yc, zc, chamber["length_mm"], w, h, r_mm),
        box(x_window, yc-w/2, z_top-r_mm, win, w, dl+r_mm)),
        chamber_src + refs("wear_parts.values.parts.die_and_channel") +
        [assigned("съёмная кассета: огибающая вкладышей; окно проходит сквозь верхнюю стенку")],
        row="wear.die_and_channel", role=["chamber_liner"], equiv=True, pair="Punch")
    component("ChamberAndRoof", "Chamber",
              cut(box(x_home, yc-shell_w/2, zc-shell_z_below, chamber["length_mm"], shell_w, shell_z_below+shell_z_above),
                  die_box, box(x_window, yc-w/2, z_top, win, w, shell_z_above),
                  box(x_home, yc-w/2, zc-h/2, chamber["length_mm"], w, h)),
              "tooling.chamber_roof_shoe", "квота корпуса с крышей и боковинами, точное сечение на КД",
              sources=chamber_src, fraction=.70)

    win_lo, y_in = yc-w/2, yc-w/2
    pre_l = wear["prechamber"]["pieces_mm"][0][2]
    inlet_top = zc - h/2 + cfg["sequence"]["feed_overlap"]["feed_inlet_top_z_mm"]
    inlet_x = x_window
    inlet_w = win
    inlet_h = w
    inlet_z = inlet_top - inlet_h
    # Lead-in collar has contact on four faces. The central 200 × 150 window
    # remains free of material above the shoe in the actual loading pose.
    collar_feed_l = 50
    collar_feed = cut(box(inlet_x-pre_wall, y_in-collar_feed_l, inlet_z-pre_wall,
                      inlet_w+2*pre_wall, collar_feed_l, inlet_h+2*pre_wall),
                      box(inlet_x, y_in-collar_feed_l, inlet_z, inlet_w, collar_feed_l, inlet_h))
    pre_walls = cut(box(x_window-pre_wall, win_lo-pre_wall, zc+shell_z_above,
                       win+2*pre_wall, w+2*pre_wall, pre_l),
                    box(x_window, win_lo, zc+shell_z_above, win, w, pre_l),
                    box(inlet_x, win_lo-pre_wall, inlet_z, inlet_w, pre_wall, inlet_h))
    # Avoid counting shared material between the entrance collar and wall.
    body("PrechamberLiner", "Chamber", fuse(pre_walls, collar_feed),
         chamber_src + refs("wear_parts.values.parts.prechamber", "gate_params.values.cycle_model.sequence.feed_overlap") +
         [assigned("боковая горловина по проходу 200 × 150 со съёмной кассетой")],
         row="wear.prechamber", equiv=True, role=["chamber_liner"])
    component("WearRetainers", "Chamber", box(x_window+70, yc+84, zc+102, 90, 12, 45),
              "wear.retaining_strips_fasteners_and_lift_eyes", "стопор кассеты вне прохода")
    shoe_t = 25
    component("PrepressShoe", "Shoe", box(x_window+gap, y_in+gap, z_top, win-2*gap, w-2*gap, shoe_t),
              "tooling.chamber_roof_shoe", "плоскость башмака внизу заподлицо с верхом пресс-канала",
              sources=chamber_src, fraction=.20, role=["moving"])
    shoe_x = x_window + win/2
    shoe_mount_z = 1190
    shoe_post_x = x_roof + pre_wall + 9
    component("ShoeMount", "Chamber",
              cut(fuse(box(shoe_post_x,yc-65,shell_top_z,30,130,shoe_mount_z-shell_top_z-16),
                       box(shoe_x-70,yc-85,shoe_mount_z-16,shoe_post_x+30-(shoe_x-70),170,16)),
                  tube(shoe_x,yc,shoe_mount_z-16,shoe["rod_mm"]+4,16,axis="Z")),
              "tooling.chamber_roof_shoe", "кронштейн от крыши к опорной плоскости цилиндра выше верхнего упора",
              sources=chamber_src+refs("cylinders.shoe.values"), fraction=.10)
    component("ShoeCylinder", "Chamber", tube(shoe_x, yc, shoe_mount_z, 120, 477, shoe["bore_mm"], "Z"),
              "tooling.precompaction_cylinder", "установочная огибающая Ø90/55; уточнить торцы и амортизацию",
              sources=refs("cylinders.shoe.values"), fraction=.75)
    component("ShoeRod", "Shoe", tube(shoe_x, yc, z_top+shoe_t, shoe["rod_mm"], 530, axis="Z"),
              "tooling.precompaction_cylinder", "огибающая штока с заходом в цилиндр на нижнем упоре",
              sources=refs("cylinders.shoe.values"), fraction=.25, role=["moving"])

    _, gate_w, gate_h, gate_tip = wear["gate_and_blade"]["pieces_mm"][0]
    zg = zc - gate_h / 2
    component("GateLining", "Slide", box(x_gate, yc-gate_w/2, zg, gate_tip, gate_w, gate_h),
              "wear.gate_and_blade", "закрытая рабочая плоскость и пакет накладки/ножа",
              sources=refs("wear_parts.values.parts.gate_and_blade"), role=["moving"])
    component("GateSlide", "Slide", fuse(box(x_gate+gate_tip, yc-gate_w/2, zg-15,
              gate_depth-gate_tip, gate_w, gate_h+15), box(x_gate+18, yc-16, 526, gate_depth-18, 32, zg-15-526)), "tooling.gate_and_drive",
              "каретка опирается на плоскость передней плиты; выдвижение вниз", fraction=.45, role=["moving"])
    gate_act_x = x_gate-65
    component("GateCylinder", "Chamber", tube(gate_act_x, yc, 230, 108, 170, slide["bore_mm"], "Z"),
              "tooling.gate_and_drive", "привод шибера снизу, огибающая монтажного цилиндра",
              sources=refs("cylinders.slide_gate.values"), fraction=.42)
    component("GateRodAndClevis", "Slide", fuse(tube(gate_act_x, yc, 390, slide["rod_mm"], 126, axis="Z"),
              box(gate_act_x-16, yc-16, 516, x_gate+gate_depth-(gate_act_x-16), 32, 10)), "tooling.gate_and_drive",
              "шток и вилка к нижней части шибера", sources=refs("cylinders.slide_gate.values"),
              fraction=.13, role=["moving"])

    x_chute = x_exit+cfg["outlet"]["length_mm"]
    out = cfg["outlet"]
    component("BriquetteOutlet", "Chamber", cut(box(x_exit, yc-gw/2-9, zc-gh/2-12, out["length_mm"], gw+18, gh+16),
              box(x_exit, yc-gw/2, zc-gh/2, out["length_mm"], gw, gh+8)), "periphery.outlet_and_reserve",
              "нижний выходной лоток и боковые направляющие", sources=refs("gate_params.values.cycle_model.outlet"))
    hopper_z = base["frame"]["envelope_budget"]["values"]["loading_opening_mm"]
    chute_y = 52
    y_bridge_end = 315
    y_entry = y_in-collar_feed_l
    z_high = 975
    y_turn = 230
    chute_w = y_turn-chute_y
    outlet_x = inlet_x+inlet_w
    bridge_sections = [[y_turn,z_high,1120], [y_bridge_end,z_high,1120], [y_entry,inlet_z,inlet_top]]
    bridge_upper_mid = (z_high+1120)/2
    bridge_lower_mid = (inlet_z+inlet_top)/2
    transition_slope = (bridge_upper_mid-bridge_lower_mid)/(y_entry-y_bridge_end)
    chute_turn_area_mm2 = inlet_w*(1120-z_high+inlet_h)/2 / math.hypot(1,transition_slope)
    feed_stock = fuse(box(inlet_x,chute_y,z_high,inlet_w,chute_w,hopper_z-z_high),
                      loft_y(inlet_x,outlet_x,bridge_sections),
                      box(inlet_x,y_entry,inlet_z,inlet_w,collar_feed_l,inlet_h))
    body("FeedPath", "Feed", feed_stock, chamber_src +
         [assigned("переход проходит над втулкой, затем направлен в боковую горловину")])
    bodies["FeedPath"]["roles"] = ["feed_path"]
    component("HopperAndDoser", "Feed",
              cut(box(inlet_x-8, chute_y-8, 1120, inlet_w+16, chute_w+16, hopper_z-1120),
                  box(inlet_x, chute_y, 1120, inlet_w, chute_w, hopper_z-1120)),
              "periphery.feed", "приёмный бункер и отсечка дозатора, зона вала дозатора по КД",
              sources=refs("frame.envelope_budget.values.loading_opening_mm"), role=["hopper"])
    component("FeedChuteCasing", "Feed",
              cut(fuse(box(inlet_x-4, chute_y-4, z_high-4, inlet_w+8, chute_w+4, 1120-z_high+4),
                       loft_y(inlet_x-4,outlet_x+4,[[yy,low-4,high+4] for yy,low,high in bridge_sections])),
                  feed_stock, box(inlet_x-12, chute_y-12, 1120, inlet_w+24, chute_w+24, 10)),
              "periphery.feed", "кожух перехода над колонной", fraction=.25)
    bodies["HopperAndDoser"].update(base_share=.75, equivalent_mass_kg=mass["periphery"]["feed"]*.75)

    # Dimensions absent from the released product datasheets are provisional
    # installation allowances, identified in each body and in the interfaces.
    mp = base["motor"]["values"]
    ml, mw, mh = mp["envelope_L_AC_HD_mm"]
    motor_x, motor_y, motor_z = 370, 975, 110
    component("MainMotor", "Station", box(motor_x, motor_y, motor_z, ml, mw, mh),
              "station.main_motor", "ориентация вала к задней части, двигатель IM B3",
              sources=refs("motor.values"))
    component("MotorCoupling", "Station", box(305, 1040, 215, 65, 340, 250),
              "station.pump_combination_drive", "резерв по оси двигателя, габарит фланца уточнить",
              sources=refs("station.shaft_connection.values"))
    component("MainPump", "Station", box(45, 995, 160, 260, 430, 360),
              "station.main_pump", "монтажная огибающая AH180, порты и центры по паспорту поставки",
              sources=refs("pump.catalog.values"))
    tank_l, tank_w, tank_h = base["station"]["construction"]["values"]["vented_tank_outer_mm"]
    wall = base["station"]["construction"]["values"]["vented_tank_wall_mm"]
    st_src = refs("station.construction.values", "station.thermal_and_volumes.values")
    # The tank can coexist with the main equipment only off to the side.
    tank_l, tank_w = tank_w, tank_l
    tank_x, tank_y, tank_z = 12, 65, 15
    tank_box = box(tank_x,tank_y,tank_z,tank_l,tank_w,tank_h)
    tank_inner = box(tank_x+wall,tank_y+wall,tank_z+wall,tank_l-2*wall,tank_w-2*wall,tank_h-2*wall)
    component("VentedTank", "Station", cut(tank_box, tank_inner), "station.vented_tank",
              "корпус бака с внутренними перегородками и опорами в квоте массы", sources=st_src)
    thermal = base["station"]["thermal_and_volumes"]["values"]
    oil_density = cfg["oil"]["density_kg_m3"]
    open_oil_L = thermal["vented_oil_L"]
    base_oil_kg = mass["station"]["plant_oil"]
    fill = hyd["vessel"]
    open_oil_share = open_oil_L*oil_density*.001/base_oil_kg
    prefill_oil_share = fill["base_oil_L"]*oil_density*.001/base_oil_kg
    body("PlantOil", "Station", box(tank_x+wall,tank_y+wall,tank_z+wall,tank_l-2*wall,tank_w-2*wall,
              open_oil_L*1e6/((tank_l-2*wall)*(tank_w-2*wall))), st_src,
         row="station.plant_oil", material="hydraulic oil", fraction=open_oil_share)
    bodies["PlantOil"]["density_kg_m3"] = oil_density
    pipe_oil_box = box(45,795,185,350,120,55)
    component("PipeOil", "Station", pipe_oil_box, "station.plant_oil",
              "эквивалент остатка инвентаря масла в линиях и арматуре вне баков и ГЦ",
              sources=st_src, fraction=1-open_oil_share-prefill_oil_share)
    component("StationBase", "Station", compound(box(30, 975, 0, 1510, 500, motor_z),
              box(tank_x,tank_y,0,tank_l,tank_w,tank_z)), "station.base",
              "подмоторный подрамник и стойка бака", sources=st_src)
    tf = fill["envelope"]
    tf_x, tf_y, tf_z = (tf[k+"_mm"] for k in ("x","y","z"))
    tf_end_wall = tf["end_wall_mm"]
    original_mount_kg = 10
    mount_share = original_mount_kg/mass["station"]["prefill_vessel"]
    tf_inside = tube(tf_x+tf_end_wall, tf_y, tf_z, tf["ID_mm"], tf["inner_length_mm"])
    body("PrefillVessel", "Station", cut(
         tube(tf_x, tf_y, tf_z, tf["OD_mm"], tf["outer_length_mm"]), tf_inside),
         fill["sources"]+[fill["assumption"]], row="station.prefill_vessel", fraction=1-mount_share)
    saddle_z, uprights = tf_z-tf["OD_mm"]/2-20, []
    for xs in (330,460):
        uprights.append(fuse(
            box(xs,55,0,24,10,saddle_z),
            box(xs,765,0,24,15,saddle_z),
            cut(box(xs,55,saddle_z,24,725,55), tube(xs,tf_y,tf_z,tf["OD_mm"],24))))
    component("PrefillVesselMounts", "Station", compound(*uprights), "station.prefill_vessel",
              "стойки по обе стороны открытого бака, седловые поверхности цилиндрического сосуда; "
              "эквивалент креплений и арматуры по исходной квоте",
              sources=[ENG+"#build_mass.station.prefill_vessel"], fraction=mount_share)
    body("PrefillOil", "Station",
         {"partial_cylinder_mm":[tf_x+tf_end_wall,tf_y,tf_z,tf["ID_mm"],tf["inner_length_mm"],
                                 fill["oil_L"]/fill["gross_L"]]},
         fill["sources"]+[fill["assumption"]], row="station.plant_oil", material="hydraulic oil",
         fraction=prefill_oil_share)
    bodies["PrefillOil"]["density_kg_m3"] = oil_density
    x_header = hyd["header_X_mm"]
    bell_base = hyd["bell_base_Z_mm"]
    bell_top = hyd["bell_top_Z_mm"]
    component("PrefillValve", "Station", tube(x_header,yc,bell_base,130,bell_top-bell_base,100,"Z"),
              "station.prefill", "Bell SVF-100 вертикально; верхний присоединительный узел и обойма по КД",
              sources=refs("valves.parts.prefill.values")+["calc/T-1.9e/sources.yaml#hydraulics.prefill"])
    component("PrefillInlet", "Station", tube(x_header,yc,bell_top,137,tf_z-tf["OD_mm"]/2-bell_top,125,"Z"),
              "station.headers_filter_and_tubes", "подвод A к Bell; стенка 6 мм в монтажной огибающей",
              sources=refs("valves.model.values.metering.fill_pipe"), fraction=.05)
    pf_width = hyd["prefill_block_envelope_mm"][1]
    pf_height = hyd["prefill_block_envelope_mm"][2]
    component("PrefillBlock", "Station", cut(
              box(x_header-55, yc-pf_width/2, bell_base-pf_height, x_cap-x_header+55, pf_width, pf_height),
              *channel_tools["pf"]), "station.headers_filter_and_tubes",
              "сверлёный переход от вертикального Bell к двум проходам крышки; подгонка габарита к плоскости крышки",
              sources=[CHANNELS+"#prefill_block_envelope_mm"], fraction=.23)
    component("PressureBlock", "Station",
              cut(box(x_cap-88,yc+20,400,88,68,183), *channel_tools["ma"]),
              "station.headers_filter_and_tubes", "сверлёный подвод P0/HP/MH/MA непосредственно к дну",
              sources=[CHANNELS+"#channels"], fraction=.12)
    md_mass = base["valves"]["parts"]["decompression"]["values"]["mass_kg"]
    md_share = md_mass/mass["station"]["metering_and_decompression"]
    component("DecompressionBlock", "Station",
              cut(box(x_cap-75, yc-116, 418, 75, 124, 158), *channel_tools["md"]),
              "station.metering_and_decompression", "Huade LC40/LFA40 на нижнем блоке дна; отсечка MD",
              sources=refs("valves.parts.decompression.values")+[CHANNELS+"#channels"], fraction=md_share)
    component("MeteringBlock", "Station", box(70, 780, 330, 260, 160, 200),
              "station.metering_and_decompression", "плиты и золотники возле выхода насоса",
              sources=refs("valves.parts.spool.values", "valves.parts.lc25.values"), fraction=1-md_share)
    component("PilotProtection", "Station", box(1305, 1030, 295, 175, 300, 140),
              "station.pilot_checks_and_protection", "сервисный блок пилота и защиты",
              sources=refs("valves.parts.pilot_small.values"))
    component("PilotAccumulator", "Station", box(100, 1510, 125, 220, 230, 500),
              "station.pilot_accumulator_and_block", "место единственного пилотного ГА",
              sources=refs("station.pilot.values"))
    component("AuxiliaryPumps", "Station", box(350, 1510, 125, 245, 220, 255),
              "station.pilot_and_cooling_pumps", "монтажная зона тандема и циркуляционного насоса")
    component("Cooler", "Station", box(645, 1520, 250, 560, 180, 300),
              "station.cooler_circuit", "зона теплообменника и доступа к водяным портам",
              sources=refs("station.thermal_and_volumes.values"))
    component("HydraulicHeaders", "Station", cut(box(40, 780, 130, 450, 160, 160), pipe_oil_box),
              "station.headers_filter_and_tubes", "монтажная зона фильтров и остальных труб, за вычетом задних блоков",
              fraction=.60)
    component("PriorityValve", "Station", box(520, 800, 170, 170, 155, 100),
              "station.priority_assembly", "зона трёхходового компенсатора",
              sources=refs("valves.parts.priority.values"))
    component("ElectricalCabinet", "Guards", box(1310, 1510, 220, 210, 250, 775),
              "periphery.electrical", "шкаф, пускатель, датчики и проводка")
    end_x, end_y, guard_h = x_chute, 1800, 1780
    component("GuardsClosed", "Guards",
              compound(cut(box(10, 45, 120, end_x-10, 10, guard_h-120),
                           box(inlet_x-12, 44, z_high-8, inlet_w+24, 12, guard_h-z_high+8)),
                       box(10, end_y-10, 120, end_x-10, 10, guard_h-120),
                       box(0, 45, 120, 10, end_y-45, guard_h-120),
                       cut(box(end_x, 55, 120, 10, end_y-65, guard_h-120),
                           box(end_x, yc-110, zc-55, 10, 220, 125)),
                       cut(box(10, 55, guard_h, end_x-10, end_y-65, 10),
                           box(inlet_x-12, 55, guard_h, inlet_w+24, chute_w+20, 10))),
              "periphery.guards", "закрытые двери, верхняя панель, проход в защищённый выходной тоннель")

    movable = cfg["mechanics"]
    gate_stroke = movable["gate_travel_mm"]
    shoe_work = movable["shoe_travel_mm"]
    poses = {
        "nominal": {},
        "press_end": {},
        "home": {"Ram": [-press_mm,0,0]},
        "mid_work": {"Ram": [eject_mm/2-press_mm,0,0]},
        "ram_mid_installed": {"Ram": [install_mm/2-press_mm,0,0]},
        "fill": {"Ram": [-press_mm,0,0], "Shoe": [0,0,shoe_work]},
        "shoe_mid": {"Shoe": [0,0,shoe_work/2]},
        "shoe_mid_installed": {"Shoe": [0,0,shoe["stroke_mm"]/2]},
        "shoe_upper_limit": {"Ram": [-press_mm,0,0], "Shoe": [0,0,shoe["stroke_mm"]]},
        "gate_mid": {"Slide": [0,0,-gate_stroke/2]},
        "gate_open": {"Slide": [0,0,-gate_stroke]},
        "eject": {"Ram": [eject_mm-press_mm,0,0], "Slide": [0,0,-gate_stroke], "Shoe": [0,0,shoe_work]},
        "installed_end": {"Ram": [install_mm-press_mm,0,0], "Slide": [0,0,-gate_stroke], "Shoe": [0,0,shoe_work]},
        "gate_limit": {"Slide": [0,0,-slide["stroke_mm"]]},
    }

    def face(nodes, x=None, y=None, z=None, *, dimensions, fasteners, load, gaps, sources):
        return {"nodes": nodes, "datum_mm": {k:v for k,v in (("X",x),("Y",y),("Z",z)) if v is not None},
                "mating_dimensions": dimensions, "fasteners": fasteners, "loads_at_315_bar_N": load,
                "clearances": gaps, "sources": sources}

    interfaces = {
        "I01": face(["Frame", "Columns"], x=x_back, dimensions={
            "bearing_planes_X_mm":[x_back, xr, xf, x_exit], "square_mm":[pitch,pitch],
            "column_hole_mm":col_d, "d_w_min_mm":nd, "washer_OD_ID_t_mm":[wd,col_d,wt],
            "washer_chamfer_or_radius_min_mm":2, "washer_hardened": True,
            "rear_plate_cert_Rp0_2_min_MPa": rear["required_certified_Rp_min_MPa"],
            "rear_plate_cert_Rm_min_MPa": rear["required_certified_Rm_min_MPa"],
            "rear_plate_cert_thickness_mm":t_rear},
            fasteners=columns["thread"], load={"preload_per_column":columns["preload_per_N"],
            "external_reaction_per_column_symmetric":force_N/4}, gaps={"radial_column_in_plate_mm":(col_d-mid_d)/2},
            sources=rear_src+col_src+[KD+"#1–3"]),
        "I02": face(["RearPlate","CylinderCollar","CompressionNeck","RodHead"], x=xr, dimensions={
            "collar_ID_OD_mm":[collar_id,collar_od], "rear_bore_mm":fixed["rear_plate_bore_mm"],
            "rear_bush_bearing_X_mm":x_back, "neck_ID_OD_mm":[neck_id,collar_id],
            "external_rapid_ports_count":0}, fasteners={
            "thread":"M345×8","engagement_mm":mount["engagement_mm"],"preload_N":mount["preload_N"],
            "flange_bolts_count":mount["flange_bolts_count"]},
            load={"press_in_compression":force_N,"reverse_at_gland_flange":mount["reverse_N"]},
            gaps={"neck_radial_to_plate_mm":stack["gaps_mm"]["neck_in_plate_radial"]},
            sources=rear_src+cyl_src+[KD+"#4,11"]),
        "I03": face(["FrontPlate","Chamber","Outlet"], x=xf,
            dimensions={"opening_YZ_mm":[gw,gh], "proof_contact_ID_OD_mm":front["proof_contact_ID_OD_mm"],
            "window_XY_mm":[win,w],"roof_length_mm":roof}, fasteners="опорный уступ, удержание камеры по КД",
            load={"axial":force_N}, gaps={"gate_stack_mm":gate_depth,"outlet_Y_per_side_mm":(gw-w)/2},
            sources=front_src+chamber_src+[assigned("карман шибера перед плитой")]),
        "I04": face(["PrepressShoe","Chamber","ShoeMount","ShoeCylinder"], z=z_top,
            dimensions={"window_XY_mm":[win,w],"working_lift_mm":shoe_work,"installed_stroke_mm":shoe["stroke_mm"],
                        "cylinder_mount_Z_mm":shoe_mount_z,"cylinder_mount_shaft_clear_mm":shoe["rod_mm"]+4},
            fasteners="крышка и направляющие, схема крепления по КД", load={"cap_theoretical":area_mm2(shoe["bore_mm"])*31.5},
            gaps={"per_side_mm":gap, "freeboard_mm":cfg["sequence"]["feed_overlap"]["freeboard_mm"]},
            sources=chamber_src+refs("cylinders.shoe.values","gate_params.values.cycle_model.sequence.feed_overlap")),
        "I05": face(["GateSlide","GateCylinder","FrontPlate"], x=x_gate,
            dimensions={"stroke_mm":slide["stroke_mm"],"work_mm":gate_stroke,"liner_depth_mm":gate_tip},
            fasteners="ступень и тыльный крепёж накладки; вилка к штоку",
            load={"gate_support":force_N,"drive_cap_theoretical":area_mm2(slide["bore_mm"])*31.5},
            gaps={"open_to_channel_Z_mm":gate_stroke-(gate_h+h)/2},
            sources=refs("cylinders.slide_gate.values","wear_parts.values.parts.gate_and_blade")+chamber_src),
        "I06": face(["HopperAndDoser","PrechamberLiner","DieLiner"], y=y_in,
            dimensions={"load_Z_mm":hopper_z, "side_inlet_XZ_mm":[inlet_w,inlet_h], "chamber_window_XY_mm":[win,w]},
            fasteners="съёмный фланец на боковой кассете", load={"isolate_from_press":0},
            gaps={"shoe_freeboard_mm":cfg["sequence"]["feed_overlap"]["freeboard_mm"]},
            sources=chamber_src+refs("frame.envelope_budget.values","gate_params.values.cycle_model.sequence.feed_overlap")+
            [assigned("горловина по верхней кромке входа модели фаз")]),
        "I07": face(["StationBase","MainMotor","MainPump","Station"], z=motor_z,
            dimensions={"motor_foot_AB_mm":mp["foot_centers_A_B_mm"], "motor_hole_K_mm":mp["foot_hole_K_mm"],
            "shaft_axis_YZ_mm":[motor_y+mw/2,motor_z+mp["shaft_axis_height_H_mm"]],
            "shaft_D_E_mm":mp["shaft_D_E_mm"], "shaft_shoulder_to_first_foot_mm":mp["shaft_shoulder_to_first_foot_C_mm"],
            "pressure_bar":main["p_relief_bar"]},
            fasteners="лапы IM B3, колокол и муфта МУВП; паспортные порты AH180 открыты",
            load={"motor_weight":mp["mass_kg"]*9.80665},
            gaps={"access_from_positive_Y":"сервисные двери"},
            sources=refs("motor.values","pump.catalog.values","station.shaft_connection.values","station.construction.values")),
        "I08": face(["GuardsClosed","Frame"], y=end_y-10,
            dimensions={"interlock_locations_mm":[[805,1790,1150],[590,55,1150],[10,800,1150]]},
            fasteners="рамные петли и аппарат блокировки на неподвижной стойке",
            load={"mechanically_isolated":0}, gaps={"doors":"закрыты во всех проверяемых позах"},
            sources=["ops/criteria/design_criteria.yaml#criteria.C-SAFE-01",assigned("зоны датчиков и внешнего доступа")]),
        "I09": face(["MainRodAndPiston","FloatingCoupling","Punch","PunchGuide","DieLiner"], x=x_rod_end_home,
            dimensions={"rod_end_at_home_X_mm":x_rod_end_home, "punch_face_at_home_X_mm":x_home,
                        "guide_entry_X_mm":guide_x, "guide_end_X_mm":x_home, "punch_section_YZ_mm":[wp,hp],
                        "guide_land_mm":guide_land_mm,"guide_recess_ID_mm":guide_recess_ID_mm,
                        "joint_depth_mm":joint_depth,"joint_head_mm":joint_head_d,"joint_stem_mm":joint_stem_d},
            fasteners="разъёмный удерживающий упор в гнезде штока и крепёж кассеты к торцу камеры; детали по КД",
            load={"axial":force_N,"reverse":mount["reverse_N"]},
            gaps={"radial_joint_float_mm":radial_float,"guide_per_side_mm":guide_gap,
                  "joint_reverse_lost_motion_mm":axial_joint_gap,
                  "relative_alignment_mm":guide_align,"liner_per_side_mm":gap},
            sources=cyl_src+chamber_src+[KD+"#14–15","calc/T-2.10/sources.yaml#punch_guidance",
                assigned("прижимная площадка закалённая; контроль фреттинга и соосности кассеты с каналом")]),
        "I10": face(["RearHead","MainTube","RapidStemAndPiston","HeadSmallParts"], x=x_bore,
            dimensions={"PCD_mm":cap_pcd,"hole_mm":bolt_bore,"fast_feed_mm":feed_drill,
                        "fast_feed_centres_offset_mm":branch_centres,"bore_and_rod_mm":[bore,rod_d],
                        "inner_stage_mm":[fast_d,stem_d],"stroke_mm":install_mm},
            fasteners={"count":cap_bolts,"size":"M30×3,5","grade":"10.9","preload_per_bolt_N":210000,
                       "qualification":"VDI 2230 с Φ_en на реальном пятне, FKM 10⁷ на выходах Ø24 и глухой расточке"},
            load={"bottom_proof":force_N}, gaps={"piston_to_bottom_at_home_mm":unswept_mm,
                "piston_to_gland_limit_mm":axial["installed_end"]["main_piston_to_gland_axial_mm"],
                "rapid_piston_to_gland_limit_mm":stack["gaps_mm"]["fast_piston_to_gland_axial"]},
            sources=cyl_src+[KD+"#10–11,16","calc/T-1.9e/plate/rapid_strength.json"]),
        "I11": face(["RearHead","PrefillBlock","PrefillValve","DecompressionBlock","PrefillVessel","PrefillVesselMounts"], x=x_cap,
            dimensions={"bell_mount_XZ_mm":[x_header,bell_base],"prefill_DN_mm":100,
                        "prefill_vessel_gross_L":fill["gross_L"],"OR8_mm":hyd["washer_orifice_mm"]},
            fasteners="обойма Bell на 400 бар и крепление Huade LC40/LFA40; паспортные плоскости и каналы по КД",
            load={"PF_and_MD_design_bar":main["p_relief_bar"],"tank_gauge_bar":fill["limit_gauge_bar"]},
            gaps={"fill_pipe_free_height_mm":tf_z-tf["OD_mm"]/2-bell_top},
            sources=[KD+"#8,12–13",CHANNELS,"calc/T-1.9e/sources.yaml#hydraulics.prefill",*fill["sources"]]),
        "I12": face(["MainMotor","MainPump","ElectricalCabinet","StationBase"], z=motor_z,
            dimensions={"motor_kW":mp["nominal_kW"],"power_setting_kW":cfg["pump"]["main_shaft_limit_kW"],
                        "installed_kW":params["drive"]["installed_kW"],"motor_shelf_foot_AB_mm":mp["foot_centers_A_B_mm"]},
            fasteners="лапы IM B3 и плавный пуск УПП1-37К; проверить ток ветви по паспорту",
            load={"motor_weight":mp["mass_kg"]*9.80665}, gaps={"access":"съёмная панель ограждения со стороны +Y"},
            sources=refs("motor.values","station.drive_start.values")+[KD+"#6–7,9"]),
    }
    interfaces["I03"]["sources"].append(KD+"#5")
    interfaces["I07"]["sources"].append(KD+"#6–9")
    interfaces["I01"]["mating_dimensions"]["base_mass_kg"] = base["mass"]["values"]["total_kg"]
    interfaces["I01"]["sources"].append(KD+"#9")
    guide_poses = {}
    for name, shifts in poses.items():
        ram_shift = shifts.get("Ram", [0,0,0])[0]
        guide_poses[name] = dict(face_X_mm=x_p+ram_shift, heel_X_mm=x_connection+ram_shift,
                                 travel_mm=press_mm+ram_shift)
        if name in axial:
            assert math.isclose(guide_poses[name]["face_X_mm"], xr+axial[name]["punch_face_X_mm"])
    return {
        "base":BASE, "status":"Мастер-компоновка D-GK-48. Статус приёмки определяется гейтами и ведомостью.",
        "coordinates":{"global":"правая тройка, Z=0 пол, X к выдаче, Y поперёк",
            "translations_mm":{"Frame":[xr,yc,zc],"Chamber":[x_home,yc,zc],
              "MainCylinder":[x_bore,yc,zc],"Station":[motor_x,motor_y,motor_z],
              "Ram":[x_home,yc,zc],"Shoe":[shoe_x,yc,z_top],"Slide":[x_gate,yc,zc],
              "Feed":[x_window,chute_y,hopper_z],"Guards":[0,0,0]},
            "sources":[assigned("раскладка от пола и оси; координаты тел записаны в глобальной СК"),
                       *rear_src, *front_src, *chamber_src]},
        "strokes":{"main":{"home_mm":0,"mid_active_mm":eject_mm/2,"press_mm":press_mm,"eject_mm":eject_mm,
                           "installed_end_mm":install_mm, "working_range_mm":main["working_range_mm"]},
                   "shoe":{"closed_mm":0,"park_mm":shoe_work,"installed_end_mm":shoe["stroke_mm"]},
                   "gate":{"closed_mm":0,"open_mm":gate_stroke,"installed_end_mm":slide["stroke_mm"]},
                   "sources":[*chamber_src,*cyl_src,
                    *refs("cylinders.shoe.values","cylinders.slide_gate.values","gate_params.values.raw.dose_kg"),
                    STACK+"#poses"]},
        "poses":poses,"bodies":bodies,"interfaces":interfaces,
        "motion_pairs":[["Punch","DieLiner"],["Punch","PunchGuide"],
            ["MainRodAndPiston","RodHead"],["MainRodAndPiston","RapidStemAndPiston"],
            ["FloatingCoupling","MainRodAndPiston"],["PrepressShoe","PrechamberLiner"],
            ["PrepressShoe","DieLiner"],["GateLining","FrontPlate"],["GateLining","Punch"],
            ["GateRodAndClevis","GateCylinder"]],
        "punch_guide": {
            "punch_width_mm":wp,"punch_height_mm":hp,"guide_length_mm":guide_land_mm,
            "guide_per_side_mm":guide_gap,"liner_per_side_mm":gap,"alignment_mm":guide_align,
            "radial_float_mm":radial_float,"cassette_end_X_mm":x_home,"liner_end_X_mm":x_gate,
            "E_MPa":rear["elastic_modulus_MPa"],"proof_N":force_N,
            "eject_bound_N":main_body["rapid_and_cover_screen"]["fast_proof_N"],
            "punch_mass_kg":mass["tooling"]["punch_and_carriage"]+mass["wear"]["punch_tip"],
            "guide_bearing_length_mm":25,"guide_bearing_width_mm":40,"bearing_thickness_mm":10,
            "stroke_poses":guide_poses,"press_end_mm":press_mm,
            "sources":[STACK+"#poses",KD+"#14–15","calc/T-2.10/sources.yaml#punch_guidance",
                       assigned("податливость планки по сжатию и изгиб консоли пуансона; размеры пятна опоры для расчёта")],
        },
        "geometry_checks":{
            "hopper_opening_height_mm":hopper_z,"feed_opening_area_mm2":win*w,"rear_plate":plate["material"],
            "feed_turn_normal_area_estimate_mm2":chute_turn_area_mm2,"rear_plate_external_fast_ports":0,
            "piston_to_cap_min_mm":unswept_mm,"axis_Z_mm":zc,
            "fill_passage_probe":box(x_window, y_in, z_top, win, w, inlet_top-z_top),
            "source":[*rear_src,*chamber_src,*cyl_src,STACK+"#poses",KD+"#4",
                      assigned("проверка продольной сборки и фактического окна")],
        },
        "hydraulics":hyd,
    }


if __name__ == "__main__":
    layout = make_layout()
    (ROOT / "design/layout.a20.yaml").write_text(
        yaml.safe_dump(layout, allow_unicode=True, sort_keys=False, width=110), encoding="utf-8", newline="\n")
