"""Reconcile the station and three machine-A variants against station.t29b."""

from math import fsum

from build_scheme import DESIGN, read, write


def calculate(sources):
    station = read(DESIGN / "station.t29b.yaml")
    station["task"] = "T-2.9c"
    station["status"] = "ENGINEERING_RELEASE_T29C"
    original_kg = station["mass_kg"]
    original_rows = {row["id"]: row for row in station["mass_rows"]}
    old_housing = original_rows["T26-MF_housing"]
    original_source = "design/hydraulics/station.t29b.yaml"
    catalog = sources["catalogs"]
    estimates_source = "calc/T-2.9c/sources.yaml#station_mass_estimates"
    estimates = sources["station_mass_estimates"]
    mf_kg = catalog["mf"]["ng50_wk_kg"] + catalog["mf"]["position_switch_E_kg"]

    changes = [
        ("MF WK E", "NG50 Double-B WK E", "Снят", mf_kg, 0., catalog["mf"]["url"],
         "Слив A ГЦ через ZSF. Масса 33,9 + 1,1 кг, списывается из T16-07."),
        ("Блок MF", "Корпус Double-B", "Снят", old_housing["mass_kg"], 0., original_source,
         "Только учтённый корпус T26-MF_housing."),
        ("ZSF", "NG100 пассивный", "NG100 D00 с пилотом", 15., 15., catalog["zsf_2020"]["url"],
         "Тот же типоразмер. Пилотные детали учтены отдельными строками."),
        ("XZV", "—", "4WE 6 D6X", 0., catalog["we6"]["mass_kg"], catalog["we6"]["url"],
         "Пружинный сброс, соленоид 24 В DC."),
        ("OXO", "—", "Демпфер Ø1,0", 0., estimates["OXO"], estimates_source,
         "Шайба в P распределителя, проектная оценка."),
        ("OXC", "—", "Дроссель Ø1,35", 0., estimates["OXC"], estimates_source,
         "Вставка в блок X, проектная оценка."),
        ("CZX", "—", "M-SR 8 KE05", 0., catalog["msr8"]["mass_kg"], catalog["msr8"]["url"],
         "Обход OXC в сторону X при подаче."),
        ("XZR", "—", "Редукционный клапан", 0., estimates["XZR"], estimates_source,
         "Ограничить питание X ≤150 бар, заложен бюджет на клапан."),
        ("Блок X и плита XZV", "—", "Блок на X и плита NG6", 0., estimates["pilot_blocks"], estimates_source,
         "Верхняя оценка по сплошным стальным габаритам."),
        ("Линии и крепёж X", "Пилот MF", "Питание, индивидуальный слив, крепёж", 0.,
         estimates["pilot_plumbing"], estimates_source, "Прирост по верхней оценке без кредита за старые линии."),
        ("Контроль пилота ZSF", "ZSC", "PTZX, PTZF, ZSO, контроль малых Δp", 0.,
         estimates["pilot_sensors"], estimates_source, "Дополнительные сигналы и крепления, бюджет."),
        ("Торцевой блок MA", "Разнесённые элементы", "Компактный блок MA", 0.,
         estimates["ma_block_reserve"], estimates_source, "Проектный резерв сверх переноса существующих клапанов."),
    ]
    records = [
        {"element": item, "before": before, "after": after, "base_kg": old, "revision_kg": new,
         "delta_kg": new - old, "source": source, "basis": basis}
        for item, before, after, old, new, source, basis in changes
    ]
    original_rows["T16-07"]["mass_kg"] -= mf_kg
    original_rows["T16-07"]["composition"] = "MBT NG40, LR NG32 и прочие установленные 2WRCE."
    original_rows["T16-08"]["composition"] = ("SAF32E SAL/SAX 24,8 кг за пару до адаптеров. "
                                              "Исторический резерв сохраняется полностью.")
    original_rows["T16-10"]["part"] = "ZSF NG100 D00, пилотное открытие"
    station["mass_rows"].remove(old_housing)
    for row in records:
        if row["delta_kg"] <= 0:
            continue
        station["mass_rows"].append({
            "id": f"T29C-{row['element']}", "part": row["after"], "mass_kg": row["revision_kg"],
            "source": row["source"], "basis": row["basis"],
        })
    delta_kg = fsum(row["delta_kg"] for row in records)
    station["mass_kg"] = fsum(row["mass_kg"] for row in station["mass_rows"])
    assert abs(station["mass_kg"] - original_kg - delta_kg) < 1e-9
    # Every earlier ledger remains a historical record, including open PC and mass qualifications.
    preceding = station["mass_reconciliation_t29b"]
    machine = {}
    for key, row in preceding["machine_A_variants"].items():
        mass_kg = row["t29b_kg"] + delta_kg
        machine[key] = {
            "t29b_kg": row["t29b_kg"], "t29c_kg": mass_kg, "over_5000_kg": mass_kg - 5000,
            "upper_with_project_allowances_kg": row["upper_with_project_allowances_kg"] + delta_kg,
        }
    station["mass_acceptance"] = "PASS_DELTA_MACHINE_A_ABOVE_TARGET_D_OP_23" if delta_kg <= 0 else "STOP"
    mass_range = [min(row["t29c_kg"] for row in machine.values()),
                  max(row["t29c_kg"] for row in machine.values())]
    diff = {
        "station_t29b_kg": original_kg, "station_kg": station["mass_kg"],
        "station_delta_vs_t29b_kg": delta_kg,
        "station_upper_with_project_allowances_kg":
            preceding["station_upper_with_project_allowances_kg"] + delta_kg,
        "station_delta_pass": delta_kg <= 0, "changes": records,
        "machine_A_variants": machine, "machine_A_kg_range": mass_range,
        "machine_A_limit_kg": 5000,
    }
    station["mass_reconciliation_t29c"] = diff
    station["open_items"] = [
        "Подтвердить паспорт TF 80 л и присоединения ZSF, пилотного узла и торцевого блока MA."
        if "совместимость корпуса MF Double-B" in item else item for item in station["open_items"]
    ]
    hydraulic = station["hydraulics"]
    hydraulic["reference_cycle_source"] = "gates.t29c.json"
    hydraulic["circuit_source"] = "design/hydraulics/T-2.9c_circuit.yaml"
    hydraulic["interlocks_source"] = "design/hydraulics/T-2.9c_interlocks.yaml"
    for value in hydraulic.values():
        if isinstance(value, dict) and "MF" in value:
            del value["MF"]
            value["main_filling"] = "TF → ZSF → CYM.A на прямом ходе. CYM.A → ZSF → TF на возврате."
            value["stop"] = "Снять момент P1. ZU открыт, XZV выпускает X через OXC, MBT заперт. SAL/SAX на сброс."
    cooling = station["cooling"]
    pilot_added_kW = catalog["we6"]["coil_W"] / 1000 + estimates["additional_control_W"] / 1000
    for field in ("installed_base_kW", "installed_with_air_option_kW"):
        cooling[field] += pilot_added_kW
    for consumer, kw, source in (
        ("XZV", catalog["we6"]["coil_W"] / 1000, catalog["we6"]["url"]),
        ("PTZX, PTZF, ZSO и диагностика", estimates["additional_control_W"] / 1000, estimates_source),
    ):
        cooling["installed_power_breakdown"].append({"consumer": consumer, "installed_kW": kw, "source": source})
    return station, diff, pilot_added_kW


def generate(sources):
    station, diff, added_kW = calculate(sources)
    write(DESIGN / "station.t29c.yaml", station)
    return station, diff, added_kW
