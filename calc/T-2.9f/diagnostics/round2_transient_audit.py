"""Audit the tank-mounted OR8 candidate over D1 lengths, tolerances and fault timing."""
from concurrent.futures import ProcessPoolExecutor
from itertools import product
from math import ceil, pi, sqrt
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from diagnostics.probe import BASE, COVER_L
from diagnostics.round2_cycle_probe import params_for
from diagnostics.trf_model import quadratic_flow
from round2_cycle import CycleStudy, DIAG, read_yaml, write_json
from round2_transient import BAR, simulate

LENGTHS_M = (.5, 1., 2.)
DIFFUSER = (.05, 200., 4.)
D1_NOMINAL_MM = (38., 8.)
D1_MAX_BORE_MM = (39.6, 7.2)
BACKPRESSURE_BAR = .02
TEMPERATURES_C = (30, 55)
PROFILES = ("edge_area", "linear_flow")
FLOORS_ABS_BAR = (.02, .30)
OPEN_MS = CLOSE_MS = 11.
CAPS_L = (COVER_L, 5.89)
LIMITS = dict(LP_peak_bar=4.65, LP_floor_abs_bar=.3, D1_peak_bar=315., Q_MD_L_min=1100.,
              dp_dt_bar_ms=4.4)


def check(row):
    d1, lp = row["D1"], row["LP"]
    return {
        "P1": lp["peak_bar"] <= LIMITS["LP_peak_bar"],
        "P3_LP": lp["min_abs_bar"] >= LIMITS["LP_floor_abs_bar"] - 1e-12
        or (lp["collapse_peak_bar"] is not None and lp["collapse_peak_bar"] <= LIMITS["LP_peak_bar"]
            and lp["cavity_at_end_mL"] <= 1e-3),
        "R2_D1": d1["peak_bar"] <= LIMITS["D1_peak_bar"]
        and (d1["cavity_max_mL"] == 0
             or (d1["collapse_peak_bar"] is not None and d1["collapse_peak_bar"] <= LIMITS["D1_peak_bar"]
                 and d1["cavity_at_end_mL"] <= 1e-3)),
        "MD_flow": row["Q_MD_peak_L_min"] <= LIMITS["Q_MD_L_min"],
        "D_GK_33": row["dp_dt_bar_ms"] <= LIMITS["dp_dt_bar_ms"],
    }


def scenario(job):
    cfg, release, case, close_ms, first_only = job
    normal = simulate(cfg, release, dict(case, scenario="normal", close_ms=close_ms, fall_ms=CLOSE_MS))
    rows = [normal]
    if not first_only:
        for label, when, closure_ms in (
            ("loss_at_MD_peak", normal["t_Q_MD_peak_ms"] + normal["step_us"] / 1000, 0.),
            ("loss_at_OR8_peak", normal["t_Q_OR8_peak_ms"] + normal["step_us"] / 1000, 0.),
            ("loss_at_unload_end", close_ms, 0.),
            ("loss_at_MD_peak_11ms", normal["t_Q_MD_peak_ms"] + normal["step_us"] / 1000, CLOSE_MS),
        ):
            rows.append(simulate(cfg, release, dict(case, scenario=label, close_ms=when, fall_ms=closure_ms)))
    for row in rows:
        row["checks"] = check(row)
    return rows


def geometry_case(cap_L, length_m, tube_mm, temperature_C, profile, floor, dx_m, open_ms=OPEN_MS):
    return dict(cap_dead_L=cap_L, D1=(length_m, *tube_mm), diffuser=DIFFUSER, dx_m=dx_m,
                temperature_C=temperature_C, profile=profile, floor_abs_bar=floor,
                outlet_gauge_bar=BACKPRESSURE_BAR, or8_mm=9.52, open_ms=open_ms)


