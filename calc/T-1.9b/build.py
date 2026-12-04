"""Reproduce the architecture screens, filled mass and single-unit estimate."""

from copy import deepcopy
from math import fsum, log, pi, prod
import json
from statistics import mean

import yaml

from cycle import BASE, HERE, ROOT, filename
from frame import compare_frames, steel_kg
from engineering import PROOF_FORCE_N


def yaml_input(name):
    return yaml.safe_load((HERE / name).read_text(encoding="utf-8"))


def json_write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")


def cost_range(value):
    return tuple(value) if isinstance(value, list) else (value, value)


def total_range(values):
    return [fsum(column) for column in zip(*(cost_range(value) for value in values), strict=True)]


def cycle_results():
    results = {}
    for case in ("baseline", "ah180", "hd250", "hd250_return", "hd250_priority",
                 "ah180_reference_efficiency", "ah180_eta_total", "ah180_lp"):
        path = ROOT / filename(case)
        if not path.is_file():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        gate = data["gates"][-1]
        detail = gate["details"]
        results[case] = dict(
            statuses={g["id"]: g["status"] for g in data["gates"]},
            density_cases=detail.get("feed_overlap_by_density", []),
            violations=detail["cycle_model_input_violations"], raw_file=path.name,
            false_checks=[k for k, v in detail["checks"].items() if v is False],
            oil_L=detail.get("total_pump_oil_L"),
            hydraulics=detail.get("hydraulic_summary"),
        )
    return results


def station_screen(cfg, cycle, base_tree):
    peak_loss_kW = max(
        (row["oil_heat_kW"] or 0
         for name, result in cycle.items() if name in {"ah180", "hd250", "baseline"}
         for row in result["density_cases"]),
        default=0,
    )
    lx, ly, lz = (units - 2 * cfg["vented_tank_wall_mm"] for units in cfg["vented_tank_outer_mm"])
    tank_volume_L = lx * ly * lz / 1e6
    level_area_mm2 = lx * ly
    base = yaml.safe_load((ROOT / BASE).read_text(encoding="utf-8"))
    main = base["main_cylinder"]
    pair = base["cycle_model"]["rapid_pair"]
    shoe = base["precompaction"]["cylinder"]
    gate = base["drive"]["slide_gate_cylinder"]
    # Bound net working inventory by all rod displacements in the same direction.
    rod_sweep_L = pi / 4e6 * fsum((main["rod_mm"]**2 * main["stroke_mm"],
                                   pair["count"] * pair["rod_mm"]**2 * main["stroke_mm"],
                                   shoe["rod_mm"]**2 * shoe["stroke_mm"],
                                   gate["rod_mm"]**2 * gate["stroke_mm"]))
    nominal_L = cfg["vented_nominal_oil_L"]
    anchor = base["cycle_model"]["tank"]
    density = cfg["oil_density_kg_L"]
    expansion_L = (nominal_L + anchor["oil_L"]) * cfg["volumetric_expansion_per_K"] * cfg["oil_hot_minus_fill_C"]
    min_level_mm = (nominal_L - rod_sweep_L) * 1e6 / level_area_mm2
    headspace_mm = (tank_volume_L - nominal_L - rod_sweep_L - expansion_L) * 1e6 / level_area_mm2
    flow = cfg["circulation_L_min"]
    design_heat_kW = max(peak_loss_kW, cfg["minimum_design_loss_kW"]) * cfg["duty_factor"]
    oil_drop_K = 60 * design_heat_kW / (flow * density * cfg["oil_specific_heat_kJ_kg_K"])
    water_rise_K = cfg["water_out_C"] - cfg["water_in_C"]
    water_flow_L_min = 60 * design_heat_kW / (cfg["water_specific_heat_kJ_kg_K"] * water_rise_K
                                             * cfg["water_kg_L"])
    hot_approach_K = cfg["oil_hot_C"] - cfg["water_out_C"]
    cold_approach_K = cfg["oil_hot_C"] - oil_drop_K - cfg["water_in_C"]
    lmtd_K = (hot_approach_K - cold_approach_K) / log(hot_approach_K / cold_approach_K)
    a, b = cfg["support_RHS_outer_mm"]
    wall = cfg["support_RHS_wall_mm"]
    tabs_n, *tabs_mm = cfg["support_tabs_mm"]
    support_kg = steel_kg((a * b - (a - 2 * wall) * (b - 2 * wall)) * cfg["support_RHS_total_mm"]
                           + prod(cfg["support_plate_mm"]) + tabs_n * prod(tabs_mm))
    tank_kg = steel_kg(prod(cfg["vented_tank_outer_mm"]) - lx * ly * lz) + cfg["baffles_feet_and_flange_kg"]
    max_model_flow_L_min = base["drive"]["pump_max_flow_L_min"]
    return dict(
        heat_from_gates_kW=peak_loss_kW, design_heat_kW=design_heat_kW,
        oil_flow_L_min=flow, water_flow_L_min=water_flow_L_min, oil_drop_K=oil_drop_K,
        LMTD_K=lmtd_K, UA_min_kW_K=design_heat_kW / lmtd_K,
        tank_kg=tank_kg, support_kg=support_kg, vented_tank_gross_L=tank_volume_L,
        vented_oil_L=nominal_L, oil_thermal_expansion_L=expansion_L,
        rod_sweep_L=rod_sweep_L, min_level_mm=min_level_mm, hot_min_headspace_mm=headspace_mm,
        assumed_level_geometry_ok=(min_level_mm >= cfg["min_normal_submergence_mm"]
                                   and headspace_mm >= cfg["oil_headspace_mm_min"]),
        circulation_residence_s=60 * (nominal_L - rod_sweep_L) / flow,
        worst_suction_turnover_s=60 * (nominal_L - rod_sweep_L) / max_model_flow_L_min,
        pressurized_tank_oil_L=anchor["oil_L"], pressurized_tank_gross_L=anchor["gross_L"],
        pressurized_tank_gauge_bar=anchor["gauge_bar"],
        other_oil_L=18 + base_tree["main_cylinder"]["oil"] / density,
    )


