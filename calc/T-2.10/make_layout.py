"""Resolve the released A2-0 dimensions and write the standalone CAD input."""

import math
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]
BASE = "calc/T-1.9d/a2-0_base.yaml"
ENG = "calc/T-1.9/engineering.py"
GEOM = "calc/T-1.9/calculate.py"
KD = "docs/KD_requirements.md"
base = yaml.safe_load((ROOT / BASE).read_text(encoding="utf-8"))
plate = yaml.safe_load((ROOT / "calc/T-2.10/plate_sheet.yaml").read_text(encoding="utf-8"))
params = base["gate_params"]["values"]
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
            if equiv:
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
    xr, yc, zc = 780, 470, 650
    x_back = xr - rear["plate_mm"][2]
    xf = xr + columns["clear_support_span_mm"]
    x_exit = xf + front["plate_mm"][2]
    gate_depth = 25
    x_gate = xf - gate_depth
    chamber = params["chamber"]
    w, h = chamber["section_mm"]
    x_home = x_gate - chamber["length_mm"]
    x_window = x_home + chamber["approach_stroke_mm"]
    win = cfg["mechanics"]["feed_length_mm"]
    x_roof = x_window + win
    roof = cfg["mechanics"]["roof_mm"]
    assert x_roof + roof == x_gate
    gap = chamber["clearance_per_side_mm"]
    r_mm = 1.0
    z_top = zc + h / 2
    dose_kg = params["raw"]["dose_kg"]
    press_mm = chamber["length_mm"] - dose_kg * 1e9 / (chamber["in_die_density_kg_m3"] * w * h)
    cushion_mm = cfg["mechanics"]["main_cushion_mm"]
    install_mm = main["stroke_mm"]
    eject_mm = install_mm - cushion_mm
    gw = front["opening_mm"][0]
    gh = front["opening_mm"][1]
    rear_src = refs("frame.rear.values")
    front_src = refs("frame.front.values")
    col_src = refs("frame.columns.values")
    chamber_src = refs("gate_params.values.chamber", "gate_params.values.cycle_model.mechanics")
    y_front = yc - front["plate_mm"][0] / 2
    z_front = zc - front["plate_mm"][1] / 2
    r_yz = [(yc + yy, zc + zz) for yy, zz in rear["rapid_centers_xy_mm"]]
    pitch = columns["square_pitch_mm"]
    corners = [(yc + dy, zc + dz) for dy in (-pitch / 2, pitch / 2) for dz in (-pitch / 2, pitch / 2)]
    col_d = columns["plate_hole_mm"]
    t_rear = rear["plate_mm"][2]
    t_front = front["plate_mm"][2]
    body("RearPlate", "Frame", cut(
        box(x_back, yc - rear["plate_mm"][0] / 2, zc - rear["plate_mm"][1] / 2,
            *[t_rear, *rear["plate_mm"][:2]]),
        tube(x_back, yc, zc, rear["bore_mm"], t_rear),
        *(tube(x_back, y, z, rear["rapid_port_mm"], t_rear) for y, z in r_yz),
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
        body(f"Column{i}", "Frame", fuse(tube(x_col, y, z, mt, nt + wt),
             tube(x_back, y, z, mid_d, cl - 2 * (nt + wt)),
             tube(x_exit, y, z, mt, nt + wt)), col_src + [assigned("резьба гладкой огибающей по номинальному диаметру")],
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

    component("BaseFrame", "Frame", compound(box(530, 95, 10, 1035, 850, 105),
              box(x_back, 150, 115, t_rear, 640, z_front - 115),
              box(xf, 150, 115, t_front, 640, z_front - 115),
              box(530, 100, 0, 1035, 40, 10), box(530, 900, 0, 1035, 40, 10)),
              "frame.base_and_mounts", "огибающие сварной опоры и пятки на полу")
    component("BaseWelds", "Frame", box(800, 155, 115, 435, 10, 8),
              "frame.wire_deposited", "припуск швов на открытой верхней кромке основания")

    collar_id, collar_od = rear["main_collar_ID_OD_mm"]
    collar_l = rear["main_collar_axial_mm"]
    bod, bore, barrel_l = main_body["barrel_dimensions_mm"]
    rod_d, rod_l = main_body["rod_dimensions_mm"]
    head_d, head_l, cap_pcd = main_body["head_OD_depth_PCD_mm"]
    x_gland = xr + collar_l
    x_bore = x_gland - barrel_l
    x_cap = x_bore - head_l
    x_gland_end = x_gland + head_l
    unswept_mm = 15
    piston_l, piston_d, gland_id = 65, bore - 1, 183
    x_rod_home = x_bore + unswept_mm
    x_rod_end_home = x_rod_home + rod_l
    cyl_src = refs("cylinders.main_body.values", "cylinders.main.values")
    body("MainTube", "MainCylinder", tube(x_bore, yc, zc, bod, barrel_l, bore),
         cyl_src, row="main_cylinder.barrel")
    body("CylinderCollar", "MainCylinder", tube(xr, yc, zc, collar_od, collar_l, collar_id),
         rear_src, row="main_cylinder.mounting_collar")
    head_fraction = head_d**2 / (2 * head_d**2 - gland_id**2)
    body("RearHead", "MainCylinder", tube(x_cap, yc, zc, head_d, head_l),
         cyl_src + [f"{ENG}#cylinder_screen"], row="main_cylinder.two_heads", fraction=head_fraction)
    body("RodHead", "MainCylinder", tube(x_gland, yc, zc, head_d, head_l, gland_id),
         cyl_src + [f"{ENG}#cylinder_screen"], row="main_cylinder.two_heads", fraction=1-head_fraction)
    x_rod = x_rod_home + press_mm
    body("MainRodAndPiston", "Ram", fuse(tube(x_rod, yc, zc, rod_d, rod_l),
         tube(x_rod, yc, zc, piston_d, piston_l, rod_d)),
         cyl_src + [f"{ENG}#cylinder_screen", f"{GEOM}#make_params", *chamber_src],
         row="main_cylinder.rod_and_piston", role=["moving"])
    component("HeadSmallParts", "MainCylinder", box(x_cap+5, yc+105, zc+220, 90, 90, 40),
              "main_cylinder.fasteners_seals_and_small_parts", "внешняя огибающая крепежа и арматуры крышек")
    component("MainOilAllowance", "MainCylinder", tube(x_bore, yc, zc, bore, unswept_mm),
              "main_cylinder.oil", "эквивалент заправки в неизменном донном кармане; рабочие полости зависят от позы",
              sources=[f"{GEOM}#make_params"])
    rapid_piston_l, rapid_end_allowance = 40, 10
    rapid_l = rapid["stroke_mm"]+rapid_piston_l+2*rapid_end_allowance
    for i, (y, z) in enumerate(r_yz, 1):
        x_fast = xr-rapid_l
        x_fast_rod = x_fast+rapid_end_allowance
        rapid_src = refs("cylinders.rapid.values", "frame.rear.values.rapid_centers_xy_mm")
        component(f"FastCylinder{i}", "MainCylinder",
                  tube(x_fast, y, z, 102, rapid_l, rapid["bore_mm"]), "tooling.rapid_cylinders",
                  "огибающая Ø102 проходит в Ø110; ход плюс 40 мм на поршень и два торцевых резерва по 10 мм",
                  sources=rapid_src, fraction=.33)
        component(f"FastRod{i}", "Ram", fuse(
                  tube(x_fast_rod+press_mm, y, z, rapid["rod_mm"], x_rod_end_home-x_fast_rod),
                  tube(x_fast_rod+press_mm, y, z, rapid["bore_mm"]-1, rapid_piston_l, rapid["rod_mm"])),
                  "tooling.rapid_cylinders", "длина штока по текущему соединению с траверсой",
                  sources=rapid_src, fraction=.17, role=["moving"])

    # The rail/crosshead is placed against the rod at its computed connection.
    # The punch is placed at its process datum. A signed incompatibility is
    # kept in the master instead of altering either datum.
    x_connection = x_rod_end_home + press_mm
    crosshead = fuse(box(x_connection, yc-292, zc-102, 40, 64, 139),
                     box(x_connection, yc+228, zc-102, 40, 64, 139),
                     box(x_connection, yc-292, zc-142, 40, 584, 40),
                     box(x_connection, yc-23, zc-102, 40, 46, 22),
                     tube(x_connection, yc, zc, 180, 40))
    component("Crosshead", "Ram", crosshead, "tooling.punch_and_carriage",
              "траверса по оси штока и симметричным связям быстрых цилиндров",
              sources=[f"{ENG}#build_mass"], fraction=140/195, role=["moving"])
    x_p = x_home + press_mm
    wear = base["wear_parts"]["values"]["parts"]
    _, _, _, tip_l = wear["punch_tip"]["pieces_mm"][0]
    wp, hp = w - 2*gap, h - 2*gap
    punch_l = 230
    body("Punch", "Ram", rounded(x_p-punch_l, yc, zc, punch_l, wp, hp, r_mm-gap),
         chamber_src + [assigned("угловой радиус отверстия 1 мм и длина направленного тела пуансона 230 мм для проверки зоны крыши"),
                        f"{BASE}#wear_parts.values.parts.punch_tip"],
         row="tooling.punch_and_carriage", equiv=True, role=["punch", "moving"],
         fraction=55/195, pair="DieLiner")
    # Keep one physically contiguous gauged profile. The nose mass is tracked
    # by its actual profile and material independently of the aggregate shank.
    tip_area_mm2 = wp*hp - (4-math.pi)*(r_mm-gap)**2
    bodies["Punch"]["nose"] = {"reference_row":"wear.punch_tip", "material":"MAGSTRONG H450",
                             "depth_mm":tip_l, "mass_kg":tip_area_mm2*tip_l*7850e-9}

    dl = wear["die_and_channel"]["pieces_mm"][0][3]
    die_box = box(x_home, yc - w/2-dl, zc - h/2-dl, chamber["length_mm"], w+2*dl, h+2*dl)
    body("DieLiner", "Chamber", cut(
        die_box, rounded(x_home, yc, zc, chamber["length_mm"], w, h, r_mm),
        box(x_window, yc-w/2, z_top-r_mm, win, w, dl+r_mm)),
        chamber_src + refs("wear_parts.values.parts.die_and_channel") +
        [assigned("съёмная кассета: огибающая вкладышей; окно проходит сквозь верхнюю стенку")],
        row="wear.die_and_channel", role=["chamber_liner"], equiv=True, pair="Punch")
    shell_w, shell_z_below, shell_z_above = 265, 100, 95
    component("ChamberAndRoof", "Chamber",
              cut(box(x_home, yc-shell_w/2, zc-shell_z_below, chamber["length_mm"], shell_w, shell_z_below+shell_z_above),
                  die_box, box(x_window, yc-w/2, z_top, win, w, shell_z_above),
                  box(x_home, yc-w/2, zc-h/2, chamber["length_mm"], w, h)),
              "tooling.chamber_roof_shoe", "квота корпуса с крышей и боковинами, точное сечение на КД",
              sources=chamber_src, fraction=.80)

    win_lo, y_in = yc-w/2, yc-w/2
    pre_l = wear["prechamber"]["pieces_mm"][0][2]
    pre_wall = wear["prechamber"]["pieces_mm"][0][3]
    inlet_top = zc - h/2 + cfg["sequence"]["feed_overlap"]["feed_inlet_top_z_mm"]
    inlet_x = x_gland_end + pre_wall + 2
    inlet_w = x_window + win - inlet_x
    inlet_h = win*w/inlet_w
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
    component("ShoeCylinder", "Chamber", tube(shoe_x, yc, 1190, 120, 477, shoe["bore_mm"], "Z"),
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
    component("PlantOil", "Station", box(tank_x+wall,tank_y+wall,tank_z+wall,tank_l-2*wall,tank_w-2*wall,
              90e6/((tank_l-2*wall)*(tank_w-2*wall))), "station.plant_oil",
              "суммарная заправка станции представлена в объёме масла открытого бака", sources=st_src)
    component("StationBase", "Station", compound(box(30, 975, 0, 1510, 500, motor_z),
              box(tank_x,tank_y,0,tank_l,tank_w,tank_z)), "station.base",
              "подмоторный подрамник и стойка бака", sources=st_src)
    tf_d, tf_len = 408, 680 + 2*12
    component("PrefillVessel", "Station", tube(50, 470, 1190, tf_d, tf_len),
              "station.prefill_vessel", "горизонтальный бак наполнения над задней крышкой",
              sources=[f"{ENG}#build_mass", *st_src])
    component("PrefillValve", "Station", box(x_cap-134, 370, 555, 134, 200, 230),
              "station.prefill", "клапан DG125 прямого присоединения, габарит предварительный",
              sources=refs("valves.parts.prefill.values"))
    md_mass = base["valves"]["parts"]["decompression"]["values"]["mass_kg"]
    md_share = md_mass/mass["station"]["metering_and_decompression"]
    component("DecompressionBlock", "Station", box(x_cap-120, 575, 760, 119, 150, 144),
              "station.metering_and_decompression", "Huade LC40 на напорном узле задней крышки",
              sources=refs("valves.parts.decompression.values"), fraction=md_share)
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
    component("HydraulicHeaders", "Station", box(40, 780, 130, 450, 160, 160),
              "station.headers_filter_and_tubes", "агрегированная масса коллектора, фильтров и труб; оси трасс отдельно")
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

    force_N = area_mm2(bore)*main["p_relief_bar"]/10
    overlap_mm = collar_od/2 + rear["rapid_port_mm"]/2 - abs(rear["rapid_centers_xy_mm"][0][0])
    movable = cfg["mechanics"]
    gate_stroke = movable["gate_travel_mm"]
    shoe_work = movable["shoe_travel_mm"]
    poses = {
        "nominal": {},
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
        "ram_limit": {"Ram": [install_mm-press_mm,0,0], "Slide": [0,0,-gate_stroke], "Shoe": [0,0,shoe_work]},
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
        "I02": face(["RearPlate","MainCylinder","FastCylinder"], x=xr, dimensions={
            "collar_ID_OD_mm":[collar_id,collar_od], "fast_port_mm":rear["rapid_port_mm"],
            "fast_centers_YZ_mm":r_yz, "rear_bore_mm":rear["bore_mm"]}, fasteners={
            "head_quantity":main_body["cover_bolts_quantity"], "head_PCD_mm":cap_pcd,
            "head_thread":"M30",
            "head_pitch_mm":main_body["cover_bolts_thread_M30_pitch_mm"],
            "rapid_mount":"торцы гильз с тыльной стороны бурта; паспортное крепление открыто"},
            load={"cap_theoretical":force_N}, gaps={"rapid_hole_projected_overlap_mm":overlap_mm,
            "rapid_rod_to_collar_mm":abs(rear["rapid_centers_xy_mm"][0][0])-collar_od/2-rapid["rod_mm"]/2,
            "rapid_body_clearance_to_rear_head_X_mm":xr-rapid_l-x_bore},
            sources=rear_src+cyl_src+[KD+"#4"]),
        "I03": face(["FrontPlate","Chamber","Outlet"], x=xf,
            dimensions={"opening_YZ_mm":[gw,gh], "proof_contact_ID_OD_mm":front["proof_contact_ID_OD_mm"],
            "window_XY_mm":[win,w],"roof_length_mm":roof}, fasteners="опорный уступ, удержание камеры по КД",
            load={"axial":force_N}, gaps={"gate_stack_mm":gate_depth,"outlet_Y_per_side_mm":(gw-w)/2},
            sources=front_src+chamber_src+[assigned("карман шибера перед плитой")]),
        "I04": face(["PrepressShoe","Chamber"], z=z_top,
            dimensions={"window_XY_mm":[win,w],"working_lift_mm":shoe_work,"installed_stroke_mm":shoe["stroke_mm"]},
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
        "I09": face(["MainRodAndPiston","Crosshead","Punch"], x=x_rod_end_home,
            dimensions={"rod_end_at_home_X_mm":x_rod_end_home, "punch_face_at_home_X_mm":x_home,
            "guide_entry_X_mm":x_home,"rod_diameter_mm":rod_d,"section_YZ_mm":[w,h],"installed_stroke_mm":install_mm},
            fasteners="прямая соосная передача; сопряжение не размещается",
            load={"axial":force_N,"rapid_cap_pair_theoretical":2*area_mm2(rapid["bore_mm"])*31.5},
            gaps={"rod_end_to_punch_face_at_home_signed_mm":x_home-x_rod_end_home,
                  "rod_end_to_punch_body_at_home_signed_mm":x_home-punch_l-x_rod_end_home},
            sources=cyl_src+rear_src+chamber_src+[f"{ENG}#cylinder_screen",f"{GEOM}#make_params",
                      assigned("продольная сборка с отдельным буртом и передней крышкой")]),
    }
    return {
        "base":BASE, "status":"Диагностический скелет. Выпуск узловой модели остановлен по результатам проверки.",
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
                    f"{GEOM}#make_params"]},
        "poses":poses,"bodies":bodies,"interfaces":interfaces,
        "motion_pairs":[["Punch","DieLiner"],["MainRodAndPiston","DieLiner"],
            ["MainRodAndPiston", "Punch"],["MainRodAndPiston","RodHead"],
            ["Crosshead","FrontPlate"],["PrepressShoe","PrechamberLiner"],
            ["GateLining","FrontPlate"],["GateRodAndClevis","GateCylinder"]],
        "geometry_checks":{
            "hopper_opening_height_mm":hopper_z,"feed_opening_area_mm2":win*w,"rear_plate":plate["material"],
            "feed_turn_normal_area_estimate_mm2":chute_turn_area_mm2,
            "collar_rapid_overlap_mm":overlap_mm, "base_density_kg_m3":7850,
            "piston_to_cap_min_mm":unswept_mm,
            "rod_end_ahead_of_punch_face_mm":x_rod_end_home-x_home,
            "protrusion_at_unallocated_stack_mm":x_rod_end_home-(xf-chamber["length_mm"]),
            "min_protrusion_with_zero_unswept_at_unallocated_stack_mm":
                x_rod_end_home-unswept_mm-(xf-chamber["length_mm"]),
            "source":[*rear_src, *chamber_src, *cyl_src, f"{ENG}#CLEAR_SPAN_MM",
                      f"{ENG}#STEEL_KG_PER_MM3", f"{GEOM}#make_params",
                      assigned("проверка продольной сборки и фактического окна")],
        },
        "hydraulics":hydraulics(x_cap,x_bore,x_gland,yc,zc,tank_x,tank_y,tank_z,wall),
    }


def hydraulics(x_cap, x_bore, x_gland, yc, zc, tank_x, tank_y, tank_z, wall):
    old_route = "design/hydraulics/T-2.9g_circuit.yaml"
    d1 = next(p for p in base["valves"]["model"]["values"]["decompression"] if p["name"]=="D1")
    sizes = base["valves"]["model"]["values"]["metering"]["fill_pipe"]
    a_y = yc + 82
    a_z = zc + 65

    def line(points, bore, source, pressurized, reason):
        return {"points_mm": points, "ID_mm": bore, "counts_in_V_out": pressurized,
                "sources":[source, assigned(reason)]}

    return {
        "routes": {
            "P0": line([[175,995,400],[175,780,400]],50,old_route+"#lines.P0",True,"патрубок насоса и проход напорного коллектора"),
            "HP": line([[175,780,400],[175,735,400],[175,735,a_z],[175,605,a_z]],50,
                old_route+"#lines.HP",True,"напорный тракт от коллектора к крышке, диаметр условного прохода"),
            "MH": line([[175,605,a_z],[x_cap,605,a_z],[x_cap,a_y,a_z]],40,
                old_route+"#lines.MH",True,"подвод к каналу крышки"),
            "MA": line([[x_cap,a_y,a_z],[x_bore,a_y,a_z]],66.4,old_route+"#lines.MA",True,"осевое сверление задней крышки"),
            "PF_B": line([[x_cap-20,yc,zc],[x_bore,yc,zc]],sizes["cap_ID_mm"],
                f"{BASE}#valves.model.values.metering.fill_pipe.cap_ID_mm",True,"проход от седла до полости A"),
            "PF_A": line([[x_cap-75,yc,986],[x_cap-75,yc,785]],sizes["cap_ID_mm"],
                f"{BASE}#valves.model.values.metering.fill_pipe",False,"подпитка до отсечного седла"),
            "MD_A": line([[175,650,a_z],[175,650,760]],40,
                f"{BASE}#valves.parts.decompression.values.model",True,"огибающая прохода LC40 до отсечки"),
            "D1": line([[x_cap-24,650,850],[x_cap-24+d1["length_m"]*1000,650,850]],d1["ID_mm"],
                f"{BASE}#valves.model.values.decompression.D1",False,"за отсечкой MD, длина и диаметр D1 заморожены"),
            "BD_open": {
                "points_mm": [[x_cap-14,650,850],[x_cap-14,650,520],[tank_x+95,650,475]],
                "counts_in_V_out": False, "ID_mm": None,
                "sources": [f"{BASE}#station.open_tank_discharge",
                            assigned("открытый приём, далее самотёк в бак; сечение незаполненного слива уточнить")],
            },
            "DFBD": line([[tank_x+95,650,tank_z+wall+268],[tank_x+95,650,tank_z+wall+218]],200,
                f"{BASE}#valves.model.values.decompression.diffuser",False,"концевой погружённый диффузор, только длина 50 мм"),
            "MB": line([[x_gland,yc+65,zc+115],[x_gland,800,zc+115],[x_gland+25,935,zc+115]],sizes["annulus_ID_mm"],
                f"{BASE}#valves.model.values.metering.fill_pipe.annulus_ID_mm",False,"штоковый тракт, вне полости A"),
        },
        "dead_bore_mm":15, "base_cap_dead_L":cfg["oil"]["cap_dead_L"], "oil_bulk_modulus_Pa":cfg["oil"]["bulk_modulus_Pa"],
        "proof_bar":main["p_relief_bar"], "main_bore_mm":main["bore_mm"],
        "axial_compliance_inputs":{
            "rear_deflection_mm":rear["peak_deflection_mm"],
            "front_deflection_mm":front["peak_deflection_mm"],
            "E_MPa":rear["elastic_modulus_MPa"],
            "column_body_length_mm":columns["stock_length_mm"]-2*(columns["nut_depth_mm"]+columns["washer_OD_ID_thickness_mm"][2]),
            "column_thread_length_total_mm":2*(columns["nut_depth_mm"]+columns["washer_OD_ID_thickness_mm"][2]),
            "column_body_diameter_mm":columns["nominal_body_diameter_mm"],
            "column_thread_diameter_mm":columns["thread_diameter_mm"],
            "column_thread_pitch_mm":columns["thread_pitch_mm"],
            "column_count":columns["quantity"],
            "thread_stress_diameter_coefficient":.9382,
            "sources":[*refs("frame.rear.values","frame.front.values","frame.columns.values"),f"{ENG}#frame_screen"],
        },
        "decompression_compliance_multiplier":cfg["decompression"]["compliance_multiplier"],
        "reference":[f"{GEOM}#make_params",f"{BASE}#gate_params.values.cycle_model.oil",
                     f"{BASE}#gate_params.values.cycle_model.decompression.compliance_multiplier"],
        "limitation":"Эскизная геометрия осей. Фактические камеры клапанов, штуцеры и проверка наружной огибающей трасс открыты.",
    }


if __name__ == "__main__":
    layout = make_layout()
    (ROOT / "design/layout.a20.yaml").write_text(
        yaml.safe_dump(layout, allow_unicode=True, sort_keys=False, width=110), encoding="utf-8", newline="\n")
