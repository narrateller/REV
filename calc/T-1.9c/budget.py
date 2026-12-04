"""Update the T-1.9b single-unit estimate and filled mass from priced changes."""

from copy import deepcopy
import json
from math import fsum, log, pi
from statistics import mean

from cycle import HERE, ROOT, read_yaml, write_yaml

OLD = "calc/T-1.9b"
INPUTS = "calc/T-1.9c/procurement.yaml"
PLATE = HERE / "plate_fea/mesh_results.json"


def range_RUB(value):
    return value if isinstance(value, list) else [value, value]


def sum_ranges(values):
    return [fsum(column) for column in zip(*(range_RUB(value) for value in values), strict=True)]


def delta_range(new, old):
    return [a - b for a, b in zip(range_RUB(new), range_RUB(old), strict=True)]


def dump_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def cylinder_estimate(inputs, rates, dry_kg):
    points = deepcopy(inputs["points"])
    for row in points:
        row["price_RUB_kg"] = row["price_RUB"] / row["mass_kg"]
    near_force = sorted(row["price_RUB_kg"] for row in points if row["source"] != "cylinder_220")
    analog_RUB = [dry_kg * cost for cost in near_force]
    nonseries_RUB = [
        hours * rates["contractor_RUB_h"][rate]
        for hours, rate in zip(inputs["nonseries_h"], ("turn", "mill"), strict=True)
    ]
    total_RUB = sum_ranges([analog_RUB, nonseries_RUB, inputs["test_and_seals_RUB"]])
    return dict(points=points, dry_kg=dry_kg, comparable_force_RUB=analog_RUB,
                nonseries_RUB=nonseries_RUB, test_and_seals_RUB=inputs["test_and_seals_RUB"],
                estimate_RUB=total_RUB, note=inputs["note"])


def archive_frame(old_mass, mesh_rows):
    fine = mesh_rows[-1]
    thickness_mm = fine["thickness_mm"]
    assert thickness_mm == 155
    delta_mm = abs(fine["deflection_mm"] - mesh_rows[-2]["deflection_mm"])
    return dict(thickness_mm=thickness_mm, old_thickness_mm=155, force_N=1737000,
                max_deflection_mm=max(row["deflection_mm"] for row in mesh_rows),
                limit_mm=.15, meshes=mesh_rows, fine_delta_mm=delta_mm,
                converged=(len(mesh_rows) == 3 and delta_mm <= .002),
                plate_kg=old_mass["frame"]["front_plate"], mass_delta_kg=0., cost_delta_RUB=0.)


def cooling(cfg, station, densities):
    output = deepcopy(station)
    output["heat_from_gates_kW"] = max(row["oil_heat_kW"] for row in densities)
    design = max(output["heat_from_gates_kW"], cfg["minimum_design_loss_kW"]) * cfg["duty_factor"]
    oil_drop_K = 60 * design / (output["oil_flow_L_min"] * cfg["oil_density_kg_L"] *
                                cfg["oil_specific_heat_kJ_kg_K"])
    water_rise_K = cfg["water_out_C"] - cfg["water_in_C"]
    hot_K = cfg["oil_hot_C"] - cfg["water_out_C"]
    cold_K = cfg["oil_hot_C"] - oil_drop_K - cfg["water_in_C"]
    lmtd_K = (hot_K - cold_K) / log(hot_K / cold_K)
    output.update(design_heat_kW=design, oil_drop_K=oil_drop_K, LMTD_K=lmtd_K,
                  UA_min_kW_K=design / lmtd_K,
                  water_flow_L_min=60 * design / (cfg["water_specific_heat_kJ_kg_K"] *
                                                  water_rise_K * cfg["water_kg_L"]))
    return output