def early_front_bound(cfg, release, length_m=2.):
    """Inviscid incoming characteristic before any downstream reflection."""
    rho = cfg["oil"]["density_kg_m3"]
    a_max_m_s = sqrt(cfg["oil"]["bulk_modulus_Pa"] / rho)
    min_area_m2 = (653. / 60_000) / 10.
    Z_max = rho * a_max_m_s / min_area_m2
    md = cfg["decompression"]["path"][0]
    R_full = md["dp_bar"] * BAR / (md["Q_L_min"] / 60_000)**2
    compliance_m3_Pa = release["compliance_mL_bar"] / 1e11
    limit_m3_s = LIMITS["dp_dt_bar_ms"] * 1e8 * compliance_m3_Pa
    reflection_ms = 2000 * length_m / a_max_m_s
    rows = []
    for t_ms in (1., 2., 3.):
        assert t_ms < reflection_ms
        upstream_bar = release["p_start_bar"] - LIMITS["dp_dt_bar_ms"] * t_ms
        head_Pa = (upstream_bar - BACKPRESSURE_BAR) * BAR
        q_m3_s = quadratic_flow(head_Pa, Z_max, R_full * (OPEN_MS / t_ms)**2)
        r_required = (head_Pa - Z_max * limit_m3_s) / limit_m3_s**2
        rows.append(dict(time_ms=t_ms, chamber_lower_bar=upstream_bar, Q_MD_lower_L_min=q_m3_s * 60_000,
                         illustrates_limit_conflict=q_m3_s > limit_m3_s,
                         necessary_open_ms=t_ms * sqrt(max(0., r_required) / R_full)))
    return dict(assumed_max_dp_dt_bar_ms=LIMITS["dp_dt_bar_ms"], max_Q_MD_L_min=limit_m3_s * 60_000,
                first_return_earliest_ms=reflection_ms, smallest_bore_mm=2000 * sqrt(min_area_m2 / pi),
                constraints=rows)


def main():
    study = CycleStudy()
    base = read_yaml(BASE)
    runs = {cap_L: params_for(base, cap_L) for cap_L in CAPS_L}
    releases = {cap_L: study.qualified(params)["details"]["decompression"] for cap_L, params in runs.items()}
    models = {cap_L: p["cycle_model"] for cap_L, p in runs.items()}
    # Timing envelopes rounded to the gate allowance after the numerical run.
    close_ms = {COVER_L: 130., CAPS_L[1]: 141.}
    jobs = []
    for cap_L, length_m, temperature_C, profile, floor in product(
            CAPS_L, LENGTHS_M, TEMPERATURES_C, PROFILES, FLOORS_ABS_BAR):
        case = geometry_case(cap_L, length_m, D1_NOMINAL_MM, temperature_C, profile, floor, .025)
        jobs.append((models[cap_L], releases[cap_L], case, close_ms[cap_L], False))
    for cap_L, tube_mm, temperature_C, profile, dx_m in product(
            CAPS_L, (D1_NOMINAL_MM, D1_MAX_BORE_MM), TEMPERATURES_C, PROFILES, (.0125, .00625)):
        case = geometry_case(cap_L, 2., tube_mm, temperature_C, profile, .02, dx_m)
        jobs.append((models[cap_L], releases[cap_L], case, close_ms[cap_L], False))

    matrix = []
    with ProcessPoolExecutor(max_workers=3) as executor:
        for i, rows in enumerate(executor.map(scenario, jobs), 1):
            matrix.extend(rows)
            if i % 8 == 0:
                print(f"Transient audit {i}/{len(jobs)}", flush=True)
    bound = early_front_bound(models[COVER_L], releases[COVER_L])
    write_json(DIAG / "round2_transient_audit.json", dict(limits=LIMITS, incoming_front=bound, scenarios=matrix))
    for cap_L in CAPS_L:
        tests = [row for row in matrix if row["case"]["cap_dead_L"] == cap_L]
        print(cap_L, len(tests), "P_LP", max(row["LP"]["peak_bar"] for row in tests),
              "P_D1", max(row["D1"]["peak_bar"] for row in tests),
              "Q_MD", max(row["Q_MD_peak_L_min"] for row in tests), flush=True)


if __name__ == "__main__":
    main()
