"""Reproduce the initial-flow incompatibility in the specified T-0.4c model."""

import json
from hashlib import sha256
from math import hypot, pi, sqrt
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

import yaml


ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
CASES = {
    "t29g_cover": "calc/T-2.9g/params/params.t29g_cover.yaml",
    "t29g_budget": "calc/T-2.9g/params/params.t29g_budget.yaml",
    "t29c": "calc/T-2.9c/params/params.t29c.yaml",
    "t22k": "calc/T-2.2k/params/params.t22k.yaml",
    "t22d": "design/params.t22d.yaml",
    "A": "calc/T-2.6/params/params.t26a.yaml",
    "t29f_D1": "calc/T-2.9f/diagnostics/round2_trial_cover.yaml",
}
CRITERIA = "ops/criteria/design_criteria.yaml"
DP_DT_LIMIT_BAR_MS = 4.40  # D-GK-33


def load_yaml(path):
    return yaml.safe_load((ROOT / path).read_bytes())


def run_baselines(output_dir):
    gate_rows = {}
    verification = {}
    for name, path in CASES.items():
        output = output_dir / f"gates.t04c.{name}.json"
        command = [sys.executable, "-B", "ops/gates/calc_gates.py", "--params", path,
                   "--criteria", CRITERIA, "--out", str(output)]
        outputs, exit_codes, elapsed_s = [], [], []
        for _ in range(2):
            start_s = perf_counter()
            completed = subprocess.run(command, cwd=ROOT, timeout=120, check=False)
            elapsed_s.append(perf_counter() - start_s)
            exit_codes.append(completed.returncode)
            if completed.returncode not in (0, 1):
                raise RuntimeError(f"{name}: {completed.returncode}")
            outputs.append(output.read_bytes())
        assert outputs[0] == outputs[1], name
        gate_rows[name] = {row["id"]: row for row in json.loads(outputs[0])["gates"]}
        verification[name] = dict(params=path, exit_codes=exit_codes, runtime_s=elapsed_s,
                                  sha256=sha256(outputs[0]).hexdigest(), identical=True,
                                  status={key: row["status"] for key, row in gate_rows[name].items()})
    return gate_rows, verification


def initial_bounds(release, model, line_volume_L, d_max_mm):
    md, passage, or8, outlet = model["decompression"]["path"]
    p_start_bar = release["p_start_bar"]
    backpressure_bar = release["discharge_backpressure_bar"]
    dp_bar = p_start_bar - backpressure_bar
    cap_compliance_L_bar = release["compliance_mL_bar"] / 1000
    line_compliance_L_bar = (line_volume_L * model["decompression"]["compliance_multiplier"]
                             * 1e5 / model["oil"]["bulk_modulus_Pa"])
    md_coeff = md["Q_L_min"] / sqrt(md["dp_bar"])
    passage_coeff = passage["Q_L_min"] / sqrt(passage["dp_bar"])
    # Take the charge node directly after MD, and check the alternative
    # placement with the passage loss between MD and the charge node.
    md_initial_L_min = md_coeff * sqrt(dp_bar)
    upstream_coeff = 1 / hypot(1 / md_coeff, 1 / passage_coeff)
    md_initial_with_passage_L_min = upstream_coeff * sqrt(dp_bar)
    q_limit_L_min = md["Q_max_L_min"]  # D-GK-33
    # Charging into an isolated D1 gives the fastest possible reduction of
    # p_cap - p_D1, since outward discharge via OR8 reduces p_D1.
    eq_compliance_L_bar = 1 / (1 / cap_compliance_L_bar + 1 / line_compliance_L_bar)
    above_limit_us = (2 * eq_compliance_L_bar * 60e6 / upstream_coeff
                      * (sqrt(dp_bar) - q_limit_L_min / upstream_coeff))
    or8_coeff = (or8["cd"] * pi / 4 * (d_max_mm / 1000)**2
                 * sqrt(2e5 / model["oil"]["density_kg_m3"]) * 60000)
    outlet_coeff = outlet["Q_L_min"] / sqrt(outlet["dp_bar"])
    zero_volume_L_min = sqrt(dp_bar) / hypot(1 / md_coeff, 1 / passage_coeff,
                                              1 / or8_coeff, 1 / outlet_coeff)
    return dict(p_start_bar=p_start_bar, p_D1_initial_bar=backpressure_bar,
                cap_volume_L=release["cap_volume_L"], D1_volume_L=line_volume_L,
                D1_compliance_L_bar=line_compliance_L_bar,
                Q_MD_initial_L_min=md_initial_L_min, Q_MD_limit_L_min=q_limit_L_min,
                dp_dt_initial_bar_ms=md_initial_L_min / (60000 * cap_compliance_L_bar),
                Q_MD_initial_with_passage_L_min=md_initial_with_passage_L_min,
                dp_dt_initial_with_passage_bar_ms=md_initial_with_passage_L_min / (60000 * cap_compliance_L_bar),
                dp_dt_limit_bar_ms=DP_DT_LIMIT_BAR_MS, MD_overflow_duration_lower_bound_us=above_limit_us,
                zero_volume_series_Q_MD_L_min=zero_volume_L_min,
                zero_volume_series_dp_dt_bar_ms=zero_volume_L_min / (60000 * cap_compliance_L_bar))


