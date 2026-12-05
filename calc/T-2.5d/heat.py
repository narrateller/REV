"""Rate the cooling candidates and retain the limits of the catalogue data."""

from importlib.util import module_from_spec, spec_from_file_location
from math import fsum, log

from cycle import ROOT, WORK, read, read_json, write_json


def plate_rating(plate, oil_C, water_C, factor, required_kW, prior):
    """Use the smaller of the stated duty and the two fluid energy balances."""
    oil_capacity_kW_K = plate["oil_L_min"] / 60 * 0.87 * 1.98
    water_capacity_kW_K = plate["water_L_min"] / 60 * 0.996 * 4.18
    oil_balance_kW = oil_capacity_kW_K * (plate["rating_oil_in_C"] - plate["rating_oil_out_C"])
    water_balance_kW = water_capacity_kW_K * (plate["rating_water_out_C"] - plate["rating_water_in_C"])
    clean_kW = min(plate["clean_kW"], oil_balance_kW, water_balance_kW)
    rating_delta_K = plate["rating_oil_in_C"] - plate["rating_water_in_C"]
    delta_K = oil_C - water_C
    dirty_kW = clean_kW * delta_K / rating_delta_K * factor

    def counterflow_UA_W_K(heat_kW, inlet_delta_K):
        minimum = min(oil_capacity_kW_K, water_capacity_kW_K)
        ratio = minimum / max(oil_capacity_kW_K, water_capacity_kW_K)
        effectiveness = heat_kW / (minimum * inlet_delta_K)
        return minimum * 1000 * log((1 - ratio * effectiveness) / (1 - effectiveness)) / (1 - ratio)

    clean_UA_W_K = counterflow_UA_W_K(clean_kW, rating_delta_K)
    target_UA_W_K = counterflow_UA_W_K(required_kW, delta_K)
    fouling_m2_K_W = prior["water_fouling_m2_K_W"] + prior["oil_fouling_m2_K_W"]
    min_area_m2 = fouling_m2_K_W / (1 / target_UA_W_K - 1 / clean_UA_W_K)
    return dict(model=plate["name"], design_oil_L_min=plate["oil_L_min"], design_water_L_min=plate["water_L_min"],
                oil_inlet_C=oil_C, water_inlet_C=water_C, rating_delta_K=rating_delta_K,
                clean_catalogue_kW=plate["clean_kW"], oil_balance_rating_kW=oil_balance_kW,
                water_balance_rating_kW=water_balance_kW, clean_used_kW=clean_kW,
                clean_UA_W_K=clean_UA_W_K, target_dirty_UA_W_K=target_UA_W_K,
                needed_area_for_TEMA_m2=min_area_m2, published_area_m2=None,
                dirty_kW=dirty_kW, required_clean_at_rating_kW=required_kW * rating_delta_K / (delta_K * factor),
                water_rise_at_screen_K=dirty_kW / water_capacity_kW_K,
                oil_dp_bar=plate["oil_dp_bar"], water_dp_bar=plate["water_dp_bar"],
                fan_kW=0, dry_kg=None, thermal_screen_pass=dirty_kW >= required_kW,
                catalogue_point_for_scaling=True, working_point_confirmed=False)


