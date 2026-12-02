"""Reproduce the gate and pilot calculations on stalled-release inputs."""

from copy import deepcopy
from math import ceil
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from round2_cycle import CycleStudy, ROOT, read_yaml, write_json, write_params, thin_row, run_cli
from diagnostics.pilot_replay import pilot_replay
from cycle_checks import pilot_power_replay
from pilot_close import closure_screen, opening_screen
from diagnostics.probe import BASE, COVER_L, make_params
from diagnostics.trf_model import simulate


def get_decompression(study, params):
    gate = study.qualified(params)
    return gate, gate["details"]["decompression"]


def sweep(study, base, ramp_ms, bore_mm, length_m, volume_L, close_reserve_ms=0.):
    params = make_params(base, volume_L)
    _, release = get_decompression(study, params)
    model = params["cycle_model"]
    flow_time_ms = []
    guard_time_ms = []
    for temperature_C in (30, 55):
        for front in ("edge_area", "linear_flow"):
            row = simulate(model, release, dict(
                ID_mm=bore_mm, length_m=length_m, opening_ms=ramp_ms,
                front=front, temperature_C=temperature_C, diameter_mm=9.50,
                cavity_pressure_abs_bar=.02, cells=16,
                closing_ms=11., close_at_ms=235.))
            flow_time_ms.append(row["downstroke_ms"]["entry"])
            guard_time_ms.append(row["downstroke_ms"]["guard"])
    process = model["process"]
    process["unload_s"] = max(process["unload_s"], ceil(
        process["valve_switch_s"] * 1000 + max(*flow_time_ms, *guard_time_ms) + close_reserve_ms) / 1000)
    gate = study.qualified(params)
    return dict(thin_row(gate, params), t_entry_ms=max(flow_time_ms), opening_ms=ramp_ms,
                t_guard_ms=max(guard_time_ms), bore_mm=bore_mm, length_m=length_m), params, gate


def phases(gate):
    detail = gate["details"]
    motion = {key: row["end_s"] - row["start_s"] for key, row in detail["phases"].items()}
    staged = {key: bounds[1] - bounds[0] for key, bounds in detail["stages"].items()}
    return {
        **{key: motion[key] for key in ("prefill", "regen", "press", "gate_open", "eject", "return")},
        **{key: staged[key] for key in ("hold", "unload", "feed")},
        "cycle_s": gate["value"],
    }


def adverse(study, inputs):
    params = deepcopy(inputs)
    model = params["cycle_model"]
    operating = read_yaml("calc/T-2.6/sources.yaml")["round2"]
    model["process"]["valve_switch_s"] = max(operating["adverse"]["valve_s"])
    model["process"]["unload_s"] = max(model["process"]["unload_s"], operating["adverse"]["unload_s"])
    model["pump"]["regulator_fraction"] = operating["adverse"]["regulator_fraction"]
    model["pump"]["motor_rpm"] = min(operating["adverse"]["rpm"])
    model["oil"]["temperature_C"] = operating["oil"]["hot_C"]
    gate = study.qualified(params)
    return {"result": thin_row(gate, params), "phases_s": phases(gate),
            "release": gate["details"]["decompression"], "stages": gate["details"]["stages"]}


