"""Build the T-2.9g circuit, interlocks and station from their T-2.9c baselines."""
from copy import deepcopy

import yaml

from round2_cycle import ROOT, read_yaml

DESIGN = ROOT / "design/hydraulics"
CIRCUIT = DESIGN / "T-2.9g_circuit.yaml"
INTERLOCKS = DESIGN / "T-2.9g_interlocks.yaml"
STATION = DESIGN / "station.t29g.yaml"
RELEASE = "ENGINEERING_RELEASE_T29G"
UNLOAD_ROUTE = ["CYM.A", "BD.I", ["MD", "OR8", "DFBD"]]
GRAVITY_ROUTE = ["BD.D", "T0.GD", ["GDBD"]]
PILOT_SECTIONS = {"PX": "XV", "PXA": "XVA"}


def save_yaml(path, document):
    path.write_text(yaml.safe_dump(document, allow_unicode=True, sort_keys=False),
                    encoding="utf-8", newline="\n")


def project_element(kind, label, size, bore_mm, Q_L_min, design_bar, ports, paths=()):
    return dict(section="main", type=kind, label=label, manufacturer="Проект REV", series="по ТЗ",
                size=size, DN_mm=bore_mm, Q_L_min=Q_L_min, p_design_bar=design_bar,
                p_rated_bar=design_bar, source="project", ports=ports,
                states={"through": list(paths)} if paths else {},
                **({"default_state": "through"} if paths else {}))