def calculate(gate_rows):
    circuit = load_yaml("design/hydraulics/T-2.9g_circuit.yaml")
    line = circuit["lines"]["D1"]
    near_volume_L = pi * (line["DN_mm"] / 2000)**2 * line["length_m"] * 1000
    d_max_mm = circuit["elements"]["OR8"]["diameter_max_mm"]
    # T-2.9f r2 GK_review.md, D1 Ø54×8, L=2 m (inner diameter 38 mm).
    long_volume_L = pi * (38 / 2000)**2 * 2 * 1000
    rows = {}
    for name, gates in gate_rows.items():
        gate = gates["G-CYCLE"]
        details = gate["details"]
        row = dict(params=CASES[name], cycle_s_before=gate["value"], cycle_s_after=gate["value"],
                   rms_kW_before=details.get("rms_power_kW"), rms_kW_after=details.get("rms_power_kW"),
                   baseline_G_CYCLE=gate["status"], X150_min_bar=None, P1_peak_gauge_bar=None,
                   P3_min_abs_bar=None, P3_collapse_peak_gauge_bar=None, dp_dt_bar_ms=None,
                   Q_peak_L_min_by_element=None,
                   checks=dict(pilot_x150_replay=None, decompression_hp_dp_dt=None,
                               decompression_hp_flow=None, decompression_lp_column=None))
        if name.startswith("t29g_") or name == "t29f_D1":
            volume_L = long_volume_L if name == "t29f_D1" else near_volume_L
            model = load_yaml(CASES[name])["cycle_model"]
            bounds = initial_bounds(details["decompression"], model, volume_L, d_max_mm)
            row["initial_HP_diagnostic"] = bounds
            row["dp_dt_bar_ms"] = bounds["dp_dt_initial_bar_ms"]
            row["Q_peak_L_min_by_element"] = {"MD": bounds["Q_MD_initial_L_min"]}
            assert row["dp_dt_bar_ms"] > DP_DT_LIMIT_BAR_MS
            assert row["Q_peak_L_min_by_element"]["MD"] > bounds["Q_MD_limit_L_min"]
            row["checks"].update(decompression_hp_dp_dt="FAIL", decompression_hp_flow="FAIL")
        rows[name] = row
    return dict(status="STOP", scope="baseline G-CYCLE and exact initial HP violation only", cases=rows)


def json_bytes(data):
    return (json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode("utf-8")


def main():
    assert HERE.is_relative_to(ROOT / "ops/calibration")
    with TemporaryDirectory(prefix="t04c-", dir=HERE) as folder:
        gate_rows, verification = run_baselines(Path(folder))
    data = json_bytes(calculate(gate_rows))
    assert data == json_bytes(calculate(gate_rows))
    (HERE / "decompression_t04c.json").write_bytes(data)
    print(json.dumps(dict(baseline_gates=verification, hp_diagnostic_sha256=sha256(data).hexdigest()),
                     indent=2))


if __name__ == "__main__":
    main()
