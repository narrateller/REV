"""Generate candidate inputs and run the repository calculation gates."""

import copy
import json
import math
from pathlib import Path
import sys

import yaml


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from ops.gates import calc_gates
from ops.gates.cycle_model.qualification import CATALOG_CURVE
from ops.gates.cycle_model.drive import linear_value
from ops.gates.cycle_model.pump_set import PumpSection
from ops.gates.cycle_model.inputs import configure, cylinder_from, metering_areas_m2, FLOW


def load_yaml(relative_path):
    return yaml.safe_load((ROOT / relative_path).read_text(encoding="utf-8"))


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8", newline="\n")


def area_mm2(diameter_mm):
    return math.pi * diameter_mm**2 / 4


WINDOW_MM = 200
ROOF_MM = 90
APPROACH_MM = 5
EJECT_OVERTRAVEL_MM = 76
WORKING_STROKE_MM = APPROACH_MM + WINDOW_MM + ROOF_MM + EJECT_OVERTRAVEL_MM
INSTALLED_STROKE_MM = WORKING_STROKE_MM + 25
DOSE_KG = 0.83
NOMINAL_FORCE_N = 1_520_000
RELIEF_BAR = 315
BORE_MM = 265
ROD_MM = 180
ETA = .94

VARIANTS = {
    "A2-0": dict(frame="columns", pump_cm3_rev=180),
    "A2-1": dict(frame="welded", pump_cm3_rev=180),
    "A2-2": dict(frame="columns", pump_cm3_rev=125, high_pressure_cm3_rev=71),
    "A2-3": dict(frame="columns", pump_cm3_rev=125, high_pressure_cm3_rev=71, lp_L=9.2),
}


def catalog_section(section, cm3_rev, standby_override_kW=None):
    ratio = cm3_rev / 180
    zero_curve = [(pressure_bar, zero_kW) for pressure_bar, _, _, zero_kW in CATALOG_CURVE]
    loss_kW = ratio * (linear_value(section["standby_bar"], zero_curve)
                       if standby_override_kW is None else standby_override_kW)
    points = []
    for pressure_bar, flow_L_min, full_kW, _ in CATALOG_CURVE:
        # PumpSet's pressure term uses theoretical flow. Subtract the one
        # constant it adds back, not the catalogue's pressure-dependent loss.
        eta_hm = min(1., pressure_bar * 270 * ratio / (600 * (full_kW * ratio - loss_kW))) if pressure_bar else 1.
        points.append([pressure_bar, flow_L_min / 270, eta_hm])
    section.update(name=f"A4VSO{cm3_rev}-LR2D", displacement_cm3_rev=cm3_rev,
                   power_limit_kW=33.25, zero_stroke_loss_kW=loss_kW,
                   efficiency_maps=[{"points": points}])


def pump_catalog_check():
    section = {"standby_bar": 14, "control": "power", "max_pressure_bar": 350}
    catalog_section(section, 180)
    pump = PumpSection(section, 1500, 32.)
    rows = []
    for bar, q_catalog, p_catalog, p_zero in CATALOG_CURVE:
        q_model, p_model = pump.sample(bar, 1.)
        if bar in (50, 150, 300):
            rows.append(dict(pressure_bar=bar, catalog_flow_L_min=q_catalog, model_flow_L_min=q_model,
                             catalog_full_kW=p_catalog, model_full_kW=p_model, catalog_zero_kW=p_zero,
                             relative_error_pct=100 * (p_model / p_catalog - 1)))
    return rows