def main():
    base = read_yaml(BASE)
    study = CycleStudy()
    out = ROOT / "calc/T-2.9f/diagnostics"
    logged = {}
    cases = {
        "cover_DN125_2m_82ms": (82., 125, 2., COVER_L),
        "cover_DN125_2m_85ms": (85., 125, 2., COVER_L),
        "cover_DN125_2m_90ms": (90., 125, 2., COVER_L),
        "cover_DN100_2m_125ms": (125., 100, 2., COVER_L),
        "cover_DN100_0p5m_32ms": (32., 100, .5, COVER_L),
        "cover_DN125_0p5m_22ms": (22., 125, .5, COVER_L),
        "5p50_DN125_2m_82ms": (82., 125, 2., 5.5),
        "5p50_DN100_0p5m_32ms": (32., 100, .5, 5.5),
        "5p50_DN125_0p5m_22ms": (22., 125, .5, 5.5),
    }
    for volume_L in (3.99, 4., 4.01, 4.02, 4.1, 4.5, 5.0, 6.163):
        cases[f"{volume_L:g}_DN125_2m_82ms"] = (82., 125, 2., volume_L)
    data = {}
    for name, (ramp_ms, bore_mm, length_m, volume_L) in cases.items():
        row, params, gate = sweep(study, base, ramp_ms, bore_mm, length_m, volume_L)
        data[name] = (params, gate)
        logged[name] = row
        print(name, row["cycle_s"], row["unload_s"], row["rms_kW"], row["status"], flush=True)
    logged["cover_DN125_2m_82ms_with_close_reserve"] = sweep(study, base, 82., 125, 2., COVER_L, 11.)[0]
    write_json(out / "cycle_scan.json", logged)
    for label in ("cover_DN125_2m_82ms", "5p50_DN125_2m_82ms", "cover_DN125_0p5m_22ms", "5p50_DN125_0p5m_22ms", "4.01_DN125_2m_82ms"):
        path = write_params(label, data[label][0])
        run_cli(path, out / ("gates." + label + ".json"), allow_fail=True)

    variants = {
        "inherited": {},
        "precharge_107bar": {"precharge_bar": 107.},
        "HYDAC_20L": {"gas_volume_L": 18.4},
        "PXA_second_PGP511_0040": {"tandem_displacement_cm3_rev": [4, 4]},
        "PX_PGP511_0080": {"tandem_displacement_cm3_rev": [8, 8]},
        "retain_eligible_stage": {"independent_unloaders": True},
        "retain_eligible_stage_75ms": {"independent_unloaders": True, "reservation_window_s": .075},
        "charge_windows_75ms": {"reservation_window_s": .075},
        "charge_windows_150ms": {"reservation_window_s": .15},
        "charge_windows_200ms": {"reservation_window_s": .20},
        "charge_windows_250ms": {"reservation_window_s": .25},
    }
    source = read_yaml("calc/T-2.9e/diagnostics/budget_t29e_b_TF_raised.yaml")
    history = {"t29c": (base, study.qualified(base)), "t29e_budget": (source, study.qualified(source))}
    new = {name: data[name] for name in ("cover_DN125_2m_82ms", "4.01_DN125_2m_82ms",
                                         "cover_DN125_0p5m_22ms", "5p50_DN125_0p5m_22ms")}
    fast = make_params(base, COVER_L)
    pilot_cases = history | {"t29e_cover_TF58": (fast, study.qualified(fast))} | new
    adverse_cases = {name: adverse(study, params) for name, (params, _) in (history | new).items()}
    write_json(out / "adverse.json", adverse_cases)

    comparisons = {}
    pilot_cases_done = {}
    zsf_cases = {}
    zsf = read_yaml("calc/T-2.9c/sources.yaml")
    for name, (params, gate) in pilot_cases.items():
        print("Pilot", name, flush=True)
        trial = pilot_replay(params, gate["details"], variants)
        pilot_cases_done[name] = trial
        if name in {"t29c", "t29e_cover_TF58", "t29e_budget"}:
            engineering = zsf["engineering_screen"]
            previous = pilot_power_replay(
                params, gate["details"], zsf["catalogs"]["zsf_2020"]["pilot_volume_cm3"]
                + engineering["opening_extra_volume_cm3"], engineering["extra_pilot_leak_L_min_at_100_bar"])
            new_worst_rms = max(row["max_rms_kW"] for row in trial["inherited"])
            assert abs(previous["rms_kW"] - new_worst_rms) < 1e-8
            comparisons[name] = previous
        for k, rows in trial.items():
            print(k, [(row["dt_s"], row["min_bar"], round(row["max_rms_kW"], 4),
                       round(row["late_inventory_trend_L_cycle"], 5)) for row in rows], flush=True)
        if name in {"t29c", "cover_DN125_2m_82ms", "4.01_DN125_2m_82ms", "5p50_DN125_0p5m_22ms"}:
            opts = (params["cycle_model"], gate["details"], zsf["catalogs"]["zsf_2020"],
                    zsf["engineering_screen"])
            zsf_cases[name] = {"opening": opening_screen(*opts), "closure": closure_screen(*opts)}
    write_json(out / "legacy_pilot_comparison.json", comparisons)
    write_json(out / "pilot_replay.json", pilot_cases_done)
    write_json(out / "zsf.json", zsf_cases)


if __name__ == "__main__":
    main()