def import_estimate(config):
    fx = config["fx_RUB_EUR"]
    results = {}
    for kind, price_EUR in config["price_EUR"].items():
        rows = []
        for freight_EUR, other_RUB in zip(config["freight_to_border_EUR"],
                                         config["broker_and_terminal_RUB"], strict=True):
            customs_RUB = (price_EUR + freight_EUR) * fx
            duty_RUB = customs_RUB * config["duty_fraction"]
            vat_RUB = (customs_RUB + duty_RUB) * config["vat_fraction"]
            fee_RUB = next(fee for limit, fee in config["declaration_fee_brackets_RUB"]
                           if limit is None or customs_RUB <= limit)
            total_RUB = customs_RUB + duty_RUB + vat_RUB + fee_RUB + other_RUB
            rows.append(dict(customs_value_RUB=customs_RUB, duty_RUB=duty_RUB, vat_RUB=vat_RUB,
                             fee_RUB=fee_RUB, other_RUB=other_RUB, gross_RUB=total_RUB,
                             excluding_recoverable_vat_RUB=total_RUB-vat_RUB))
        results[kind] = dict(machine_EUR=price_EUR, scenarios=rows,
                             gross_RUB=[row["gross_RUB"] for row in rows])
    return results


def generate(cases):
    config = read_yaml(f"{OLD}/estimate.yaml")
    history = config.pop("calculated")
    legacy = history["variants"]["ah180"]
    bom_base = read_yaml(f"{OLD}/bom.yaml")
    positions = bom_base["positions"]
    sources = read_yaml(f"{OLD}/sources.yaml")
    inputs = read_yaml(INPUTS)
    for source in inputs["sources"].values():
        source["accessed_on"] = inputs["date"]
    sources["sources"].update(inputs["sources"])
    write_yaml("calc/T-1.9c/sources.yaml", sources)
    date = inputs["date"]
    tree_base = read_json(ROOT / OLD / "mass_tree.json")["variants"]["ah180"]
    rates = config["rates"]
    old_items = tree_base["items"]
    plate = archive_frame(old_items, read_json(PLATE))
    dry_kg = fsum(mass for key, mass in old_items["main_cylinder"].items() if key != "oil")
    cylinder = cylinder_estimate(inputs["cylinder"], rates, dry_kg)
    md = inputs["md"]
    old_md_RUB = positions["decompression"]["unit_cost_RUB"]
    new_md_kg = fsum(md[key] for key in ("cartridge_kg", "cover_kg", "assembly_allowance_kg"))
    new_md_RUB = sum_ranges([
        positions["lc40"]["unit_cost_RUB"], md["pilot_and_orifice_RUB"],
        md["block_steel_kg"] * rates["steel_RUB_kg"]["alloy"],
        [h * rates["contractor_RUB_h"]["mill"] for h in md["block_machining_h"]],
    ])
    md_result = dict(price_RUB=new_md_RUB, former_price_RUB=old_md_RUB,
                     delta_RUB=delta_range(new_md_RUB, old_md_RUB),
                     mass_delta_kg=new_md_kg-md["former_assembly_kg"], mass_kg=new_md_kg)
    md_url = inputs["sources"]["md_lc40"]["url"]
    positions["decompression"].update(
        manufacturer="Beijing Huade и подрядчик РФ", model="LC40/LFA40, пилот 3/2 и OR8",
        supplier="ИмпортТехСнаб и местный подрядчик", country="КНР / РФ",
        lead_time="не опубликован", checked_on=date, url=md_url,
        source="md_lc40", unit_cost_RUB=new_md_RUB,
        method="оценка: комплект LC40/LFA40 по аналогу T-1.9b, блок, пилот и шайба по нормочасам",
        reference="Huade RE 81010", note="Вставка без демпфирующего хвостовика. Код крышки и время открытия подтвердить.",
        price_sources=["logic_price", "shop"], mass_kg=new_md_kg,
    )
    positions["main_cylinder"].update(
        unit_cost_RUB=cylinder["estimate_RUB"], price_sources=[p["source"] for p in cylinder["points"]],
        method="оценка: ₽/кг цилиндров близкого усилия × сухая масса + единичная подготовка и испытания")
    positions["pump125"] = positions["pump180"] | dict(
        model="AH-A4VSO125LR2G/30R-PPB13N00", unit_cost_RUB=inputs["pump125"]["cost_RUB"],
        source="ah125", url=inputs["sources"]["ah125"]["url"], reference="Bosch Rexroth A4VSO125 LR2G",
        mass_kg=inputs["pump125"]["mass_kg"], note="Масса 88 кг по китайскому аналогу одноимённого кода.",
    )
    hp = inputs["pump140"]
    hp_proxy_RUB = hp["size_equivalent_RUB"]
    hp_cost_RUB = [hp_proxy_RUB, hp_proxy_RUB * inputs["pump125"]["cost_RUB"] / hp["AH125_DR_RUB"]]
    positions["pump140"] = positions["pump180"] | dict(
        manufacturer="Hengli", supplier="АВД-Плюс", model="HP3V140 LP0",
        unit_cost_RUB=hp_cost_RUB, source="hp3v140", url=inputs["sources"]["hp3v140"]["url"],
        price_sources=["pv140_mc_price", "ah125_dr_price", "ah125"],
        method="оценка: китайский PV140 с компенсатором давления; верх с надбавкой LR2G к DR по AH125",
        reference="HL-EN-HP3V 06/2026", mass_kg=hp["mass_kg"],
        note="Номинальные 350 бар, LP0. Уставку и скорость реакции на ступень давления подтвердить.",
    )
    motor, starter, cable = (inputs[name] for name in ("motor37", "starter37", "cable"))
    coupling = inputs["coupling"]
    network = inputs["network"]
    coupling_RUB = [hours * rates["contractor_RUB_h"]["mill"] for hours in coupling["rework_h"]]
    cable_RUB = [
        cable["length_m"] * cable["comparable_RUB_m"] * fraction * (cable["to_mm2"]/cable["from_mm2"] - 1)
        for fraction in cable["copper_cost_fraction"]
    ]
    fuse_delta_RUB = network["fuse_count"] * (network["fuse_37_RUB"] - network["fuse_30_RUB"])
    network_RUB = [fuse_delta_RUB + hours * rates["contractor_RUB_h"]["install"]
                   for hours in network["assembly_h"]]
    cable_kg = cable["length_m"] * (cable["to_kg_m"] - cable["from_kg_m"])
    drive_delta = {
        "motor": dict(cost_RUB=delta_range(motor["cost_RUB"], positions["motor"]["unit_cost_RUB"]),
                      mass_kg=motor["mass_kg"]-old_items["station"]["main_motor"]),
        "starter": dict(cost_RUB=delta_range(starter["cost_RUB"], positions["starter"]["unit_cost_RUB"]),
                        mass_kg=starter["mass_delta_kg"]),
        "coupling": dict(cost_RUB=coupling_RUB, mass_kg=coupling["mass_delta_kg"]),
        "cable": dict(cost_RUB=cable_RUB, mass_kg=cable_kg),
        "network": dict(cost_RUB=network_RUB, mass_kg=network["mass_delta_kg"]),
    }
    drive_total = dict(cost_RUB=sum_ranges(row["cost_RUB"] for row in drive_delta.values()),
                       mass_kg=fsum(row["mass_kg"] for row in drive_delta.values()))
    apparent_kVA = 37 / motor["shaft_efficiency"] / motor["power_factor"]
    peak_motor_torque_per_kW_Nm = 60_000 / (2 * pi * motor["rated_rpm"])
    drive_delta["total"] = drive_total | dict(apparent_kVA=apparent_kVA,
                                            torque_Nm_per_kW=peak_motor_torque_per_kW_Nm)
    options = {}
    masses = {}
    costs = {}
    for name, case in cases.items():
        cc, motor_kW = case["pump_cc"], case["motor_kW"]
        parts = deepcopy(old_items)
        parts["station"]["metering_and_decompression"] += md_result["mass_delta_kg"]
        parts["station"]["main_pump"] = {125: inputs["pump125"]["mass_kg"], 140: hp["mass_kg"], 180: 102}[cc]
        option = {key: deepcopy(row) for key, row in positions.items()
                  if (not key.startswith("pump") or key == f"pump{cc}") and not key.startswith("working_acc")}
        if cc == 140:
            parts["station"]["pump_combination_drive"] += hp["adapter_kg"]
            joint = option["bellhousing_and_coupling"]
            joint["unit_cost_RUB"] = sum_ranges([
                joint["unit_cost_RUB"],
                [hours * rates["contractor_RUB_h"]["mill"] for hours in hp["adapter_h"]],
            ])
            joint["note"] = "Адаптация под фланец и вал Hengli, оценка 6–12 ч."
        if motor_kW == 37:
            parts["station"]["main_motor"] = motor["mass_kg"]
            parts["station"]["pump_combination_drive"] += coupling["mass_delta_kg"]
            parts["periphery"]["electrical"] += cable_kg + network["mass_delta_kg"] + starter["mass_delta_kg"]
            option["motor"].update(manufacturer="Aikon", supplier="DN.ru", model="YE3 225S4-B3-37-1480",
                                   unit_cost_RUB=motor["cost_RUB"], checked_on=date, source="motor37",
                                   url=inputs["sources"]["motor37"]["url"],
                                   price_sources=["motor37_price"], method="публичная цена на 28.09.2026",
                                   note="306 кг, IE3, 1500 об/мин синхронные, 1480 об/мин номинальные",
                                   lead_time="срок не опубликован", reference="D300-05244")
            option["starter"].update(purpose="плавный пуск 37 кВт", model="УПП1-37К-В",
                                     unit_cost_RUB=starter["cost_RUB"], source="starter37",
                                     url=inputs["sources"]["starter37"]["url"],
                                     note="75 А, номинал двигателя 69,6 А")
            joint = option["bellhousing_and_coupling"]
            joint["unit_cost_RUB"] = sum_ranges([joint["unit_cost_RUB"], coupling_RUB])
            joint["note"] = "Муфта 400 Н·м, адаптация под габарит 225 и вал Ø60, 3–6 ч по ставкам T-1.9b."
            for key, source, model, method in (
                ("cable", "cable_price", "ВВГнг(А)-LS 4×25 вместо 4×16, 10 м",
                 "оценка: доля меди 55–85 % в цене метра и приращение номинального сечения"),
                ("network", "network_fuse_price", "Адаптация защиты и выводов линии 380 В",
                 "оценка: разница цен вставок 200/250 А плюс 2–4 ч монтажа по ставкам T-1.9b"),
            ):
                option[key + "_upgrade"] = dict(qty=1, purpose="доплата ветви 37 кВт", model=model,
                                                 unit_cost_RUB=drive_delta[key]["cost_RUB"], source=source,
                                                 checked_on=date, url=inputs["sources"][source]["url"],
                                                 method=method)
        groups_kg = {key: fsum(group.values()) for key, group in parts.items()}
        mass_kg = fsum(groups_kg.values())
        masses[name] = dict(items=parts, groups_kg=groups_kg, total_kg=mass_kg,
                            delta_from_T19b_kg=mass_kg-tree_base["total_kg"])
        options[name] = option
        purchased = [dict(position=key, qty=row["qty"],
                          total_RUB=[row["qty"] * value for value in range_RUB(row["unit_cost_RUB"])])
                     for key, row in option.items()]
        subtotals = legacy["subtotals"] | dict(purchased_RUB=sum_ranges(row["total_RUB"] for row in purchased),
                                               frame_RUB=legacy["subtotals"]["frame_RUB"] + plate["cost_delta_RUB"])
        total_RUB = sum_ranges(subtotals.values())
        costs[name] = dict(cost_range_RUB=total_RUB, cost_RUB=mean(total_RUB),
                           delta_from_T19b_RUB=delta_range(total_RUB, legacy["cost_range_RUB"]),
                           subtotals=subtotals, purchased=purchased, fabricated=legacy["fabricated"],
                           contractor=legacy["contractor"], extras=legacy["extras"],
                           station=cooling(config["station"], history["station"], case["density_cases"]))
    import_cfg = config["import_comparison"]
    import_cfg.update(fx_RUB_EUR=89.9289, fx_as_of=date)
    import_cfg["source_ids"] = [s for s in import_cfg["source_ids"] if s != "currency"] + ["currency_04"]
    imports = import_estimate(import_cfg)
    config["calculated"] = dict(variants=costs, frame_columns=history["frame_comparison"]["columns"],
                                front_plate=plate, drive_delta=drive_delta, cylinder=cylinder,
                                decompression=md_result, imports=imports)
    write_yaml("calc/T-1.9c/bom.yaml", {k: v for k, v in bom_base.items() if k != "positions"}
               | dict(variants=options))
    write_yaml("calc/T-1.9c/estimate.yaml", config)
    dump_json(HERE / "mass_tree.json", dict(variants=masses, baseline_T19b_kg=tree_base["total_kg"]))
    return dict(masses=masses, costs=costs, drive_delta=drive_delta, cylinder=cylinder,
                imports=imports, plate=plate, md=md_result)

