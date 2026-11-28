"""Dimension the twin MA galleries and compare the same loss terms on both tracts."""

from math import cos, hypot, pi, radians, sin, sqrt

from scipy.integrate import quad
from scipy.optimize import brentq

from geometry import measure


def occ_geometry(block, ma, cover):
    """Return a solid model up to the side faces of the existing MF housing."""
    inside_mm, outside_mm = block["inner_r_mm"], block["outer_r_mm"]
    height_mm, z_mm = block["gallery_height_mm"], block["gallery_floor_z_mm"]
    wall_mm = block["wall_mm"]
    center_z_mm = z_mm + height_mm / 2
    face_mm, end_mm = block["B_face_r_mm"], block["B_port_end_r_mm"]
    b_radius_mm = block["B_port_ID_mm"] / 2
    half_sweep = block["half_sweep_deg"]
    angle0 = block["first_outlet_deg"]
    text = ['SetFactory("OpenCASCADE");']
    next_tag = 100
    for domain, wall, inlet_r_mm, sweep, inlet_top_mm in (
        ("oil", 0, block["inlet_ID_mm"] / 2, half_sweep, z_mm + 1),
        ("blank", wall_mm, block["inlet_sleeve_R_mm"], half_sweep + 3.75, z_mm - wall_mm + 1),
    ):
        volumes = []
        for angle_deg in (angle0, angle0 + 180):
            next_tag += 3
            a, b, c = range(next_tag - 2, next_tag + 1)
            text.extend((
                f"Cylinder({a}) = {{0,0,{z_mm-wall},0,0,{height_mm+2*wall},"
                f"{outside_mm+wall},{radians(2*sweep):.15g}}};",
                f"Cylinder({b}) = {{0,0,{z_mm-wall-1},0,0,{height_mm+2*wall+2},"
                f"{inside_mm-wall}}};",
                f"{domain}{a}[] = BooleanDifference{{Volume{{{a}}}; Delete;}}"
                f"{{Volume{{{b}}}; Delete;}};",
                f"Rotate {{{{0,0,1}},{{0,0,0}},{radians(angle_deg-sweep):.15g}}} "
                f"{{Volume{{{domain}{a}[0]}};}}",
            ))
            u, v = cos(radians(angle_deg)), sin(radians(angle_deg))
            text.append(f"Cylinder({c}) = {{{face_mm*u:.15g},{face_mm*v:.15g},{center_z_mm},"
                        f"{(end_mm-face_mm)*u:.15g},{(end_mm-face_mm)*v:.15g},0,"
                        f"{b_radius_mm+wall}}};")
            volumes.extend((f"{domain}{a}[0]", str(c)))
        for index, (_, (x, y, _)) in enumerate(ma["axis_ends_xyz_mm"]):
            next_tag += 1
            z0_mm = cover["thickness_mm"]
            text.append(f"Cylinder({next_tag}) = "
                        f"{{{x:.15g},{y:.15g},{z0_mm},0,0,{inlet_top_mm-z0_mm},{inlet_r_mm}}};")
            volumes.append(str(next_tag))
        text.append(f"{domain}[] = BooleanUnion{{Volume{{{volumes[0]}}}; Delete;}}"
                    f"{{Volume{{{','.join(volumes[1:])}}}; Delete;}};")
    text.extend((
        'Printf("GALLERY_COUNT %g", #oil[]);',
        'Printf("BLOCK_SHELL_COUNT %g", #blank[]);',
        'oil0 = Mass Volume{oil[0]}; oil1 = Mass Volume{oil[1]};',
        'blank0 = Mass Volume{blank[0]}; blank1 = Mass Volume{blank[1]};',
        'Printf("BLOCK %.15g", oil0 + oil1);',
        'Printf("BLANK %.15g", blank0 + blank1);',
        'steel[] = BooleanDifference{Volume{blank[]}; Delete;}{Volume{oil[]}; Delete;};',
        'steel0 = Mass Volume{steel[0]}; steel1 = Mass Volume{steel[1]};',
        'Printf("STEEL %.15g", steel0 + steel1);',
    ))
    return "\n".join(text) + "\n"


def volumes(block, ma, cover, exe, scratch):
    """Independently integrate the oil domain, including the radial connector overlap."""
    a_mm, b_mm = block["inner_r_mm"], block["outer_r_mm"]
    h_mm = block["gallery_height_mm"]
    face_mm, end_mm = block["B_face_r_mm"], block["B_port_end_r_mm"]
    r_mm = block["B_port_ID_mm"] / 2
    assert hypot(end_mm, r_mm) < b_mm
    assert face_mm < a_mm < end_mm

    def overlap_area_mm2(x_mm):
        y0_mm = sqrt(max(a_mm**2 - x_mm**2, 0))
        if y0_mm >= r_mm:
            return 0.
        return 4 * quad(lambda y: min(h_mm/2, sqrt(max(0., r_mm**2-y**2))),
                        y0_mm, r_mm, epsabs=1e-4)[0]

    overlap_mm3 = quad(overlap_area_mm2, sqrt(a_mm**2 - r_mm**2), end_mm,
                       points=(a_mm,), epsabs=.01)[0]
    gallery_mm3 = radians(2*block["half_sweep_deg"]) * (b_mm**2-a_mm**2) * h_mm / 2
    inlet_mm3 = (ma["n"] * pi/4 * block["inlet_ID_mm"]**2
                 * (block["gallery_floor_z_mm"]-cover["thickness_mm"]))
    analyt_L = (inlet_mm3 + 2 * (gallery_mm3 + pi*r_mm**2*(end_mm-face_mm) - overlap_mm3)) / 1e6
    src = scratch.parent / "block_volume.geo"
    src.write_text(occ_geometry(block, ma, cover), encoding="ascii", newline="\n")
    measured = measure(exe, src)
    assert measured["GALLERY_COUNT"] == measured["BLOCK_SHELL_COUNT"] == 2, measured
    brep_L = measured["BLOCK"] / 1e6
    assert abs(analyt_L / brep_L - 1) <= .02, (analyt_L, brep_L)
    steel_L = measured["STEEL"] / 1e6
    assert abs(measured["BLANK"] / 1e6 - brep_L - steel_L) < 1e-5, measured
    return {
        "oil_analytical_L": analyt_L, "oil_BRep_L": brep_L,
        "steel_BRep_L": steel_L,
        "risers_analytical_L": inlet_mm3 / 1e6,
        "boundary": "MF housing side faces; valve cavity and auxiliary drilling beyond those faces are open",
    }