def wear_screen(config, rates):
    results = {}
    minimum_k, maximum_k = config["coefficient_range"]
    hardness_N_mm2 = config["hardness_HBW"] * config["hardness_conversion_N_mm2_per_HBW"]
    for key, part in config["parts"].items():
        mass_kg = fsum(steel_kg(n * a * b * t) for n, a, b, t in part["pieces_mm"])
        max_piece_kg = max(steel_kg(a * b * t) for _, a, b, t in part["pieces_mm"])
        wear_allowed_mm3 = part["wear_area_mm2"] * part["wear_limit_mm"]
        per_cycle_mm3 = part["normal_abrasive_N"] * part["slip_mm_per_cycle"] / hardness_N_mm2
        cycles = [wear_allowed_mm3 / (k * per_cycle_mm3) for k in (maximum_k, minimum_k)]
        install_RUB = part["contractor_h"] * rates["contractor_RUB_h"]["mill"]
        stock_kg = mass_kg * (1 + rates["stock_waste_fraction"]["wear"])
        results[key] = dict(
            mass_kg=mass_kg, max_piece_kg=max_piece_kg, stock_kg=stock_kg,
            est_life_cycles=cycles, est_life_h_at_6_s=[x / 600 for x in cycles],
            change_minutes=sum(row[0] for row in part["service_minutes"]),
            machining_RUB=install_RUB,
            cost_RUB=install_RUB + stock_kg * rates["steel_RUB_kg"]["wear"],
        )
    minutes = sum(row[0] for row in config["service"]["common_minutes"])
    minutes += sum(row["change_minutes"] for row in results.values())
    return dict(parts=results, change_minutes=minutes, change_h=minutes / 60,
                mass_kg=fsum(x["mass_kg"] for x in results.values()),
                cost_RUB=fsum(x["cost_RUB"] for x in results.values()))


def filled_mass(base, frame, cfg, station, wear, pump_size):
    tree = deepcopy(base)
    tree["frame"] = frame["parts_kg"] | {"wire_deposited": frame["weld_deposit_kg"]}
    plant = tree["station"]
    plant.update(vented_tank=station["tank_kg"], base=station["support_kg"],
                 main_motor=cfg["main_motor_kg"], main_pump=cfg[f"pump{pump_size}_kg"],
                 cooler_circuit=cfg["assumed_heat_exchanger_and_fittings_kg"],
                 priority_assembly=cfg["added_priority_assembly_kg"],
                 plant_oil=cfg["oil_density_kg_L"] *
                 (station["vented_oil_L"] + station["pressurized_tank_oil_L"] + 18))
    if pump_size == 250:
        plant["larger_pump_mount"] = cfg["upgraded_pump_mount_kg"]
    # Existing tooling allowances include material at the wear interfaces.
    # Retain all original material allowances and add the cassettes in full.
    tree["wear"] = {key: part["mass_kg"] for key, part in wear["parts"].items()}
    tree["wear"]["retaining_strips_fasteners_and_lift_eyes"] = 6.
    return tree


def procured(positions, pump_size, working_acc):
    rows = []
    for key, position in positions.items():
        if key.startswith("working_acc") and not working_acc:
            continue
        if key.startswith("pump") and key != f"pump{pump_size}":
            continue
        rows.append(dict(position=key, qty=position["qty"], total_RUB=[
            price * position["qty"] for price in cost_range(position["unit_cost_RUB"])]))
    return rows