def build_circuit(sources, placement):
    circuit = read_yaml(sources["references"]["circuit"])
    g, a = sources["geometry"], sources["assumptions"]
    e, lines = circuit["elements"], circuit["lines"]
    discharge_L_min = a["design_inflow_L_min"]
    z = placement["assumed_floor_datum"]
    circuit.update(status=RELEASE, task="T-2.9g", revision="T-2.9g", baseline=sources["references"]["circuit"])
    circuit["requirements"] = {"T-2.3": dict(
        mounting_confirmed=False, minimum_BD_bottom_above_T0_max_mm=300.,
        minimum_gravity_pitch_pct=3., design_gravity_pitch_pct=100*g["drain_pitch"],
        gravity_inlet_zone="дегазация T0", gravity_inlet_below_min_T0_level=True,
        minimum_diffuser_submergence_mm=g["diffuser_min_head_mm"],
        maximum_diffuser_length_m=.3, maximum_gravity_sloping_length_m=g["drain_sloping_length_m"],
        gravity_tail_air_break="Уравнять с атмосферой над максимальным уровнем T0, исключить подпор свободного выхода.",
        diffuser_face_support="Опора со стороны MA, свободный пролёт ≤40 мм. Проверить отверстие, швы и крепление при импульсе.",
        gravity_mass_reserve="Проверить фактическую длину, стенку, опоры и объём заправки по бюджету станции.",
        pending_interfaces=placement["missing_mounting_data"], assumed_floor_datum=z)}
    circuit["pilot_control"] = dict(independent_unloaders=True, sections=PILOT_SECTIONS,
                                    charge_priority=["PX+PXA", "PXA", "PX"],
                                    manufacturer_confirmation="Parker, переключение секций под нагрузкой до подтверждения")
    circuit["functions"]["hold_decompression"].extend(["DFBD", "BD", "GDBD", "BDBR", "LSBD", "LSBC"])
    cover_interface = circuit["design_limits"]["ma_rear_cover_interface"]
    cover_interface["block_connections"]["D1_return"] = "MD → D1 → OR8 → DFBD → БД"
    cover_interface["flows_by_phase"]["unload"].update(flow_L_min=discharge_L_min, path="CYM.A → MA → MD → D1 → OR8 → DFBD → БД")
    e["MD"].update(Q_L_min=discharge_L_min, opening_front_ms=a["MD_open_ms"], command_ramp_ms=0)
    e["OR8"].update(size="Ø9,50 +0,02/−0 мм", DN_mm=a["OR8_min_mm"], Q_L_min=discharge_L_min,
                    diameter_max_mm=a["OR8_max_mm"], Cd=.62,
                    note="Сразу за MD в существующем блоке. Проверить объём и перемычки T-2.3.")
    e["OR8"]["ports"]["T"] = "DLP"
    e["DFBD"] = project_element("pipe", "Диффузор БД", "ID200 × 50 мм", g["diffuser_ID_mm"],
                                 discharge_L_min, 4.65, {"A": "DLP", "B": "BDI"}, ("A>B",))
    e["DFBD"].update(length_m=g["diffuser_length_m"], wall_mm=g["diffuser_wall_mm"],
                     supported_face_max_span_mm=g["diffuser_plate_max_clear_span_mm"], material="Сталь E235",
                     note="Погружённый выпуск в удерживающий карман с отбойником. Подтвердить местные напряжения, швы и опоры.")
    e["BD"] = project_element("reservoir", "Открытый бак декомпрессии", "260 × 240 × 160 мм",
                               g["drain_ID_mm"], discharge_L_min, .04, {"I": "BDI", "D": "BDG", "V": "BDA"})
    e["BD"]["port_design_bar"] = {"I": .04}
    e["BD"].update(open_to_atmosphere=True, mounting_confirmed=False, wall_mm=g["vessel_wall_mm"],
                   inner_XYZ_mm=g["vessel_inner_XYZ_mm"], floor_slope=g["floor_slope"],
                   cup_inside_diameter_mm=g["cup_inside_diameter_mm"],
                   cup_bottom_above_floor_mm=g["cup_bottom_above_floor_mm"],
                   cup_retained_depth_mm=g["cup_retained_depth_mm"],
                   diffuser_min_head_mm=g["diffuser_min_head_mm"], cup_exit_K_max=g["cup_exit_K_max"],
                   bottom_z_mm=z["BD_bottom_z_mm"],
                   T0_max_z_mm=z["T0_max_z_mm"],
                   note="Отбойник 120 × 120 мм. Карман заправить и подтвердить погружение диффузора перед пуском.")
    # The reservoir is a hydraulic break. Its inlet has no graph edge to the outlet.
    e["GDBD"] = project_element("pipe", "Самотёк в зону дегазации T0", "54 × 1 мм E235",
                                 g["drain_ID_mm"], 0, .03, {"A": "BDG", "B": "TBD", "V": "GDV"}, ("A>B",))
    e["GDBD"].update(pitch_pct=100*g["drain_pitch"], OD_mm=g["drain_OD_mm"],
                     ID_mm=g["drain_ID_mm"], sloping_length_m=g["drain_sloping_length_m"],
                     source_status=g["drain_supply_status"],
                     tail_length_m=z["drain_vented_tail_m"], inlet_zone="дегазация T0",
                     below_min_level=True, vented_tail=True,
                     note="Свободный перелив с наклонного дна через кромку 240 мм, вентилируемая приёмная часть и частично заполненная труба. Нисходящий конец погружён.")
    e["BDBR"] = project_element("filter", "Сапун БД с фильтром", "подбор фильтра",
                                  20, discharge_L_min, a["breather_max_gauge_bar"],
                                  {"P": "BDA", "A": "ATM"}, ("P>A", "A>P"))
    e["BDBR"].update(source_status="до подтверждения", min_air_L_min=discharge_L_min,
                     max_loss_bar=a["breather_max_gauge_bar"],
                     note="Пропускная способность для воздуха в обе стороны, включая допуск загрязнения.")
    for tag, rail, sensor, label in (
        ("LSBD", "BDG", "bd_drain_clear", "Остаток масла вне кармана БД"),
        ("LSBC", "BDI", "bd_cup_primed", "Минимальный уровень в кармане БД"),
    ):
        e[tag] = project_element("position_sensor", label, "выбор датчика", 1, 0, 4.65, {"A": rail})
        e[tag].update(sensor=sensor, source_status="до подтверждения")
    e["LSBD"]["maximum_residual_L"] = a["low_level_threshold_cm3"] / 1000
    e["LSBC"]["minimum_submergence_mm"] = g["diffuser_min_head_mm"]
    e["T0"]["ports"]["GD"] = "TBD"
    e["TF"]["size"] = "83,26 л / 58,26 л"
    e["RV0"]["note"] = "Выделенный возврат TRF DN50. Подтвердить пиковое давление порта T и влияние подпора на уставку RV0."
    for tag in PILOT_SECTIONS.values():
        e[tag]["note"] = "НО. Независимая разгрузка своей секции. Переключение Parker под нагрузкой до подтверждения."
    lines["D1"].update(length_m=g["D1_length_m"], equivalent_wall_mm=g["D1_equivalent_wall_mm"],
                       Q_L_min=discharge_L_min, construction="Жёсткий стальной канал в блоке MD, непосредственно до OR8. Эквивалент EN 10305-4 по давлению и усталости.")
    lines["TRF"].update(DN_mm=50, Q_L_min=a["peak_RV0_L_min"], ID_mm=g["trf_ID_mm"],
                        OD_mm=g["trf_OD_mm"], length_m=g["trf_length_m"], service="RV0 only")
    for key, kind, bore, q, bar in (
        ("DLP", "tank", g["diffuser_ID_mm"], discharge_L_min, 4.65),
        ("BDI", "tank", g["diffuser_ID_mm"], discharge_L_min, 4.65),
        ("BDG", "tank", g["drain_ID_mm"], 0, .03),
        ("TBD", "tank", g["drain_ID_mm"], 0, .03),
        ("BDA", "gas", 20, discharge_L_min, a["breather_max_gauge_bar"]),
        ("ATM", "gas", 20, discharge_L_min, a["breather_max_gauge_bar"]),
        ("GDV", "gas", 20, 0, .02),
    ):
        lines[key] = dict(kind=kind, DN_mm=bore, Q_L_min=q, p_design_bar=bar)
    return circuit


