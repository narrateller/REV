"""Build the T-2.9c circuit and interlocks from the released T-2.9b YAML."""

from copy import deepcopy
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]
DESIGN = ROOT / "design/hydraulics"
CAP_SAFE = ["cap1_bar <= 3", "cap2_bar <= 3"]
PRESS = ["nose1_seated", "nose2_seated", "gate_closed", "zsf_closed",
         "mbt_locked", "dumps_ready", "zsf_position_valid"]
NOSE = PRESS[:2]
CLEAR = ["nose1_clear", "nose2_clear"]
RAPID = ["rg_open_proven", "rt_closed_proven"]
PILOT_PHASES = ("gate_open", "eject", "return")
RETURN_GUARDS = ["zsf_open", "zsf_position_valid", "not zsf_closed", "zsf_x_bar >= 30"]
PILOT_OPEN_GUARDS = [*CAP_SAFE, "unload_complete", "ram_stopped", "zsf_closed",
                     "zsf_position_valid", "zsf_feed_bar >= 120"]
PILOT_ON = {"XZV": "supply", "ZSF": "piloted"}
PILOT_OFF = {"XZV": "vent", "ZSF": "fill"}
PILOT_IN = ["XZR.P", "ZSF.X", ["XZR", "OXO", "XZV", "CZX"]]
PILOT_OUT = ["ZSF.X", "T0.DZX", ["OXC", "XZV"]]
REMOVED_ELEMENTS = {"MF", "ZMF", "XGFR"}
REMOVED_LINES = {"XFR"}


def read(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def write(path, data):
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=108),
                    encoding="utf-8", newline="\n")


def component(kind, label, series, size, dn, flow, design, rating, source="project",
              ports=None, states=None, default=None, **metadata):
    return {
        "section": "zsf_pilot", "type": kind, "label": label,
        "manufacturer": "Проект REV" if source == "project" else "Bosch Rexroth",
        "series": series, "size": size, "DN_mm": dn, "Q_L_min": flow,
        "p_design_bar": design, "p_rated_bar": rating, "source": source,
        "ports": ports or {}, "states": states or {},
        **({"default_state": default} if default else {}), **metadata,
    }


