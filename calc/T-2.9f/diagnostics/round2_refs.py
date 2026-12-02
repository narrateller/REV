"""Reproduce the T-2.9c pressure and circuit references inside the T-2.9f paths."""
from itertools import product
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from diagnostics.probe import BASE, COVER_L, make_params
from diagnostics.trf_model import simulate
from round2_cycle import CycleStudy, DIAG, ROOT, read_json, read_yaml, write_json
import yaml


def legacy_pressure():
    params = read_yaml(BASE)
    cfg = params["cycle_model"]
    release = CycleStudy().qualified(params)["details"]["decompression"]
    rows = []
    for open_ms, temp_C, floor_bar, cells in product((0., 11.), (30, 55), (.02, .30), (16, 32, 64)):
        # No controller ramp in either case. The 11-ms linearly growing flow
        # reproduces the cited round-one peak with the nominal MD response.
        common = dict(opening_ms=open_ms, diameter_mm=8.5, length_m=2., ID_mm=100,
                      front="linear_flow" if open_ms else "edge_area", temperature_C=temp_C,
                      cavity_pressure_abs_bar=floor_bar, cells=cells)
        normal = simulate(cfg, release, dict(common, close_at_ms=130., closing_ms=11.))
        rows.append(dict(scenario="normal", **normal))
        for scenario, close_at_ms in (
            ("loss_at_peak", normal["Q_peak_at_ms"] + normal["step_us"] / 1000),
            ("loss_at_unload_end", 130.),
        ):
            rows.append(dict(scenario=scenario,
                             **simulate(cfg, release, dict(common, close_at_ms=close_at_ms, closing_ms=0.))))
    return rows


def upstream_or8_mutation():
    params = make_params(read_yaml(BASE), COVER_L)
    cfg = params["cycle_model"]
    release = CycleStudy().qualified(params)["details"]["decompression"]
    results = []
    for temp_C, profile in product((30, 55), ("edge_area", "linear_flow")):
        case = dict(opening_ms=11., diameter_mm=9.52, length_m=2., ID_mm=100,
                    front=profile, temperature_C=temp_C, cavity_pressure_abs_bar=.02, cells=32)
        normal = simulate(cfg, release, dict(case, close_at_ms=130., closing_ms=11.))
        results.append(normal)
        fault_ms = normal["Q_peak_at_ms"] + normal["step_us"] / 1000
        results.append(simulate(cfg, release, dict(case, close_at_ms=fault_ms, closing_ms=0.)))
    return results


def baseline_circuit():
    # The original CLI test creates files next to T-2.9c. Exercise both exit
    # codes with the same mutation while routing all writes into this task.
    script = "calc/T-2.9c/check_circuit.py"
    output = "calc/T-2.9f/diagnostics/round2_circuit_t29c.json"
    commands = []
    base = [script, "--out", output]
    completed = run([sys.executable, "-B", *base], cwd=ROOT, check=True)
    commands.append(dict(command=base, exit_code=completed.returncode))
    tests = ["-m", "pytest", "-q", "-p", "no:cacheprovider", "calc/T-2.9c/test_interlocks.py", "-k", "not test_cli"]
    completed = run([sys.executable, "-B", *tests], cwd=ROOT, check=True, capture_output=True, text=True)
    assert "228 passed" in completed.stdout, completed.stdout
    commands.append(dict(command=tests, exit_code=completed.returncode, passed=228))

    sys.path.insert(0, str(ROOT / "calc/T-2.9c"))
    from check_circuit import CIRCUIT, INTERLOCKS
    from safety_checks import mutate
    from zsf_checks import CASES

    fault = next(row for row in CASES if row[0] == "return_without_open_feedback")
    _, altered = mutate(read_yaml(CIRCUIT), read_yaml(INTERLOCKS), fault)
    with TemporaryDirectory(prefix="round2_interlocks_", dir=DIAG) as name:
        work = Path(name)
        bad = work / "bad.yaml"
        out = work / "check.json"
        bad.write_text(yaml.safe_dump(altered, allow_unicode=True), encoding="utf-8")
        completed = run([sys.executable, "-B", script, "--interlocks", str(bad), "--out", str(out)], cwd=ROOT)
        assert completed.returncode == 1 and not read_json(out)["circuit"]["passed"]
    commands.append(dict(command=[script, "--interlocks", "<return_without_open_feedback>", "--out", "<temporary>"],
                         exit_code=1, expected_exit_code=1))
    return dict(passed=229, execution=commands)


def main():
    write_json(DIAG / "round2_reference.json", dict(legacy_trf=legacy_pressure(), OR8_upstream_mutation=upstream_or8_mutation(),
                   interlocks=baseline_circuit()))


if __name__ == "__main__":
    main()