def build_interlocks(sources):
    logic = read_yaml(sources["references"]["interlocks"])
    logic.update(status=RELEASE, baseline=sources["references"]["interlocks"],
                 reference="calc/T-2.9g/params/params.t29g_cover.yaml")
    logic["phases"]["unload"]["routes"][0] = deepcopy(UNLOAD_ROUTE)
    logic["phases"]["unload"].setdefault("forbidden_routes", []).append(["CYM.A", "T0.E"])
    logic["operating_branches"]["bd_gravity"] = dict(conditions=[], commands={}, routes=[GRAVITY_ROUTE])
    logic["operating_branches"]["rv0_relief"] = dict(conditions=[], commands={"RV0": "relief"},
                                                     routes=[["RV0.P", "T0.E", ["RV0"]]])
    for phase in ("regen", "press"):
        logic["phases"][phase].setdefault("entry_conditions", []).extend(["bd_drain_clear", "bd_cup_primed"])
    logic["BD_monitoring"] = dict(
        check_clear_at_end_of_cycle=True, maximum_residual_L=.10, inhibit_new_press_on_invalid_or_high=True,
        stop_after_in_progress_cycle=True, do_not_close_MD_due_to_BD_level=True,
        acknowledge_only_after_drain_recovery_and_valid_level=True,
        require_primed_cup_for_new_press=True, design_blocked_cycles=2)
    logic["pilot_reservation"] = dict(independent_unloaders=True, sections=PILOT_SECTIONS,
                                     response_s=.05, reservation_window_s=.10,
                                     charge_priority=["PX+PXA", "PXA", "PX", "none"],
                                     retained_section_stays_loaded=True,
                                     release_both_if_common_enable_lost=True)
    logic["transitions"]["hold_to_unload"] = (
        "По выдержке 0,30 с открыть MD через OR8 и DFBD в БД, подтвердить A ГЦ по обоим датчикам. "
        "Аварийные сливы MA/MB независимы от БД.")
    logic["commissioning_conditions"]["BD"] = (
        "Проверить прайминг кармана, динамику уровней, свободный самотёк, исключение перелива, сигнал LSBD и запрет нового прессования.")
    return logic


def build_station(sources, ledger, storage, gates, pilot):
    station = read_yaml(sources["references"]["station"])
    station.update(ledger, schema_version=1,
                   mass_acceptance="PASS_D_OP_31" if ledger["added_mass_kg"] <= 15 else "FAIL_D_OP_31")
    tf = station["reservoirs"]["TF"]
    tf.update(gross_L=83.26, initial_oil_L=58.26)
    tf["min_initial_oil_L"] = max(row["TF_min_oil_L"] for row in gates.values())
    tf["initial_margin_L"] = tf["initial_oil_L"] - tf["min_initial_oil_L"]
    tf["source"] = "calc/T-2.6/run.py + calc/T-2.9g/results.json"
    station["reservoirs"]["BD"] = storage
    station["hydraulics"].update(circuit_source="design/hydraulics/T-2.9g_circuit.yaml",
                                 interlocks_source="design/hydraulics/T-2.9g_interlocks.yaml",
                                 reference_cycle_source="gates.t29g_cover.json")
    station["hydraulics"]["T29G"] = dict(
        decompression="MD NG32 → D1 → OR8 → DFBD → BD", gravity="BD → GDBD → T0.GD",
        relief="RV0 → TRF DN50 → T0.E", circuit="design/hydraulics/T-2.9g_circuit.yaml")
    cover = gates["cover"]
    station["cycle"].update(cycle_s=cover["cycle_s"], rms_kW=cover["rms_kW"], gate_status=cover["gate_status"],
                            card_pass=all(row["status"] == "PASS" and row["cycle_s"] <= 5.98 for row in gates.values())
                            and all(row["status"] == "PASS" for row in pilot.values()),
                            gate_input="calc/T-2.9g/params/params.t29g_cover.yaml", cover=cover, budget=gates["budget"],
                            RMS_with_pilot_kW={name: row["RMS_with_pilot_kW"] for name, row in pilot.items()})
    station["open_items"] = [item.replace("TF 80 л", "TF 83,26 л") for item in station["open_items"]]
    station["open_items"].append("T-2.3: подтвердить монтажные требования БД, массу облегчённой линии и ввод в зону дегазации T0.")
    return station


