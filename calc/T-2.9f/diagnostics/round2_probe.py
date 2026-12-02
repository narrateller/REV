"""Screen the relocated OR8 topology. Run from the worktree with Python 3.13."""
from concurrent.futures import ProcessPoolExecutor
from itertools import product
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from diagnostics.probe import BASE, COVER_L, make_params
from round2_cycle import CycleStudy, DIAG, read_yaml, write_json
from round2_transient import simulate


def task(job):
    cfg, release, case = job
    return simulate(cfg, release, case)


def baseline(cfg, release, *, length_m, temperature_C, profile, dx_m, cap_dead_L, or8_mm, floor_abs_bar, back_bar):
    common = dict(D1=[length_m, 38., 8.], diffuser=[.2, 100., 4.], temperature_C=temperature_C,
                  profile=profile, dx_m=dx_m, cap_dead_L=cap_dead_L, or8_mm=or8_mm,
                  floor_abs_bar=floor_abs_bar, outlet_gauge_bar=back_bar, open_ms=11.)
    row = simulate(cfg, release, dict(common, scenario="normal", close_ms=160., fall_ms=11.))
    return row, common


def scenario(job):
    cfg, release, spec = job
    row, common = baseline(cfg, release, **spec)
    close_at_ms = row["targets_ms"]["entry"]
    peak_ms = max(row["t_Q_MD_peak_ms"], row["t_Q_OR8_peak_ms"])
    return [row, *(simulate(cfg, release, dict(common, scenario=label, close_ms=close_ms, fall_ms=0.))
                    for label, close_ms in (("loss_at_MD_peak", row["t_Q_MD_peak_ms"]),
                                            ("loss_at_OR8_peak", peak_ms), ("loss_at_entry", close_at_ms)))]


def main():
    compact = "--compact" in sys.argv
    base = read_yaml(BASE)
    study = CycleStudy()
    cfgs = {cap_dead_L: make_params(base, cap_dead_L) for cap_dead_L in (COVER_L, 5.5, 6.16)}
    releases = {v: study.qualified(p)["details"]["decompression"] for v, p in cfgs.items()}
    if compact:
        combinations = product((2.,), (30, 55), ("edge_area", "linear_flow"), (.05, .025),
                               (COVER_L,), (9.52,), (.02,), (.02,))
    else:
        combinations = product((.5, 1., 2.), (30, 55), ("edge_area", "linear_flow"), (.05, .025),
                               (COVER_L, 6.16), (9.52,), (.02, .3), (.02,))
    keys = ("length_m", "temperature_C", "profile", "dx_m", "cap_dead_L", "or8_mm", "floor_abs_bar", "back_bar")
    jobs = [(cfgs[item[4]]["cycle_model"], releases[item[4]], dict(zip(keys, item))) for item in combinations]
    with ProcessPoolExecutor(max_workers=3) as executor:
        data = [row for group in executor.map(scenario, jobs) for row in group]
    write_json(DIAG / ("round2_moc_compact.json" if compact else "round2_moc.json"), data)
    print("scenarios", len(data))
    for label in ("normal", "loss_at_MD_peak", "loss_at_OR8_peak", "loss_at_entry"):
        rows = [row for row in data if row["case"]["scenario"] == label]
        high = max(rows, key=lambda row: row["D1"]["peak_bar"])
        low = max(rows, key=lambda row: row["LP"]["peak_bar"])
        print(label, "D1", high["D1"], high["case"], "LP", low["LP"], low["case"], flush=True)


if __name__ == "__main__":
    main()