def circuit_model(ma):
    model = read(DESIGN / "T-2.9b_circuit.yaml")
    model["task"] = "T-2.9c"
    model["status"] = "ENGINEERING_RELEASE_T29C"
    model["sections"]["zsf_pilot"] = "ZSF · пилот внешнего открытия и управляемый сброс X"
    elems = model["elements"]
    for name in REMOVED_ELEMENTS:
        elems.pop(name)
    for item in elems.values():
        if item.get("source") == "PN2020" and item["size"] == "0?400 bar":
            item["size"] = "0–400 bar"
    for name, members in model["functions"].items():
        model["functions"][name] = [tag for tag in members if tag not in REMOVED_ELEMENTS]
    model["functions"]["rapid_drive"].append("ZSF")
    model["functions"]["piloted_prefill_return"] = ["ZSF", "XZR", "OXO", "XZV", "CZX", "OXC",
                                                   "ZSC", "ZSO", "PTZX", "PTZF"]
    model["design_limits"]["main_compressible_tract"]["pockets"].remove("MF")
    model["design_limits"]["ma_rear_cover_interface"] = ma
    zsf = elems["ZSF"]
    zsf.update(type="pilot_operated_check", label="Наполнение A→B, пилотный слив B→A",
               series="ZSF 100 F 0 1-1X/M/01 D00", Q_L_min=1589, plugged_ports=["P"],
               states={"fill": ["A>B"], "piloted": ["A>B", "B>A"]},
               opening_damper="OXO", closing_damper="OXC", pilot_directional_valve="XZV",
               monitoring_closed="ZSC", monitoring_open="ZSO",
               note="RE 20478, случай 2. Слив B→A по D-OP-27. X G 3/8, дроссель OXC в блоке на порте.")
    zsf["ports"]["X"] = "XZC"
    zsf["ports"]["B"] = "AH"
    zsf["port_design_bar"]["X"] = 150
    zsf["port_rated_bar"]["X"] = 150
    elems["ZSC"].update(monitors="ZSF")
    elems["CYM"]["ports"]["A"] = "AH"
    elems["MAI"] = component(
        "pipe", "Рабочие каналы MA крышки", "Каналы внутри PCD", "Торцевой интерфейс",
        round(ma["design_equivalent_ID_mm"], 1), ma["design_flow_L_min"], 315, 315,
        ports={"A": "MA", "B": "AH"}, states={"through": ["A>B", "B>A"]}, default="through",
        note="Задание на каналы и торцевой блок. Прямые потоки ZSF в полость AH проходят отдельно.",
    )
    elems["MAI"]["section"] = "main"
    elems.update(
        XZR=component("pressure_reducing", "Ограничение давления питания X",
                      "3-ходовой редукционный клапан", "ISO 4401-03 или картридж", 6, 9, 160, 315,
                      ports={"P": "X150", "A": "XZS", "T": "DR"},
                      states={"regulate": ["P>A"], "relief": ["A>T"]}, default="regulate",
                      setpoint={"nominal_bar": 145, "max_outlet_bar": 150},
                      note="Проектный подбор по P–Q при 30–55 °C. Весь тракт кроме OXO имеет бюджет потерь 5 бар."),
        OXO=component("orifice", "Паспортный демпфер открытия D00", "RE 20478, с. 3–4",
                      "Шайба Ø1,0 в P XZV", 1., 9, 150, 150, source="ZSF",
                      ports={"A": "XZS", "B": "XZP"}, states={"through": ["A>B", "B>A"]},
                      default="through", diameter_mm=1.,
                      note="Установить непосредственно в P XZV. Ветвь сброса A→T распределителя обходит OXO."),
        XZV=component("spool_4_2", "Пилот ZSF, без тока X на слив",
                      "4WE 6 D6X/EG24K4, пружинный возврат", "NG6 / ISO 4401-03", 6, 19, 150, 350,
                      source="we6", ports={"P": "XZP", "A": "XZW", "T": "DZX"},
                      states={"supply": ["P>A"], "vent": ["A>T"]}, default="vent",
                      catalog_max_L_min=80, port_rated_bar={"T": 210}, plugged_ports=["B"],
                      coil_V_DC=24, coil_W=30,
                      note="Подтвердить работу с заглушенным B при P=0 и допустимый расход в одностороннем режиме."),
        CZX=component("check_valve", "Свободная подача в X мимо OXC", "M-SR 8 KE05-1X/",
                      "NG8, 0,5 бар", 8, 9, 150, 420, source="msr8",
                      ports={"A": "XZW", "B": "XZC"}, states={"check": ["A>B"]}, default="check",
                      note="Запирает X→XZV. Установить с OXC в одном жёстком блоке у ZSF.X."),
        OXC=component("orifice", "Калиброванный сброс камеры X", "Фиксированный проход в блоке",
                      "Ø1,35 ± 0,02 мм", 1.35, 19, 150, 315, ports={"A": "XZC", "B": "XZW"},
                      states={"through": ["A>B", "B>A"]}, default="through",
                      diameter_mm=1.35, diameter_tolerance_mm=0.02, note="От X до блока одна жёсткая посадка, без банджо, рукава и шунтов."),
        ZSO=component("position_sensor", "Полное открытие тарелки", "Диагностируемый датчик хода",
                      "1 дискрет", None, 0, None, None, sensor="zsf_open", monitors="ZSF"),
        ZSV=component("diagnostic", "Достоверность положения ZSF", "Контроль хода ZSO/ZSC",
                      "2 входа", None, 0, None, None, sensor="zsf_position_valid"),
        ZST=component("diagnostic", "Завершение unload", "Контроль последовательности",
                      "1 бит", None, 0, None, None, sensor="unload_complete"),
        ZR0=component("diagnostic", "Нулевая скорость пуансона", "Отсчёты датчика ram_mm",
                      "1 бит", None, 0, None, None, sensor="ram_stopped"),
        ZDT=component("diagnostic", "Давление A ГЦ перед выталкиванием",
                      "Верхняя оценка A ГЦ ≤ нижней оценки ZSF.A", "2 канала A ГЦ и PTF", None, 0,
                      None, None, sensor="cap_at_or_below_tf",
                      note="Обязательное разрешение пуска eject. Проверить разрешение и погрешности вблизи 0,5 бар."),
        PTZX=component("pressure_sensor", "Давление в камере X после OXC", "Датчик 0–250 бар",
                       "1 аналоговый канал", None, 0, 150, 250, ports={"M": "XZC"}, sensor="zsf_x_bar"),
        PTZF=component("pressure_sensor", "Давление на входе редуктора", "Датчик участка питания",
                       "1 аналоговый канал", None, 0, 160, 250, ports={"M": "X150"}, sensor="zsf_feed_bar"),
    )
    elems["T0"]["ports"]["DZX"] = "DZX"
    lines = model["lines"]
    lines.pop("XFR")
    lines["AH"] = {"kind": "work", "DN_mm": 96, "Q_L_min": 1589, "p_design_bar": 315,
                   "construction": "Стальной проход ZSF.B → полость A ГЦ в задней крышке. "
                                   "Расчётный проход по ØD7 max RE 20478, с. 9."}
    for name in ("XZS", "XZP", "XZW", "XZC"):
        lines[name] = {"kind": "pilot", "DN_mm": 6, "Q_L_min": 19, "p_design_bar": 150}
    lines["XZC"]["construction"] = "Блок OXC/CZX посажен непосредственно на X, датчик в теле блока"
    lines["DZX"] = {"kind": "drain", "DN_mm": 12, "Q_L_min": 19, "p_design_bar": 0.2,
                    "construction": "Индивидуальный свободный слив T0, подтвердить 0,20 бар при 19 л/мин"}
    lines["MA"].update(DN_mm=round(ma["design_equivalent_ID_mm"], 1),
                       Q_L_min=ma["design_flow_L_min"],
                       note="Каналы к торцевому блоку. Порт B ZSF выходит непосредственно в полость A ГЦ.")
    return model