def model_inputs(circuit, sources):
    """Use the released dimensions, levels and connections as model inputs."""
    candidate = deepcopy(sources)
    g, a = candidate["geometry"], candidate["assumptions"]
    e, lines = circuit["elements"], circuit["lines"]
    gravity, bd = e["GDBD"], e.get("BD", {})
    diffuser = e.get("DFBD")
    g.update(D1_length_m=lines["D1"]["length_m"], D1_ID_mm=lines["D1"]["DN_mm"],
             D1_equivalent_wall_mm=lines["D1"]["equivalent_wall_mm"],
             drain_ID_mm=gravity["ID_mm"], drain_OD_mm=gravity["OD_mm"],
             drain_pitch=gravity["pitch_pct"]/100, drain_sloping_length_m=gravity["sloping_length_m"])
    if diffuser:
        g.update(diffuser_length_m=diffuser["length_m"], diffuser_ID_mm=diffuser["DN_mm"],
                 diffuser_wall_mm=diffuser["wall_mm"],
                 diffuser_plate_max_clear_span_mm=diffuser["supported_face_max_span_mm"])
    if bd:
        g.update(BD_assumed_bottom_z_mm=bd["bottom_z_mm"], vessel_inner_XYZ_mm=bd["inner_XYZ_mm"])
        for key in ("cup_inside_diameter_mm", "cup_bottom_above_floor_mm", "cup_retained_depth_mm",
                    "diffuser_min_head_mm", "cup_exit_K_max", "floor_slope"):
            g[key] = bd[key]
    a.update(MD_open_ms=e["MD"]["opening_front_ms"], OR8_min_mm=e["OR8"]["DN_mm"],
             OR8_max_mm=e["OR8"]["diameter_max_mm"], breather_max_gauge_bar=e["BDBR"]["max_loss_bar"],
             design_inflow_L_min=e["DFBD"]["Q_L_min"] if diffuser else a["design_inflow_L_min"])
    endpoints = {(name, port) for name, element in e.items()
                 for port, line in element["ports"].items() if line == "TRF"}
    candidate.update(BD=dict(bd, present=bool(bd and bd["open_to_atmosphere"]),
                             bottom_z_mm=bd.get("bottom_z_mm", g["BD_assumed_bottom_z_mm"]),
                             T0_max_z_mm=bd.get("T0_max_z_mm", g["T0_assumed_bottom_z_mm"]+400)),
                     separate_RV0=endpoints == {("RV0", "T"), ("T0", "E")},
                     gravity_outlet=(gravity["below_min_level"] and gravity["vented_tail"]
                                     and gravity["inlet_zone"] == "дегазация T0"),
                     LP_path=(bool(diffuser and bd) and e["OR8"]["ports"]["T"] == diffuser["ports"]["A"]
                              and diffuser["ports"]["B"] == bd["ports"]["I"]
                              and bd["ports"]["D"] == gravity["ports"]["A"]
                              and gravity["ports"]["B"] == e["T0"]["ports"]["GD"]),
                     vent_air_L_min=e["BDBR"]["min_air_L_min"],
                     no_BD_line=dict(length_m=lines[e["OR8"]["ports"]["T"]].get("length_m", 2.),
                                     ID_mm=lines[e["OR8"]["ports"]["T"]].get("ID_mm", 100.), wall_mm=4.),
                     LP_design_bar=diffuser["p_design_bar"] if diffuser else 5.)
    return candidate
