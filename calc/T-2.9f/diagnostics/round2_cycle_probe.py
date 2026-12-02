"""Gate, numerical unload limit and independent-section pilot on trial inputs."""
from copy import deepcopy
from math import ceil, fsum, pi, sqrt
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from diagnostics.cycle_probe import adverse
from diagnostics.pilot_replay import pilot_replay
from diagnostics.probe import BASE, COVER_L
from pilot_close import closure_screen, opening_screen
from round2_cycle import CycleStudy, DIAG, read_yaml, run_cli, thin_row, write_json, write_params
from round2_transient import simulate
from cycle_model.decompression import series_conductance


def params_for(base, cap_L):
    params = deepcopy(base)
    cfg = params["cycle_model"]
    cfg["oil"]["cap_dead_L"] = cap_L
    cfg["tank"].update(oil_L=58.26, gross_L=83.26)
    rho = cfg["oil"]["density_kg_m3"]
    path = cfg["decompression"]["path"]
    path[0]["d_mm"] = 9.50
    path[1]["Q_max_L_min"] = 1100
    rated_L_min = 653.
    q_m3_s = rated_L_min / 60_000
    d1_area_m2 = pi * .038**2 / 4
    lp_area_m2 = pi * .2**2 / 4
    # Darcy at the 30 C design-flow point. At low flow a linear laminar
    # contribution is included by the numerical model.
    d1_drop_bar = .035 * 2 / .038 * rho / 2 * (q_m3_s / d1_area_m2)**2 / 1e5
    diffuser_drop_bar = (.035 * .05 / .2 + 1) * rho / 2 * (q_m3_s / lp_area_m2)**2 / 1e5
    cfg["decompression"]["path"] = [path[1], dict(kind="rated", Q_L_min=rated_L_min, dp_bar=d1_drop_bar),
                                      path[0], dict(kind="rated", Q_L_min=rated_L_min, dp_bar=diffuser_drop_bar)]
    return params


def lumped_time_with_front_ms(cfg, release, profile):
    """Retain the same static losses while removing the line's energy storage."""
    path = cfg["decompression"]["path"]
    rho = cfg["oil"]["density_kg_m3"]
    resistance = 1 / series_conductance(path, rho)**2
    md_resistance = 1 / series_conductance(path[:1], rho)**2
    points = 1024
    if profile == "linear_flow":
        opening_deficit_ms = 11 / 2
    else:
        def normalized_flow(index):
            fraction = index / points
            return sqrt(resistance / (resistance + md_resistance * (1 / fraction**2 - 1)))

        normalized_integral = (0.5 + fsum(normalized_flow(i) for i in range(1, points))) / points
        opening_deficit_ms = 11 * (1 - normalized_integral)
    return 1000 * release["t_to_eject_entry_s"] + opening_deficit_ms


def case(study, base, cap_L):
    params = params_for(base, cap_L)
    cfg = params["cycle_model"]
    initial = study.qualified(params)
    release = initial["details"]["decompression"]
    trial = dict(D1=[2., 38., 8.], diffuser=[.05, 200., 4.], temperature_C=30.,
                 dx_m=.025, cap_dead_L=cap_L, or8_mm=9.50, floor_abs_bar=.02,
                 outlet_gauge_bar=.20, open_ms=11., close_ms=175., fall_ms=11.)
    rows = [simulate(cfg, release, dict(trial, profile=profile))
            for profile in ("edge_area", "linear_flow")]
    lumped_ms = {profile: lumped_time_with_front_ms(cfg, release, profile)
                 for profile in ("edge_area", "linear_flow")}
    d1_effect_ms = {row["case"]["profile"]: row["targets_ms"]["entry"] - lumped_ms[row["case"]["profile"]]
                    for row in rows}
    time_s = max(max(row["targets_ms"].values()) for row in rows) / 1000
    process = cfg["process"]
    switch_s = process["valve_switch_s"]
    process["unload_s"] = max(process["unload_s"], ceil((time_s + switch_s) * 1000) / 1000)
    gate = study.qualified(params)
    closing_reserve = deepcopy(params)
    closing_reserve["cycle_model"]["process"]["unload_s"] = max(process["unload_s"],
                                                                 ceil((time_s + switch_s + .011) * 1000) / 1000)
    additional = thin_row(study.qualified(closing_reserve), closing_reserve)
    return params, gate, dict(thin_row(gate, params), t_entry_ms=time_s * 1000,
                              gate_t_entry_initial_ms=release["t_to_eject_entry_s"] * 1000,
                              t_guard_ms=max(row["targets_ms"]["guard"] for row in rows),
                              lumped_ms=lumped_ms, d1_effect_ms=d1_effect_ms,
                              independent_close_reserve=additional, moc=rows)


def main():
    base = read_yaml(BASE)
    study = CycleStudy()
    cases = {}

    def lookup(volume_L):
        if volume_L not in cases:
            cases[volume_L] = case(study, base, volume_L)
            row = cases[volume_L][2]
            print(volume_L, row["t_entry_ms"], row["unload_s"], row["cycle_s"], row["status"], flush=True)
        return cases[volume_L][2]

    lookup(COVER_L)
    lookup(5.5)
    lookup(6.16)
    lo, hi = 550, 616
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        row = lookup(mid / 100)
        if row["status"] == "PASS" and row["cycle_s"] <= 5.98 and row["rms_kW"] <= 30:
            lo = mid
        else:
            hi = mid
    budget_L = lo / 100 if lookup(lo / 100)["cycle_s"] <= 5.98 else None
    pilot, adv, zsf, checks = {}, {}, {}, {}
    prior = read_yaml("calc/T-2.9e/diagnostics/budget_t29e_b_TF_raised.yaml")
    for name, params in (("T-2.9c", base), ("T-2.9e_budget", prior)):
        adv[name] = adverse(study, params)
    src = read_yaml("calc/T-2.9c/sources.yaml")
    baseline_pilot = pilot_replay(base, study.qualified(base)["details"],
                                  dict(inherited=dict(independent_unloaders=False)), cycles=600)
    for name, volume in (("cover", COVER_L), ("budget", budget_L)):
        if volume is None:
            continue
        params, gate, _ = cases[volume]
        out = write_params("round2_trial_" + name, params)
        command, rc = run_cli(out, DIAG / ("gates.round2_trial_" + name + ".json"), allow_fail=True)
        checks[name] = dict(command=command, returncode=rc)
        adv[name] = adverse(study, params)
        args = params["cycle_model"], gate["details"], src["catalogs"]["zsf_2020"], src["engineering_screen"]
        zsf[name] = dict(opening=opening_screen(*args), closure=closure_screen(*args))
        pilot[name] = pilot_replay(params, gate["details"], dict(inherited={"independent_unloaders": False},
                                                               sections=dict(independent_unloaders=True)), cycles=600)
        print("pilot", name, [(r["min_bar"], r["max_rms_kW"]) for r in pilot[name]["sections"]], flush=True)
    write_json(DIAG / "round2_cycle_pilot.json", dict(budget_L=budget_L, volume={str(k): row for k, (_, _, row) in cases.items()},
                                                     pilot=pilot, baseline_pilot=baseline_pilot, adverse=adv, zsf=zsf, gate_runs=checks))


if __name__ == "__main__":
    main()

