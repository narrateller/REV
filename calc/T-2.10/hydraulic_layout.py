"""Translate the released cap drillings and size the low-pressure vessel."""

import math


def area(d_mm):
    return math.pi * d_mm**2 / 4


def compliance(base, stack, channels):
    f = stack["fixed"]
    body = base["cylinders"]["main_body"]["values"]
    rear = base["frame"]["rear"]["values"]
    E = rear["elastic_modulus_MPa"]
    nu = rear["poisson_ratio"]
    force = channels["force_N"]
    pressure = channels["pressure_MPa"]
    K = channels["K_eff_Pa"]
    hydraulic_area = force/pressure
    outer, bore, length = body["barrel_dimensions_mm"]
    head_OD, head_t, PCD = body["head_OD_depth_PCD_mm"]

    # Two sections in series between wet face and rear plate. For the
    # bushing section use the smaller pressure-tube OD as a stiffness bound.
    barrel_mm = force*length/(E*(area(outer)-area(bore)))
    gland_mm = force*(f["main_gland_X_mm"][1]-f["main_gland_X_mm"][0])/(
        E*(area(outer)-area(f["nose_guide_ID_mm"])))

    # Clamp at the bolt circle, uniform equivalent traction over that circle.
    # Mean plate opening: integral of w(r)=w0(1-r²/a²)² over effective oil
    # radius. Mindlin shear correction for a thick plate, k=5/6.
    a = PCD/2
    b = math.sqrt(hydraulic_area/math.pi)
    q = force/(math.pi*a**2)
    D = E*head_t**3/(12*(1-nu**2))
    G = E/(2*(1+nu))
    head_bending_mm = q*a**4/(64*D)*(1-(b/a)**2+(b/a)**4/3)
    head_shear_mm = q*(a*a-b*b/2)/(4*(5/6)*G*head_t)
    bolts = body["rapid_and_cover_screen"]["pressure_cover_bolts"]
    bolt_d, pitch = bolts["thread_mm"]
    stress_area = area(bolt_d-.9382*pitch)
    effective_length = head_t + bolt_d
    bolt_mm = bolts["phi_inherited"]*force*effective_length/(bolts["number"]*E*stress_area)
    parts = {**channels["incremental_deflections_mm"],
             "pressure_barrel":barrel_mm, "gland_section":gland_mm,
             "bottom_bending":head_bending_mm, "bottom_shear":head_shear_mm, "bottom_bolts":bolt_mm}
    conversion_L_per_mm = K/(pressure*1e6)*hydraulic_area/1e6
    return {
        "force_N":force, "proof_pressure_MPa":pressure, "E_MPa":E, "poisson_ratio":nu,
        "components_mm":parts, "components_L":{k:v*conversion_L_per_mm for k,v in parts.items()},
        "V_comp_L":math.fsum(parts.values())*conversion_L_per_mm,
        "barrel_and_gland_X_mm":[f["main_bore_X_mm"][0], f["main_gland_X_mm"][1]],
        "bolt_stress_area_mm2":stress_area, "bolt_effective_length_mm":effective_length,
        "bolt_load_share":bolts["phi_inherited"], "bottom_clamp_radius_mm":a,
        "bottom_effective_loaded_radius_mm":b,
        "sources":["calc/T-1.9e/volume/channels.json#incremental_deflections_mm",
                   "calc/T-1.9e/a2-0_base.yaml#cylinders.main_body.values",
                   "calc/T-1.9e/plate/rapid_strength.json#pressure_cover_bolts",
                   "docs/KD_requirements.md#16", "https://doi.org/10.1115/1.4010217"],
        "assumption":"Назначено T-2.10 — линейный осевой расчёт, плита защемлена по PCD, "
                     "однородное эквивалентное давление; средний прогиб по площади масла, "
                     "краевые эффекты сверлений и действительная контактная жёсткость открыты по КД.",
    }