def interlock_model(open_timeout_s):
    logic = read(DESIGN / "T-2.9b_interlocks.yaml")
    logic["reference"] = "calc/T-2.9c/params/params.t29c.yaml"
    logic["fill_isolation"] = ("При силовых фазах MBT заперт WK с пилотом, ZSF.X сброшен "
                                "и ZSC подтверждает посадку. При stop открыть независимые сливы MA/MB.")
    logic["low_pressure_opening"] = ("MBT открывать при останове по прежним двухканальным условиям. "
                                      "XZV разрешается на фронте unload_complete, при обеих оценках A ГЦ ≤3 бар.")
    for conditions in (logic["guard_library"]["press_chain"],
                       logic["mechanical_permissions"]["press"]["conditions"],
                       logic["safety_outputs"]["start_proof"]["conditions"]):
        if "mf_locked" in conditions:
            conditions.remove("mf_locked")
        if "zsf_position_valid" not in conditions:
            conditions.append("zsf_position_valid")
    phases = logic["phases"]
    logic["safety_outputs"]["start_proof"]["conditions"].append("zsf_closed")
    closed_ports = phases["closed_ports"]["conditions"]
    closed_ports.remove("mf_locked")
    closed_ports.append("zsf_position_valid")
    logic["transitions"].update(
        prefill_to_closed_ports="После остановки пары и подпитки подтвердить ZSF/MBT и плавание RA/RB до MP.",
        unload_to_gate_open="Закрыть MD и сразу подать XZV по двухканальной проверке A ГЦ ≤3 бар.",
        eject_to_return="Остановить пару, закрыть MBT, подтвердить WK, безопасное давление и полное открытие ZSF.",
        return_to_tail="По окончании возврата и нулевой скорости снять XZV. До силового шага подтвердить ZSC.",
    )
    logic["commissioning_conditions"]["cap_pressure"] = ("Проверить оба независимых канала ≤3 бар после unload. "
                                               "Перед eject подтвердить A ГЦ ≤ ZSF.A с учётом погрешностей.")
    for phase in phases.values():
        phase["commands"].pop("XGFR", None)
    logic["switching_windows"]["handover_regen_press"]["commands"].pop("XGFR", None)
    logic["defaults"]["common_commands"].update(PILOT_OFF)
    for name in PILOT_PHASES:
        phases[name]["commands"].update(PILOT_ON)
        phases[name]["routes"].append(deepcopy(PILOT_IN))
    phases["eject"]["entry_conditions"].append("cap_at_or_below_tf")
    back = phases["return"]
    back["commands"].pop("MF")
    back["lock_release_commands"].remove("MF")
    back["conditions"].extend(RETURN_GUARDS + ["mbt_locked"])
    back["on_loss"] = "zsf_pilot_loss_or_stop"
    for route in back["routes"]:
        if route[2] == ["MF"]:
            route[2] = ["ZSF"]
    for fault in logic["faults"].values():
        if "MF" in fault.get("commands", {}):
            fault["commands"].pop("MF")
            fault["commands"].update(PILOT_OFF)
            fault["actions"] = fault.get("actions", "").replace("WK MF/MBT", "XZV и WK MBT")
    logic["faults"]["zsf_pilot_loss"] = deepcopy(logic["faults"]["stop"])
    logic["faults"]["zsf_pilot_loss"].update(
        applies=["return"], sensors=["zsf_x_bar", "zsf_open", "zsf_position_valid"],
        actions="Снять момент P1, подачу VR и заряд LP; запретить повторное движение. XZV на слив через OXC; "
                "независимые сливы MA/MB остаются активны. Испытать задержку прекращения подачи.",
    )
    logic["faults"]["zsf_position_fault"] = deepcopy(logic["faults"]["stop"])
    logic["faults"]["zsf_position_fault"].update(
        sensors=["zsf_open", "zsf_closed", "zsf_position_valid"],
        actions="Защёлкнуть отказ положения или несвоевременный ход, снять XZV и остановить.",
    )
    for name in ("zsf_pilot_loss", "zsf_position_fault"):
        logic["faults"][name]["commands"]["LR"] = "closed"
        logic["faults"][name]["routes"].append(deepcopy(PILOT_OUT))
    logic["zsf_sequence"] = {
        "open_at": "unload_complete", "open_conditions": PILOT_OPEN_GUARDS,
        "open_timeout_s": open_timeout_s, "opening_phases": list(PILOT_PHASES),
        "close_at": "return_complete", "close_conditions": ["ram_stopped"],
        "close_timeout_s": 1.05, "open_feedback": "zsf_open", "closed_feedback": "zsf_closed",
        "fault": "zsf_position_fault", "return_live_fault": "zsf_pilot_loss",
        "supply": PILOT_ON.copy(), "vent": PILOT_OFF.copy(),
        "pressure_note": "X измерять у клапана, после OXC. При возврате X ≥30 бар и ZSO должны держаться непрерывно.",
        "position_diagnostics": "Раздельные мишени и вводы. Вне хода ожидается один активный канал; "
                                "во время хода допустимы оба 0 до тайм-аута. Оба 1 или обрыв — немедленный stop. "
                                "Фронты подтверждаются каждый цикл, сброс ошибок вручную.",
    }
    logic["switching_windows"]["zsf_after_unload"] = {
        "conditions": PILOT_OPEN_GUARDS, "commands": PILOT_ON.copy(), "routes": [deepcopy(PILOT_IN)],
    }
    logic["switching_windows"]["zsf_after_return"] = {
        "conditions": ["ram_stopped"], "commands": PILOT_OFF.copy(), "routes": [deepcopy(PILOT_OUT)],
    }
    return logic


def generate(ma, open_timeout_s):
    write(DESIGN / "T-2.9c_circuit.yaml", circuit_model(ma))
    write(DESIGN / "T-2.9c_interlocks.yaml", interlock_model(open_timeout_s))
