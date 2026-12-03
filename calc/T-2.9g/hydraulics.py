"""Gate inputs and transient scenarios for the D-GK-35 circuit."""
from copy import deepcopy
from math import ceil, pi
from pathlib import Path

from round2_cycle import read_yaml
from round2_transient import simulate

HERE = Path(__file__).resolve().parent
SOURCES = read_yaml(HERE / "sources.yaml")
GEOM = SOURCES["geometry"]
ASSUMPTIONS = SOURCES["assumptions"]
REFS = SOURCES["references"]
FRONTS = ("edge_area", "linear_flow")
COVER_L = read_yaml(REFS["cover_volume"])["cycle_model"]["oil"]["cap_dead_L"]


def cup_exit_area_m2(g):
    outlet_OD_mm = g["diffuser_ID_mm"] + 2 * g["diffuser_wall_mm"]
    radial_area_mm2 = pi/4 * (g["cup_inside_diameter_mm"]**2 - outlet_OD_mm**2)
    gap_mm = g["cup_retained_depth_mm"] - g["diffuser_min_head_mm"]
    turning_area_mm2 = pi * g["diffuser_ID_mm"] * gap_mm
    return min(radial_area_mm2, turning_area_mm2) / 1e6


def params_for(study, base, cap_dead_L):
    params = deepcopy(base)
    cfg = params["cycle_model"]
    cfg["oil"]["cap_dead_L"] = cap_dead_L
    cfg["tank"].update(oil_L=58.26, gross_L=83.26)
    rate_L_min = ASSUMPTIONS["design_inflow_L_min"]
    rho = cfg["oil"]["density_kg_m3"]

    def loss(bore_mm, length_m, k):
        diameter_m = bore_mm / 1000
        velocity_m_s = (rate_L_min / 60000) / (pi * diameter_m**2 / 4)
        return dict(kind="rated", Q_L_min=rate_L_min,
                    dp_bar=(k + .035 * length_m / diameter_m) * rho * velocity_m_s**2 / 2e5)

    dec = cfg["decompression"]
    orifice, md, _ = dec["path"]
    orifice["d_mm"] = ASSUMPTIONS["OR8_min_mm"]
    md["Q_max_L_min"] = 1100
    dec["path"] = [md, loss(GEOM["D1_ID_mm"], GEOM["D1_length_m"], 0), orifice,
                   loss(GEOM["diffuser_ID_mm"], GEOM["diffuser_length_m"], 1)]
    # Capture the project cup outlet turn in the same rated loss as DFBD.
    dec["path"][-1]["dp_bar"] += GEOM["cup_exit_K_max"] * rho / 2e5 * (
        rate_L_min / 60000 / cup_exit_area_m2(GEOM))**2
    gate = study.qualified(params)
    release = gate["details"]["decompression"]
    duration_s = release["physical_min_unload_s"] + ASSUMPTIONS["MD_open_ms"] / 2000
    process = cfg["process"]
    process["unload_s"] = max(process["unload_s"], ceil(duration_s * 1000) / 1000)
    return params, study.qualified(params)


def model_case(sources=SOURCES, **changes):
    geom, assumptions = sources["geometry"], sources["assumptions"]
    return dict(
        D1=[geom["D1_length_m"], geom["D1_ID_mm"], geom["D1_equivalent_wall_mm"]],
        diffuser=[geom["diffuser_length_m"], geom["diffuser_ID_mm"], geom["diffuser_wall_mm"]],
        temperature_C=30, dx_m=.025, floor_abs_bar=.02, outlet_gauge_bar=0.,
        or8_mm=assumptions["OR8_max_mm"], open_ms=assumptions["MD_open_ms"],
        close_ms=175., fall_ms=assumptions["normal_close_ms"], profile=FRONTS[0],
        scenario="opening_and_normal_close",
        outlet_area_m2=cup_exit_area_m2(geom), outlet_K=geom["cup_exit_K_max"],
    ) | changes


def solve_scenarios(cfg, release, storage, sources=SOURCES, *, mutation=False, dx_m=.0125):
    geom, assumptions = sources["geometry"], sources["assumptions"]
    rho = cfg["oil"]["density_kg_m3"]
    head_low_m = geom["diffuser_min_head_mm"] / 1000
    head_high_m = head_low_m + storage["oil_foam_and_internals_envelope_mm"] / 1000
    low_bar = rho * 9.81 * head_low_m / 1e5 - assumptions["breather_max_gauge_bar"]
    high_bar = assumptions["breather_max_gauge_bar"] + rho * 9.81 * head_high_m / 1e5
    screening_cases = [(t, front, floor, back) for t in (30, 55) for front in FRONTS
                       for floor in (.02, .30) for back in (low_bar, high_bar)]
    cases = []
    process = cfg['process']
    end_unload_ms = (process['unload_s'] - process['valve_switch_s']) * 1000
    if mutation:
        screening_cases = [(55, "edge_area", .02, .2)]
    losses = (0.,) if mutation else (0., geom["cup_exit_K_max"])
    for (temp, front, floor, back), exit_K in ((row, k) for row in screening_cases for k in losses):
        kwargs = dict(temperature_C=temp, profile=front, floor_abs_bar=floor, outlet_gauge_bar=back,
                      outlet_K=exit_K, dx_m=dx_m)
        if mutation:
            pipe = sources["no_BD_line"]
            kwargs.update(diffuser=[pipe["length_m"], pipe["ID_mm"], pipe["wall_mm"]],
                          outlet_gauge_bar=.2, dx_m=.0625)
        case = model_case(sources, close_ms=end_unload_ms, **kwargs)
        nominal = simulate(cfg, release, case)
        cases.append(nominal)
        for scenario, at_ms in (
            ("loss_on_peak", nominal["t_Q_OR8_peak_ms"]),
            ("loss_on_MD_peak", nominal["t_Q_MD_peak_ms"]),
            ("loss_at_end", end_unload_ms),
        ):
            cases.append(simulate(cfg, release, case | dict(scenario=scenario, close_ms=at_ms,
                                  fall_ms=assumptions["power_loss_close_ms"])))
    return cases


def timing_cases(cfg, release):
    return [simulate(cfg, release, model_case(
        profile=front, temperature_C=temp, or8_mm=ASSUMPTIONS["OR8_min_mm"], dx_m=dx_m,
        outlet_gauge_bar=ASSUMPTIONS["inherited_gate_backpressure_bar"]))
            for front in FRONTS for temp in (30, 55) for dx_m in (.025, .00625)]