def compact_pilot(cfg, large_prefill):
    # X150 requires proven supply while the work header is unloaded. The
    # qualified gate accepts a tandem supply and fixes a 120 bar minimum.
    pilot = cfg["pilot"]
    zsf_L = .0594 if large_prefill else .0255
    command_volumes_L = dict(pre_down=.014, prefill=.014, regen=.018, press=.018,
                             unload=.018, gate_open=.012, eject=.028,
                             gate_close=.012, pre_up=.014, **{"return": .028})
    continuous_L_min_at_100_bar = .008  # lines, seals and the ZSF pilot assembly, engineering allowance
    # Upper limit in either state of SV08-30 (164 ml/min @ 207 bar);
    # budget ten valves continuously at that rate, without pressure credit.
    worst_L_min = 10 * .164 * 1.10
    rail_rate_L_min_at_100_bar = worst_L_min / (145 / 100 * 1.10)
    pilot.update(precharge_bar=105, low_bar=120, high_bar=145, gas_volume_L=5.55,
                 tandem_displacement_cm3_rev=[1.60, 3.34], max_load_bar=150,
                 standby_kW=.17, valve_shift_budget_L=sum(command_volumes_L.values()),
                 dfe1z_shift_budget_L=0., charge_headroom_L=.012, idle_charge_reserve_s=0.,
                 leak_L_min_at_100_bar=[["XP", rail_rate_L_min_at_100_bar]],
                 rail_connections={name: ["XP"] for name in pilot["rail_connections"]},
                 consumers=[dict(name="NG6 pilot and control chamber", command=command, volume_L=volume_L,
                                 source="T-1.9: allowance per command, excluding ZSF")
                            for command, volume_L in command_volumes_L.items()] +
                           [dict(name="XZV", command=command, volume_L=zsf_L,
                                 source="Bosch Rexroth RE 20478 (2020-12), p.15, Vst")
                            for command in ("gate_open", "eject", "return")],
                 continuous_leaks=[dict(name="XZV", leak_L_min_at_100_bar=continuous_L_min_at_100_bar,
                                        source="T-1.9: sealed pilot assembly leakage allowance")],
                 control_source="T-1.9: compact Polaris PLP10/10, independent unloading, SV08-30 pilots")
    cfg["rapid_pair"]["regen_pilot_shift_L"] = 0.