def import_estimate(cfg):
    results = {}
    fx = cfg["fx_RUB_EUR"]
    for name, price_EUR in cfg["price_EUR"].items():
        rows = []
        for freight_EUR, clearing_RUB in zip(
            cfg["freight_to_border_EUR"], cfg["broker_and_terminal_RUB"], strict=True
        ):
            customs_value_RUB = (price_EUR + freight_EUR) * fx
            duty_RUB = customs_value_RUB * cfg["duty_fraction"]
            vat_RUB = (customs_value_RUB + duty_RUB) * cfg["vat_fraction"]
            fees_RUB = next(fee for ceiling, fee in cfg["declaration_fee_brackets_RUB"]
                            if ceiling is None or customs_value_RUB <= ceiling)
            gross_RUB = customs_value_RUB + duty_RUB + vat_RUB + fees_RUB + clearing_RUB
            rows.append(dict(customs_value_RUB=customs_value_RUB, freight_EUR=freight_EUR,
                             duty_RUB=duty_RUB, vat_RUB=vat_RUB, fees_RUB=fees_RUB,
                             broker_and_terminal_RUB=clearing_RUB, gross_RUB=gross_RUB,
                             gross_EUR=gross_RUB / fx, excluding_recoverable_vat_RUB=gross_RUB - vat_RUB))
        results[name] = dict(machine_EUR=price_EUR, machine_RUB=price_EUR * fx,
                             scenarios=rows, gross_RUB=[x["gross_RUB"] for x in rows],
                             gross_EUR=[x["gross_EUR"] for x in rows])
    return results


def variant_cost(config, frame, tree, wear, bom, pump_size, working_acc):
    rates = config["rates"]
    purchased = procured(bom, pump_size, working_acc)
    fabricated = []
    for row in config["fabricated"]:
        parts = [key.split(".") for key in row["tree_items"]]
        finished_kg = fsum(tree[branch][item] for branch, item in parts)
        material = row["steel"]
        stock_kg = finished_kg * (1 + rates["stock_waste_fraction"][material])
        fixed_RUB = (stock_kg * rates["steel_RUB_kg"][material]
                     + (row["cut_h"] + row["weld_h"]) * rates["shop_RUB_h"]
                     + row["wire_kg"] * rates["wire_RUB_kg"])
        fabricated.append(row | dict(finished_kg=finished_kg, stock_kg=stock_kg,
                                     cost_RUB=[fixed_RUB + x for x in row["other_RUB"]]))
    contractor = []
    for row in config["contract"]:
        ref = row["mass_ref"]
        if ref == "tooling_base":
            mass_kg = fsum(tree["tooling"][k] for k in ("chamber_roof_shoe", "punch_and_carriage", "gate_and_drive"))
        elif ref is None:
            mass_kg = 0
        elif "." not in ref:
            mass_kg = fsum(tree[ref].values())
        else:
            group, part = ref.split(".")
            mass_kg = tree[group][part]
        contractor.append(row | dict(mass_kg=mass_kg, cost_RUB=row["hours"] * rates["contractor_RUB_h"][row["rate"]]))
    extras = list(config["budget_extras"])
    if pump_size == 250:
        extras.append(dict(part="колокол и опора под типоразмер 250", cost_RUB=config["station"]["upgraded_pump_mount_RUB"]))
    ranges = dict(
        purchased_RUB=total_range([row["total_RUB"] for row in purchased]),
        fabricated_RUB=total_range([row["cost_RUB"] for row in fabricated]),
        contractor_RUB=fsum(row["cost_RUB"] for row in contractor),
        extras_RUB=total_range([row["cost_RUB"] for row in extras]),
        frame_RUB=frame["total_RUB"], wear_RUB=wear["cost_RUB"],
    )
    grand = total_range(ranges.values())
    return dict(cost_range_RUB=grand, cost_RUB=mean(grand), subtotals=ranges,
                purchased=purchased, fabricated=fabricated, contractor=contractor, extras=extras)


def return_cap_screen():
    base = yaml.safe_load((ROOT / BASE).read_text(encoding="utf-8"))
    cfg = base["cycle_model"]
    valve = cfg["valves"]
    pair = cfg["rapid_pair"]
    bore_mm = base["main_cylinder"]["bore_mm"]
    pair_area_m2 = pair["count"] * pi * (pair["bore_mm"]**2 - pair["rod_mm"]**2) / 4e6
    cap_area_m2 = pi * bore_mm**2 / 4e6
    flow_L_min = valve["rapid_back_metering_L_min"]
    speed_m_s = flow_L_min / (60000 * pair_area_m2)
    hypothetical_cap_L_min = valve["zsf_max_L_min"]
    hypothetical_speed_m_s = hypothetical_cap_L_min / (60000 * cap_area_m2)
    return dict(
        qualified_speed_m_s=speed_m_s, qualified_pair_feed_L_min=flow_L_min,
        cap_exhaust_at_qualified_speed_L_min=speed_m_s * 60000 * cap_area_m2,
        hypothetical_pair_feed_L_min=hypothetical_speed_m_s * 60000 * pair_area_m2,
        hypothetical_speed_m_s=hypothetical_speed_m_s,
        ideal_travel_saving_over_371_mm=0.371 * (1 / speed_m_s - 1 / hypothetical_speed_m_s),
    )