def tract(flow_L_min, phase, legacy_drill, legacy_DN125_bar, ma, block, oil, pipe, nu_mm2_s):
    """Use Darcy and the task's local K; solve the unequal flow in each pair of arms."""
    rho_kg_m3 = oil["density_kg_m3"]
    f0 = pipe["darcy_factor"]
    K = block["local_K"]
    r_mm = (block["inner_r_mm"] + block["outer_r_mm"]) / 2
    width_mm = block["outer_r_mm"] - block["inner_r_mm"]
    height_mm = block["gallery_height_mm"]
    a_slot_mm2 = width_mm * height_mm
    d_slot_mm = 2 * width_mm * height_mm / (width_mm + height_mm)
    a_drill_mm2 = pi/4 * ma["d_mm"]**2
    a_in_mm2 = pi/4 * block["inlet_ID_mm"]**2
    a_B_mm2 = pi/4 * block["B_port_ID_mm"]**2
    L_in_mm = block["gallery_floor_z_mm"] - 144.
    L_far_mm, L_common_mm = r_mm * pi/4, r_mm * pi/8
    L_B_mm = block["inner_r_mm"] - block["B_face_r_mm"]

    def losses(flow, area_mm2, d_mm, length_mm):
        if flow == 0:
            return 0., 0.
        v_m_s = flow / 60_000 / (area_mm2 * 1e-6)
        dynamic_bar = rho_kg_m3 * v_m_s**2 / 200_000
        re = v_m_s * d_mm * 1000 / nu_mm2_s
        return max(f0, 64/re) * length_mm/d_mm * dynamic_bar, dynamic_bar

    def inlet(flow):
        drill, q_drill = losses(flow, a_drill_mm2, ma["d_mm"], ma["L_mm"])
        riser, q_riser = losses(flow, a_in_mm2, block["inlet_ID_mm"], L_in_mm)
        # A mouth, rear joint, then turn and entry into the gallery.
        return drill + riser + K * (2*q_drill + 2*q_riser)

    def far_arm(flow):
        friction, dynamic_bar = losses(flow, a_slot_mm2, d_slot_mm, L_far_mm)
        return inlet(flow) + friction + K*dynamic_bar

    pair_flow = flow_L_min / 4
    far_flow = (brentq(lambda q: far_arm(q) - inlet(pair_flow-q), 0, pair_flow)
                if pair_flow else 0.)
    common, q_common = losses(pair_flow, a_slot_mm2, d_slot_mm, L_common_mm)
    nozzle, q_B = losses(2*pair_flow, a_B_mm2, block["B_port_ID_mm"], L_B_mm)
    common_K_bar = K * (q_common + 2*max(q_common, q_B) + q_B)

    # Allocate ALL 0.17 L to the four final arms. Shortest chords and zero
    # upstream/seat loss favour the candidate. At least one arm has flow/area
    # no smaller than total flow divided by total area. Count one junction only.
    chord_m = 2*r_mm*sin(pi/16) / 1000
    all_arm_area_m2 = block["extra_oil_limit_L"] * 1e-3 / chord_m
    best_speed_m_s = flow_L_min / 60_000 / all_arm_area_m2
    limited_bar = K * rho_kg_m3 * best_speed_m_s**2 / 200_000
    # Four local nodes on the old branch intentionally credit the old tract
    # with a turn as well. DN125 uses the unchanged parametric pipe equivalent.
    old_bar = legacy_drill["darcy_dp_bar"] + 4*K*legacy_drill["q_bar"] + legacy_DN125_bar
    new_bar = far_arm(far_flow) + common + nozzle + common_K_bar
    return {
        "phase": phase, "Q_MA_L_min": flow_L_min, "old_bar": old_bar, "new_bar": new_bar,
        "increase_bar": new_bar - old_bar, "far_branch_L_min": far_flow,
        "near_branch_L_min": pair_flow - far_flow, "terminal_arm_L_min": pair_flow,
        "block_budget_one_junction_lower_bound_bar": limited_bar,
        "block_budget_lower_bound_increase_bar": limited_bar - old_bar,
        "loss_inlet_path_bar": far_arm(far_flow), "loss_final_ducts_bar": common + nozzle,
        "loss_final_junctions_bar": common_K_bar,
    }