def calculate(sources):
    project = sources["cooling"]["process"]
    design = sources["round_2"]
    water, air = design["water"], design["air"]
    prior = read_json(ROOT / "calc/T-2.5b/results.json")["cooling"]["heat"]
    station = read(ROOT / "design/hydraulics/station.t29g.yaml")
    breakdown = station["cooling"]["installed_power_breakdown"]
    nominal_kW = read_json(ROOT / "calc/T-2.9h/results.json")["variants"]["a_std"]["heat_kW"]
    factor = prior["catalog_factor"] * prior["fouling_factor"]
    oil_C, water_C = project["oil_inlet_C"], project["site_water_C"]
    delta_K = oil_C - water_C
    oil_L_min = water["oil_flow_range_L_min"][1]
    water_L_min = project["site_water_L_min"]
    filter_L_min = design["filter"]["flow_L_min"]
    assert oil_L_min == water_L_min and water["oil_water_flow_ratio"] == "1:1"
    # Worst temperature attribution for the top of the published rating range.
    rating_delta_K = water["rated_oil_inlet_C"] - min(water["rated_water_inlet_range_C"])
    clean_kW = water["range_heat_kcal_h"][1] * 4.1868 / 3600
    low_clean_kW = water["range_heat_kcal_h"][0] * 4.1868 / 3600
    dirty_a_kW = clean_kW * delta_K / rating_delta_K * factor

    spec = spec_from_file_location("t25b_cooler", ROOT / "calc/T-2.5b/cooler.py")
    t25b = module_from_spec(spec)
    spec.loader.exec_module(t25b)
    thermal = dict(oil_flow_L_min=oil_L_min, water_flow_L_min=water_L_min, oil_density_kg_m3=870,
                   water_density_kg_m3=996, water_cp_kJ_kg_K=4.18,
                   water_fouling_m2_K_W=prior["water_fouling_m2_K_W"],
                   oil_fouling_m2_K_W=prior["oil_fouling_m2_K_W"])
    sensitivity = {}
    for oil_cp in (1.8, 1.98, 2.2):
        models = t25b.dirty_conductance(thermal, water["area_m2"], clean_kW, rating_delta_K, oil_cp)
        sensitivity[str(oil_cp)] = {name: row["dirty_kW_K"] * delta_K for name, row in models.items()}
    dirty_b_kW = min(v for models in sensitivity.values() for v in models.values())
    dirty_kW = min(dirty_a_kW, dirty_b_kW)
    required_kW = project["task_minimum_dirty_kW"]
    plate = plate_rating(design["water_plate"], oil_C, water_C, factor, required_kW, prior)

    fittings = design["water_fittings"]
    water_valve_dp_bar = (plate["design_water_L_min"] / fittings["inlet_valve"]["Kv_L_min"]) ** 2
    water_strainer_dp_bar = (plate["design_water_L_min"] * 0.06 / fittings["strainer"]["Kv_m3_h"]) ** 2
    # Preserve the T-2.5b margin allocations for dirty filter, meter and lines.
    water_dp_budget = station["cooling"]["water_pressure"]
    water_available_dp_bar = water_dp_budget["interface_differential_min_bar"]
    plate.update(water_valve_dp_bar=water_valve_dp_bar, water_strainer_clean_dp_bar=water_strainer_dp_bar,
                 water_available_dp_design_bar=water_available_dp_bar,
                 water_exchanger_and_balancing_dp_remaining_bar=water_available_dp_bar - water_valve_dp_bar
                     - water_dp_budget["strainer_dirty_dp_limit_bar"]
                     - water_dp_budget["flowmeter_and_water_line_dp_budget_bar"])
    cp = design["circulation"]
    components = {row["consumer"]: row["installed_kW"] for row in breakdown}
    components.update(M1=sources["motor"]["esq"]["mechanical_kW"], PC=cp["motor_kW"])
    installed_kW = round(fsum(components.values()), 6)
    water_electrical_kW = fsum(v for k, v in components.items() if "вод" in k)
    pump_gross_L_min = cp["displacement_cm3_rev"] * cp["estimated_rpm"] / 1000
    pump_net_L_min = pump_gross_L_min * cp["estimated_eta_v"]
    dp_bar = cp["hot_branch_dp_budget_bar"]
    # Add prior common restrictions, local lines at the scaled flow, and a
    # 25% allowance on the exchanger Δp for the dirty hydraulic sensitivity.
    base_oil_pressure = station["cooling"]["historical_oil_pressure_t25c"]
    common_oil_dp_bar = base_oil_pressure["inherited_common_dp_budget_bar"]
    local_dp_bar = (base_oil_pressure["new_pipe_dp_bar"] + base_oil_pressure["new_fittings_dp_bar"]) * (oil_L_min / 180) ** 2
    hot_dirty_dp_screen_bar = common_oil_dp_bar + local_dp_bar + 1.25 * water["oil_dp_max_bar"]
    plate_oil_L_min = plate["design_oil_L_min"]
    plate_local_dp_bar = local_dp_bar * (plate_oil_L_min / oil_L_min) ** 2
    permissible_plate_dp_bar = dp_bar - common_oil_dp_bar - plate_local_dp_bar
    power_kW = pump_gross_L_min * dp_bar / 600 / cp["estimated_eta_m"]
    return dict(
        heat_cycle_kW=nominal_kW, dirty_required_kW=required_kW,
        previous_margin_screen_kW=1.25 * nominal_kW, performance_derating=factor,
        water=plate,
        water_shell_alternative=dict(model=water["name"], oil_L_min=oil_L_min, water_L_min=water_L_min,
                   oil_inlet_C=oil_C, water_inlet_C=water_C, rating_delta_bound_K=rating_delta_K,
                   rating_heat_range_kW=[low_clean_kW, clean_kW],
                   dirty_at_lower_rating_kW=low_clean_kW * delta_K / rating_delta_K * factor,
                   method_a_dirty_kW=dirty_a_kW, method_b_dirty_kW=dirty_b_kW,
                   dirty_kW=dirty_kW, water_rise_at_screen_K=dirty_kW / t25b.water_capacity(thermal),
                   oil_dp_catalogue_bound_bar=water["oil_dp_max_bar"],
                   water_dp_catalogue_bound_bar=water["water_dp_max_bar"], fan_kW=0,
                   dry_kg=water["dry_kg"], tema_sensitivity_kW=sensitivity,
                   screening_pass=dirty_kW >= required_kW, passport_point_confirmed=False,
                   dirty_oil_loop_dp_screen_bar=hot_dirty_dp_screen_bar),
        air=dict(model="Dongxu AH3818T-CA", dry_kg=air["dry_kg"], oil_L_min=air["oil_L_min"],
                 fan_kW=air["fan_kW"], dirty_kW=air["clean_kW_at_40K"] *
                 (oil_C - project["air_inlet_C"]) / 40 * factor,
                 installed_kW=round(installed_kW - water_electrical_kW + air["fan_kW"], 6),
                 dust_screen_validated=air["dust_screen_validated"]),
        circulation=dict(pump_net_screen_L_min=pump_net_L_min, pump_min_needed_L_min=plate_oil_L_min + filter_L_min,
                         permissible_plate_dirty_dp_bar=permissible_plate_dp_bar,
                         permissible_plate_clean_dp_bar=permissible_plate_dp_bar / 1.25, hot_dp_budget_bar=dp_bar,
                         shaft_at_dp_budget_kW=power_kW, target_shaft_with_15pct_kW=1.15 * power_kW,
                         installed_motor_kW=cp["motor_kW"], design_point_confirmed=False),
        filter=dict(oil_L_min=filter_L_min, beta3c_catalogue_option=design["filter"]["candidate_beta_catalogue"],
                    beta3c_assembly_confirmed=None, alarm_dp_bar=design["filter"]["alarm_dp_bar"],
                    alarm_hydraulic_loss_kW=filter_L_min * design["filter"]["alarm_dp_bar"] / 600,
                    pressure_left_for_bal_and_meter_bar=dp_bar - design["filter"]["alarm_dp_bar"],
                    flow_turnover_min=170 / 0.87 / filter_L_min,
                    oil_ISO_4406_target=[18, 16, 13], power_increment_kW=0),
        installed_components_kW=components, installed_kW=installed_kW,
        installed_for_2p2_circulation_kW=round(installed_kW - cp["motor_kW"] + 2.2, 6),
        installed_for_separate_pilot_3_kW=round(installed_kW + 3, 6))


if __name__ == "__main__":
    write_json(WORK / "heat.result.json", calculate(read(WORK / "sources.yaml")))
