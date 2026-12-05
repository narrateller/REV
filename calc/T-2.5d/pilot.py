"""Summarize the T-0.4c periodic replay, drive, and decompression windows."""

from math import fsum, tau

from cycle import OUTPUT, WORK, read, read_json, write_json


def calculate(sources, density_kg_m3):
    suffix = "" if density_kg_m3 == 90 else ".160"
    gates = {row["id"]: row for row in read_json(OUTPUT / f"gates.t25d.a110{suffix}.json")["gates"]}
    details = gates["G-CYCLE"]["details"]
    model = read(WORK / "params" / f"params.a110{suffix}.yaml")["cycle_model"]
    cfg = model["pilot"]
    rpm = model["pump"]["motor_rpm"]
    assert rpm == cfg["tandem_rpm"]
    assert model["process"]["bulk_density_kg_m3"] == density_kg_m3
    gross_L_min = [disp * rpm / 1000 for disp in cfg["tandem_displacement_cm3_rev"]]
    actual_L_min = [value * cfg["vol_efficiency"] for value in gross_L_min]
    section_load_kW = [q * cfg["max_load_bar"] / (600 * cfg["mech_efficiency"]) for q in gross_L_min]
    charge_kW = fsum(section_load_kW)
    source = details if density_kg_m3 == details["feed_overlap_cycle_governing_bulk_kg_m3"] else read_json(WORK / "pilot.160.json")
    if source is not details:
        assert source["bulk_density_kg_m3"] == density_kg_m3
        case = next(row for row in details["feed_overlap_by_density"] if row["bulk_density_kg_m3"] == density_kg_m3)
        assert abs(source["cycle_s"] - case["cycle_s"]) < 1e-8
        replay = source["replay"]
    else:
        replay = details["pilot_x150_replay"]
    hp, lp = source["decompression_hp"], source["decompression_lp"]
    precharge_abs_bar = cfg["precharge_bar"] + 1
    gas_L = cfg["gas_volume_L"]
    n = cfg["polytropic_exponent"]

    def remaining_gas_L(bar):
        return gas_L * (precharge_abs_bar / (bar + 1))**(1 / n)

    alternative_motor_required_kW = 3.0  # next IEC rating above the 2.35 kW combined duty
    return dict(
        density_kg_m3=density_kg_m3, topology=sources["round_2"]["through_drive"]["candidate_code"],
        displacement_cm3_rev=cfg["tandem_displacement_cm3_rev"], shaft_rpm=rpm,
        gross_L_min=gross_L_min, model_net_L_min=actual_L_min, section_load_kW=section_load_kW,
        charge_both_shaft_kW=charge_kW, charge_both_torque_Nm=charge_kW * 60_000 / (tau * rpm),
        separate_pilot_motor_screen_kW=alternative_motor_required_kW,
        installed_with_separate_pilot_screen_kW=details["installed_kW"] + alternative_motor_required_kW,
        charge_response_margin_kW=cfg["reserved_shaft_margin_kW"],
        reserve_window_s=cfg["reservation_window_s"], unloader_response_s=cfg["valve_response_s"],
        charge_window_both_L=fsum(actual_L_min) * (cfg["reservation_window_s"] - cfg["valve_response_s"]) / 60,
        oil_window_120_145_L=remaining_gas_L(cfg["low_bar"]) - remaining_gas_L(cfg["high_bar"]),
        X150_bar=replay["X150_min_bar"], lower_limit_bar=replay["minimum_bar"],
        replay=replay, high_pressure=hp, low_pressure=lp,
        calculation_passed=replay["passed"] and hp["dp_dt_pass"] and hp["flow_pass"] and lp["passed"],
        hardware_confirmed=False,
        limitation="Каталожный K01. Нужен мост SAE A/9T → SAE AA, согласованное вращение и паспорт тандема.")


if __name__ == "__main__":
    sources = read(WORK / "sources.yaml")
    write_json(WORK / "pilot.result.json", {str(density): calculate(sources, density) for density in (90, 160)})
