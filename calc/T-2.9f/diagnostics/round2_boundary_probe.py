"""Check the critical round-two scenarios with zero outlet head and a longer tail."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from diagnostics.probe import BASE
from diagnostics.round2_cycle_probe import params_for
from diagnostics.round2_transient_audit import check
from round2_cycle import read_yaml, read_json, write_json, CycleStudy, DIAG
from round2_transient import simulate


def main():
    matrix = read_json(DIAG / "round2_transient_audit.json")["scenarios"]
    critical = {
        "D1_peak": max(matrix, key=lambda row: row["D1"]["peak_bar"]),
        "LP_peak": max(matrix, key=lambda row: row["LP"]["peak_bar"]),
        "D1_residual": max(matrix, key=lambda row: row["D1"]["cavity_at_end_mL"]),
    }
    base = read_yaml(BASE)
    study = CycleStudy()
    releases = {}
    rows = {}
    for criterion, original in critical.items():
        case = original["case"]
        cap_L = case["cap_dead_L"]
        if cap_L not in releases:
            params = params_for(base, cap_L)
            releases[cap_L] = params["cycle_model"], study.qualified(params)["details"]["decompression"]
        cfg, release = releases[cap_L]
        rows[criterion] = []
        for backpressure_bar in (0., .02):
            extended = dict(case, outlet_gauge_bar=backpressure_bar, settling_ms=200.)
            row = simulate(cfg, release, extended)
            row["checks"] = check(row)
            rows[criterion].append(row)
    write_json(DIAG / "round2_boundary_probe.json", rows)


if __name__ == "__main__":
    main()