def make_hydraulics(base, params, stack, channels, origin):
    xr, yc, zc = origin
    wet_x = xr+stack["fixed"]["main_bore_X_mm"][0]
    cap_x = xr+stack["fixed"]["main_bottom_cover_X_mm"][0]
    valve = base["valves"]["parts"]["prefill"]["values"]
    cycle = params["cycle_model"]
    vessel_base = cycle["tank"]
    volume_source = "calc/T-1.9e/volume/channels.json"
    cap_dead_base_L = cycle["oil"]["cap_dead_L"]
    comp = compliance(base, stack, channels)
    cap_design_L = channels["fixed_dead_L"] + channels["V_out_L"] + comp["V_comp_L"]
    sweep_L = channels["force_N"]/channels["pressure_MPa"]*params["main_cylinder"]["stroke_mm"]/1e6
    differential_L = area(params["main_cylinder"]["rod_mm"])*params["main_cylinder"]["stroke_mm"]/1e6
    oil_L = 1.5*(sweep_L+cap_design_L)+differential_L
    gas_L = vessel_base["gross_L"]-vessel_base["oil_L"]
    gross_L = oil_L+gas_L
    # Regulated gas side, pressure inclusive of positive tolerance.
    pressure_bar = .5
    abs_no_boost = valve["cap_intake_without_pressurised_vessel_abs_bar"]
    minimum_control_bar = pressure_bar-vessel_base["band_bar"]
    x_header = wet_x+channels["channels"][-1]["A_mm"][0]
    bell_base_z = zc+channels["channels"][-1]["A_mm"][2]
    bell_top_z = zc+channels["channels"][-1]["B_mm"][2]+62
    vessel_x, vessel_OD, vessel_z, wall, cap_wall = 12, 400, 1135, 4, 12
    vessel_ID = vessel_OD-2*wall
    inside_length = gross_L*1e6/area(vessel_ID)
    vessel = {
        "working_sweep_L":sweep_L, "hydraulic_cap_dead_design_L":cap_design_L,
        "rod_differential_L":differential_L, "fill_factor":1.5, "gas_reserve_L":gas_L,
        "oil_L":oil_L, "gross_L":gross_L,
        "base_oil_L":vessel_base["oil_L"], "base_gross_L":vessel_base["gross_L"],
        "limit_gauge_bar":pressure_bar, "control_min_gauge_bar":minimum_control_bar,
        "suction_at_limit_abs_bar":abs_no_boost+pressure_bar,
        "suction_at_control_min_abs_bar":abs_no_boost+minimum_control_bar,
        "suction_min_abs_bar":vessel_base["minimum_abs_bar"],
        "envelope":dict(x_mm=vessel_x, y_mm=yc, z_mm=vessel_z, OD_mm=vessel_OD, ID_mm=vessel_ID,
                        outer_length_mm=inside_length+2*cap_wall, inner_length_mm=inside_length,
                        wall_mm=wall, end_wall_mm=cap_wall),
        "sources":["calc/T-1.9e/comparison.py#prefill", "calc/T-1.9e/a2-0_base.yaml#valves.parts.prefill",
                   "calc/T-1.9e/params/params.a2-0_base.yaml#cycle_model.tank", "docs/KD_requirements.md#13"],
        "assumption":"Назначено T-2.10 — сохранить 20 л газового резерва, принять регулируемый подпор "
                     "0,45…0,50 бар с ограничением по верхней границе. Огибающая и стенки предварительные. "
                     "В расчёте всаса сохранены потери и минимальный столб исходной проверки.",
    }
    routes = []
    machining = []
    for i, row in enumerate(channels["channels"]):
        name = row["element"]
        a, b = ([wet_x+pt[0], yc+pt[1], zc+pt[2]] for pt in (row["A_mm"], row["B_mm"]))
        bore = row["diameter_mm"]
        routes.append(dict(element=name, points_mm=[a,b], ID_mm=bore, counts_in_V_out=True,
                           source=f"{volume_source}#channels[{i}]"))
        # Intersected cutters are shared by cap and valves. The take-off plane
        # at cap_x leaves the downstream core at the same physical interface.
        parts = {"PF_B":("cover","pf"), "MA":("cover","ma"), "MD_A":("cover","md"),
                 "P0":("ma",), "HP":("ma",), "MH":("ma",)}[name]
        axis = next(i for i in range(3) if a[i]!=b[i])
        start, end = sorted((a,b), key=lambda pt:pt[axis])
        for part in parts:
            machining.append(dict(part=part, points_mm=[start,end], ID_mm=bore,
                                  length_mm=end[axis]-start[axis], axis="XYZ"[axis]))
    d1 = next(row for row in cycle["decompression"]["path"] if row["name"]=="D1")
    diffuser = next(row for row in cycle["decompression"]["path"] if row["name"]=="diffuser")
    pf_pipe = cycle["valves"]["fill_pipe"]
    route_defs = [
        ("P_supply",[[175,995,430],[175,810,430],[40,810,430],[40,yc+54,430],
                     [wet_x-155,yc+54,430]],50,
         "cycle_model.valves; design/hydraulics/T-2.9g_circuit.yaml#elements.MHOLD"),
        ("PF_A",[[x_header,yc,vessel_z-vessel_OD/2],[x_header,yc,bell_top_z]],pf_pipe["cap_ID_mm"],
         "cycle_model.valves.fill_pipe.cap_ID_mm"),
        ("D1",[[cap_x,yc-54,zc-215],[cap_x-d1["length_m"]*1000,yc-54,zc-215]],d1["ID_mm"],
         "cycle_model.decompression.path.D1"),
        ("BD_open",[[cap_x-d1["length_m"]*1000,yc-54,zc-215],[cap_x-20,yc-54,355]],None,
         "cycle_model.decompression.discharge"),
        ("DFBD",[[cap_x-20,yc-54,285],[cap_x-20,yc-54,285-diffuser["length_m"]*1000]],diffuser["ID_mm"],
         "cycle_model.decompression.path.diffuser"),
        ("MB",[[xr-300,yc+150,zc+120],[xr-300,840,zc+120],[xr-330,930,zc+120]],pf_pipe["annulus_ID_mm"],
         "cycle_model.valves.fill_pipe.annulus_ID_mm"),
    ]
    for name, points, ID, key in route_defs:
        routes.append(dict(element=name,points_mm=points,ID_mm=ID,counts_in_V_out=False,
                           source=f"calc/T-1.9e/params/params.a2-0_base.yaml#{key}",
                           assumption="Назначено T-2.10 — трасса между монтажными плоскостями, вне V_out."))
    next(line for line in routes if line["element"]=="P_supply")["assumption"] += (
        " Подвод от выхода насоса до местного блока. Расчётная граница запертого объёма "
        "по channels.json, изоляцию насоса седлом MHOLD проверить при деталировке.")
    return dict(routes=routes,machining=machining,bell_base_Z_mm=bell_base_z,bell_top_Z_mm=bell_top_z,
                header_X_mm=x_header, prefill_block_envelope_mm=channels["prefill_block_envelope_mm"],
                compliance=comp, vessel=vessel, base_cap_dead_L=cap_dead_base_L,
                cylinder_dead_L=channels["fixed_dead_L"], volume_reference=volume_source,
                washer_orifice_mm=next(row["d_mm"] for row in cycle["decompression"]["path"] if row["name"]=="OR8"))
