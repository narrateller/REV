"""Opening-front sensitivity at 2 m, keeping all published limits fixed."""
from concurrent.futures import ProcessPoolExecutor
from itertools import product
from math import ceil
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from diagnostics.probe import BASE, COVER_L
from diagnostics.round2_cycle_probe import params_for
from diagnostics.round2_transient_audit import (D1_NOMINAL_MM, PROFILES, TEMPERATURES_C,
                                                geometry_case, scenario)
from round2_cycle import CycleStudy, DIAG, read_yaml, thin_row, write_json

RISE_TIMES_MS = (11., 20., 25., 30., 35., 40., 45., 50.)


def main():
    study = CycleStudy()
    base = read_yaml(BASE)
    volumes_L = (COVER_L, 5.5)
    params = {cap_L: params_for(base, cap_L) for cap_L in volumes_L}
    releases = {cap_L: study.qualified(p)["details"]["decompression"] for cap_L, p in params.items()}
    jobs = []
    for cap_L, rise_ms, profile, temperature_C, or8_mm in product(
            volumes_L, RISE_TIMES_MS, PROFILES, TEMPERATURES_C, (9.50, 9.52)):
        case = geometry_case(cap_L, 2., D1_NOMINAL_MM, temperature_C, profile, .02, .025, rise_ms)
        case.update(or8_mm=or8_mm, outlet_gauge_bar=.20 if or8_mm == 9.50 else .02, settling_ms=2.)
        jobs.append((params[cap_L]["cycle_model"], releases[cap_L], case, 180., True))
    with ProcessPoolExecutor(max_workers=2) as executor:
        rows = [row for result in executor.map(scenario, jobs) for row in result]
    table = []
    for cap_L, rise_ms in product(volumes_L, RISE_TIMES_MS):
        cases = [row for row in rows if row["case"]["cap_dead_L"] == cap_L and row["case"]["open_ms"] == rise_ms]
        timing = [row for row in cases if row["case"]["or8_mm"] == 9.50]
        pressure = [row for row in cases if row["case"]["or8_mm"] == 9.52]
        p = params_for(base, cap_L)
        process = p["cycle_model"]["process"]
        t_entry_ms = max(row["targets_ms"]["entry"] for row in timing)
        process["unload_s"] = max(process["unload_s"], ceil(t_entry_ms + process["valve_switch_s"] * 1000) / 1000)
        gate = study.qualified(p)
        record = dict(thin_row(gate, p), effective_open_ms=rise_ms, t_entry_ms=t_entry_ms,
                      dp_dt_bar_ms=max(row["dp_dt_bar_ms"] for row in pressure),
                      Q_MD_peak_L_min=max(row["Q_MD_peak_L_min"] for row in pressure),
                      LP_peak_bar=max(row["LP"]["peak_bar"] for row in pressure),
                      D1_peak_bar=max(row["D1"]["peak_bar"] for row in pressure))
        table.append(record)
        print(cap_L, rise_ms, record["dp_dt_bar_ms"], record["cycle_s"], flush=True)
    write_json(DIAG / "round2_front_sensitivity.json", dict(table=table, scenarios=rows))


if __name__ == "__main__":
    main()