def make_params(name, spec, *, corrections=None, standby_override_kW=None):
    if corrections is None:
        corrections = {"D1", "D2", "D3", "return", "HP", "shoe"}
    params = load_yaml("calc/T-0.4d/params/params.pumponly_axial.yaml")
    work_accumulator_gas_L = spec.get("lp_L", 0)
    params["description"] = (
        f"T-1.9 {name}, неподвижная крыша, рабочий ГА {work_accumulator_gas_L:g} л газа"
    )
    params["main_cylinder"].update(bore_mm=BORE_MM, rod_mm=ROD_MM, stroke_mm=INSTALLED_STROKE_MM,
                                   working_range_mm=WORKING_STROKE_MM + 10, p_relief_bar=RELIEF_BAR,
                                   p_work_bar=10 * NOMINAL_FORCE_N / (area_mm2(BORE_MM) * ETA))
    params["chamber"].update(length_mm=APPROACH_MM + WINDOW_MM + ROOF_MM,
                             approach_stroke_mm=APPROACH_MM,
                             ejection_overtravel_mm=ROOF_MM + EJECT_OVERTRAVEL_MM)
    cfg = params["cycle_model"]
    # Ten mm of nominal-dose freeboard. Physical upper-dose capacity is retained.
    shoe_travel_mm = DOSE_KG / 90 * 1e9 / (150 * WINDOW_MM) - 60 + 10
    cfg["mechanics"].update(main_rod_mm=ROD_MM, feed_length_mm=WINDOW_MM, roof_mm=ROOF_MM,
                             shoe_travel_mm=shoe_travel_mm, cam_stroke_mm=0,
                             crosshead_mass_kg=350, main_cushion_mm=25)
    params["precompaction"]["cylinder"].update(bore_mm=90 if "shoe" in corrections else 100,
                                               rod_mm=55, stroke_mm=392)
    params["precompaction"]["stroke_mm"] = 392
    cfg["rapid_pair"].update(bore_mm=80, rod_mm=50)
    # Direct port block, with 15 mm equivalent unswept bore and 1 L of ports and lines.
    cfg["oil"]["cap_dead_L"] = area_mm2(BORE_MM) * 15 / 1e6 + 1.
    cfg["tank"].update(oil_L=65, gross_L=85)
    cfg["decompression"]["path"][2].update(d_mm=8.1, source="T-1.9: сменная шайба, оценка dp/dt")
    cfg["process"]["unload_s"] = .23
    pump = cfg["pump"]
    section = copy.deepcopy(pump["pump_set"][0])
    cm3_rev = spec["pump_cm3_rev"]
    section.update(name=f"A4VSO{cm3_rev}-LR2D", displacement_cm3_rev=cm3_rev, power_limit_kW=33.25)
    if "D1" in corrections:
        catalog_section(section, cm3_rev, standby_override_kW)
    else:
        section["efficiency_maps"] = [{"points": [
            [pressure_bar, flow_L_min / 270.,
             min(.96, pressure_bar * 270 / (600 * (full_kW - zero_kW))) if pressure_bar else .9]
            for pressure_bar, flow_L_min, full_kW, zero_kW in CATALOG_CURVE]}]
        section["zero_stroke_loss_kW"] = 8. * cm3_rev / 180
    pump["pump_set"] = [section]
    if spec.get("high_pressure_cm3_rev"):
        high_cm3_rev = spec["high_pressure_cm3_rev"] if "HP" in corrections else 40
        high = copy.deepcopy(section)
        if "D1" in corrections:
            catalog_section(high, high_cm3_rev, standby_override_kW)
        else:
            high.update(name=f"A4VSO{high_cm3_rev}-LR2D", displacement_cm3_rev=high_cm3_rev,
                        zero_stroke_loss_kW=1.5)
        section["unloader"] = dict(unload_bar=150, reload_bar=125,
                                   unload_delay_s=.070, reload_delay_s=.070)
        pump["pump_set"].insert(0, high)
    if "D2" in corrections:
        compact_pilot(cfg, "return" in corrections)
        # Leave enough torque to charge with both pilot sections even at
        # peak axial load. The faster shoe shortened the charge windows.
        pilot = cfg["pilot"]
        gross_L_min = sum(pilot["tandem_displacement_cm3_rev"]) * pilot["tandem_rpm"] / 1000
        pilot_load_kW = gross_L_min * pilot["max_load_bar"] / (600 * pilot["mech_efficiency"])
        incremental_kW = pilot_load_kW - pilot["standby_kW"]
        main_limit_kW = math.floor(10 * (pump["combined_shaft_limit_kW"] - incremental_kW
                                        - pilot["reserved_shaft_margin_kW"])) / 10
        pump["main_shaft_limit_kW"] = main_limit_kW
        for row in pump["pump_set"]:
            row["power_limit_kW"] = main_limit_kW
    if "return" in corrections:
        # NG125, application 2. Preserve the qualified 1600 L/min ceiling.
        # The reverse design point is a conservative upper bound on the
        # RE 20478 p.8 NG125 curve at 1600 L/min, pending assembly testing.
        cfg["valves"].update(zsf_curve_L_min_bar=[[0, .135], [1600, .30], [2600, .40]],
                             mf_rated_L_min=1600, mf_rated_drop_bar=.30)
    pump["line_limit_L_min"] = 265
    params["drive"]["pump_max_flow_L_min"] = 265
    if spec.get("lp_L"):
        cfg["lp"] = dict(shell_L=spec["lp_L"], precharge_bar=28, low_bar=38, high_bar=52,
                         delivery_L_min=180, exponent=1.4, charge_drop_bar=3,
                         routes=["pre_down", "pre_up"])

    main = cylinder_from(params["main_cylinder"])
    pre = cylinder_from(params["precompaction"]["cylinder"])
    gate = cylinder_from(params["drive"]["slide_gate_cylinder"])
    areas_m2 = metering_areas_m2(main, pre, gate, cfg["rapid_pair"])
    speed_m_s = dict(main=.24, cam=.15, pre=.65, gate=1., rapid_feed=.42, rapid_out=.42, rapid_back=.43)
    for axis, speed in speed_m_s.items():
        key = f"{axis}_metering_L_min"
        cfg["valves"][key] = FLOW * areas_m2[key] * speed
    cfg["valves"]["mc_reference_L_min"] = FLOW * areas_m2["mc_reference_L_min"] * .35

    model, _, _, _ = configure(params, 300)
    params["chamber"]["in_die_density_kg_m3"] = model.in_die_kg_m3
    return params


def run_gates(params, name):
    path = HERE / "params" / f"params.{name.lower()}.yaml"
    path.write_text(yaml.safe_dump(params, allow_unicode=True, sort_keys=False),
                    encoding="utf-8", newline="\n")
    output = ROOT / f"gates.t19.{name.lower()}.json"
    return_code = calc_gates.main([
        "--params", path.relative_to(ROOT).as_posix(),
        "--criteria", "ops/criteria/design_criteria.yaml",
        "--gates", "G-PFACE,G-DOSE,G-CYCLE", "--out", output.relative_to(ROOT).as_posix(),
    ])
    result = json.loads(output.read_text(encoding="utf-8"))
    return return_code, result


if __name__ == "__main__":
    names = sys.argv[1:] or VARIANTS
    for name in names:
        print(name, run_gates(make_params(name, VARIANTS[name]), name)[0], flush=True)