def main():
    config = yaml_input("estimate.yaml")
    bom = yaml_input("bom.yaml")["positions"]
    wear = wear_screen(yaml_input("wear_parts.yaml"), config["rates"])
    wear["cost_RUB"] += config["station"]["wear_retention_hardware_RUB"]
    frames = compare_frames(config["rates"], config)
    case = cycle_results()
    source_tree = json.loads((ROOT / "calc/T-1.9/mass_trees.json").read_text(encoding="utf-8"))["A2-0"]
    base = {group: {part: row["mass_kg"] for part, row in items.items()}
            for group, items in source_tree.items()}
    station = station_screen(config["station"], case, base)
    lp_path = ROOT / "calc/T-1.9/params/params.a2-3.yaml"
    lp_cfg = yaml.safe_load(lp_path.read_text(encoding="utf-8"))["cycle_model"]["lp"]
    gas_bar = lp_cfg["precharge_bar"] + 1
    exponent = 1 / lp_cfg["exponent"]
    lp_oil_L = lp_cfg["shell_L"] * ((gas_bar / (lp_cfg["low_bar"] + 1))**exponent
                                    - (gas_bar / (lp_cfg["high_bar"] + 1))**exponent)
    lp_max_fill_L = lp_cfg["shell_L"] * (1 - (gas_bar / (lp_cfg["high_bar"] + 1))**exponent)
    variants, trees, costs = {}, {}, {}
    configurations = (("ah180", 180, "columns"), ("hd250", 250, "columns"),
                      ("ah180_lp", 180, "columns"))
    for label, pump_size, frame_id in configurations:
        working_acc = label == "ah180_lp"
        tree = filled_mass(base, frames[frame_id], config["station"], station, wear, pump_size)
        if working_acc:
            tree["station"]["working_accumulator_with_hardware"] = config["station"]["working_acc_installation_kg"]
            tree["station"]["working_accumulator_oil"] = config["station"]["oil_density_kg_L"] * lp_max_fill_L
        group_masses = {group: fsum(items.values()) for group, items in tree.items()}
        mass_kg = fsum(group_masses.values())
        trees[label] = dict(items=tree, groups_kg=group_masses, total_kg=mass_kg,
                            delta_from_target_kg=mass_kg - 4000)
        costs[label] = variant_cost(config, frames[frame_id], tree, wear, bom, pump_size, working_acc)
        actual = case.get(label, {})
        densities = {x["bulk_density_kg_m3"]: x for x in actual.get("density_cases", [])}
        times = {f"cycle_s_{density}": densities.get(density, {}).get("cycle_s")
                 for density in (90, 160)}
        power = {key: max((x[key] for x in densities.values() if x[key] is not None), default=None)
                 for key in ("rms_kW", "peak_kW")}
        variants[label] = dict(times, **power, mass_kg=mass_kg,
                               cost_RUB=costs[label]["cost_RUB"],
                               cost_range_RUB=costs[label]["cost_range_RUB"],
                               pumps=1, working_accumulators=int(working_acc), valves_ge_NG25=11 + int(working_acc),
                               pilot_pump_sections=2, circulation_pumps=1, tanks=2,
                               sanctioned_items=0, frame=frame_id)
    imported = import_estimate(config["import_comparison"])
    config["calculated"] = dict(variants=costs, imports=imported, frame_comparison=frames,
                                wear=wear, station=station)
    (HERE / "estimate.yaml").write_text(yaml.safe_dump(config, allow_unicode=True, sort_keys=False),
                                       encoding="utf-8")
    json_write(HERE / "mass_tree.json", dict(baseline_kg={k: fsum(v.values()) for k, v in base.items()},
                                            variants=trees))
    json_write(HERE / "results.json", dict(
        proof_force_N=PROOF_FORCE_N, variants=variants, station=station, wear=wear,
        frames=frames, gates=case, import_comparison=imported,
        working_accumulator_model=lp_cfg | {"useful_oil_L": lp_oil_L, "max_fill_L": lp_max_fill_L},
        return_cap_screen=return_cap_screen(),
        assumptions=dict(
            frame_screen="T-1.9, статика и ресурс на уровне ручного скрининга; детали, резьба и податливость с сертификатами",
            wear="Объём износа по Арчарду, сценарий без натурной калибровки",
            pump="Замещающие карты с понижением КПД и постоянной составляющей потерь, время перекладки из базы",
        ),
    ))


if __name__ == "__main__":
    main()
