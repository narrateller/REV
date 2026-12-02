"""Sensitivity of the relocated OR8 geometry and the 11-ms MD model."""
from concurrent.futures import ProcessPoolExecutor
from itertools import product
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from diagnostics.probe import BASE, COVER_L, make_params
from round2_cycle import CycleStudy, DIAG, read_yaml, write_json
from round2_transient import simulate


def test(job):
    cfg, release, (length_m, bore_mm, wall_mm), (diff_m, diff_mm), profile, temperature_C, floor, dx_m, back, d = job
    common = dict(D1=[length_m, bore_mm, wall_mm], diffuser=[diff_m, diff_mm, 4.],
                  profile=profile, temperature_C=temperature_C, cap_dead_L=cfg["oil"]["cap_dead_L"],
                  floor_abs_bar=floor, dx_m=dx_m, outlet_gauge_bar=back, or8_mm=d, open_ms=11.)
    begin = simulate(cfg, release, dict(common, scenario="opening_and_normal_close", close_ms=155., fall_ms=11.))
    if "entry" not in begin["targets_ms"]:
        raise ValueError(begin)
    fail = []
    for label, close_ms in (("loss_MD_peak", begin["t_Q_MD_peak_ms"]),
                            ("loss_OR8_peak", begin["t_Q_OR8_peak_ms"]),
                            ("loss_entry", begin["targets_ms"]["entry"])):
        fail.append(simulate(cfg, release, dict(common, scenario=label, close_ms=close_ms, fall_ms=0.)))
    return [begin, *fail]


def main():
    mode = sys.argv[1]
    base = read_yaml(BASE)
    study = CycleStudy()
    if mode == "geometry":
        dims = (.5, 1., 2.), (38.,), ((.2, 100.), (.05, 100.), (.05, 150.), (.05, 200.))
        thermal, floor, grids, caps, back, d = (55,), (.02,), (.025,), (COVER_L,), (.02,), (9.52,)
    elif mode == "confirm":
        dims = (2.,), (38., 39.6), ((.05, 200.),)
        thermal, floor, grids, caps, back, d = (30, 55), (.02, .3), (.025, .0125), (COVER_L, 5.5), (.02,), (9.52,)
    elif mode == "diameter":
        dims = (2.,), (38., 42., 48.), ((.025, 200.),)
        thermal, floor, grids, caps, back, d = (55,), (.02,), (.025,), (COVER_L, 5.5), (.02,), (9.52,)
    elif mode == "timing":
        dims = (2.,), (38., 39.6), ((.05, 200.),)
        thermal, floor, grids, caps, back, d = (30, 55), (.02,), (.025,), (COVER_L, 5.5, 6.16), (.20,), (9.50,)
    else:
        raise ValueError(mode)
    mappings = {}
    for cap in caps:
        params = make_params(base, cap)
        mappings[cap] = params["cycle_model"], study.qualified(params)["details"]["decompression"]
    lengths, bores, diffusers = dims
    jobs = [(*mappings[cap], (length, bore, 8.), diffuser, profile, temp, vapour, grid, bp, diameter)
            for (length, bore, diffuser, profile, temp, vapour, grid, cap, bp, diameter) in product(
                lengths, bores, diffusers, ("edge_area", "linear_flow"), thermal, floor, grids, caps, back, d)]
    data = []
    with ProcessPoolExecutor(max_workers=3) as executor:
        for rows in executor.map(test, jobs):
            data.extend(rows)
            row = rows[0]
            print(row["case"]["D1"], row["case"]["diffuser"], row["case"]["profile"], row["case"]["temperature_C"],
                  row["case"]["cap_dead_L"], row["case"]["floor_abs_bar"], row["case"]["dx_m"],
                  *(round(x, 3) for x in (max(r["D1"]["peak_bar"] for r in rows), max(r["LP"]["peak_bar"] for r in rows),
                                          row["Q_MD_peak_L_min"], row["dp_dt_bar_ms"], row["targets_ms"]["entry"])),
                  flush=True)
    write_json(DIAG / ("round2_" + mode + ".json"), data)


if __name__ == "__main__":
    main()

