"""Run T-0.4b gate cases and write the decompression comparison."""

import json
from pathlib import Path
import subprocess
import sys
from time import perf_counter

import yaml

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().with_suffix("")
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from ops.calibration.cycle_t04 import CRITERIA_PATH, round_up_to_ms, write_json
from ops.gates.gate_report import load_yaml


CASES = {
    "T-2.2d": ("t22d", ROOT / "design/params.t22d.yaml"),
    "A": ("A", ROOT / "calc/T-2.6/params/params.t26a.yaml"),
    "T-2.9c": ("t29c", ROOT / "calc/T-2.9c/params/params.t29c.yaml"),
    "T-2.2k": ("t22k", ROOT / "calc/T-2.2k/params/params.t22k.yaml"),
    "t22k_unload_physical": ("t22k_phys", HERE / "t22k_unload_physical.params.yaml"),
}


def read_json(path):
    return json.loads(path.read_bytes())


def run_gates(tag, params_path):
    out = ROOT / f"gates.t04b.{tag}.json"
    start = perf_counter()
    process = subprocess.run(
        [sys.executable, "-B", "ops/gates/calc_gates.py", "--params", str(params_path.relative_to(ROOT)),
         "--criteria", str(CRITERIA_PATH.relative_to(ROOT)), "--out", str(out)],
        cwd=ROOT, check=False,
    )
    elapsed_s = perf_counter() - start
    if process.returncode not in (0, 1) or elapsed_s > 60:
        raise RuntimeError(f"{tag}: exit={process.returncode}, runtime_s={elapsed_s:.3f}")
    gates = {row["id"]: row for row in read_json(out)["gates"]}
    print(json.dumps(dict(case=tag, exit_code=process.returncode, runtime_s=elapsed_s,
                          gates={name: gate["status"] for name, gate in gates.items()})), flush=True)
    return gates["G-CYCLE"]


def write_cover_variant(source, output, unload_s):
    text = source.read_bytes().decode("utf-8")
    node = yaml.compose(text)
    for key in ("cycle_model", "process", "unload_s"):
        node = next(child for name, child in node.value if name.value == key)
    content = (text[:node.start_mark.index] + f"{unload_s:.3f}" + text[node.end_mark.index:]).encode("utf-8")
    expected = load_yaml(text, source)
    expected["cycle_model"]["process"]["unload_s"] = unload_s
    assert load_yaml(content, output) == expected
    output.write_bytes(content)


def historical_cycles():
    reports = {
        "T-2.2d": "ops/reports/T-0.4/gates.t04.json",
        "A": "ops/reports/T-0.4/gates.t04.A.json",
        "T-2.9c": "ops/reports/T-2.9d/gates.t29c.GK.json",
    }
    values = {case: next(gate["value"] for gate in read_json(ROOT / path)["gates"] if gate["id"] == "G-CYCLE")
              for case, path in reports.items()}
    cover = read_json(ROOT / "calc/T-2.2k/results.json")["cycle_cases"]["cover_only"]["cycle_s"]
    return values | {"T-2.2k": cover, "t22k_unload_physical": cover}


def main():
    before = historical_cycles()
    HERE.mkdir(exist_ok=True)
    rows, metrics = [], {}
    for name, (tag, path) in CASES.items():
        if name == "t22k_unload_physical":
            cover = metrics["T-2.2k"]
            assert cover["gate_status"] == "FAIL" and cover["binding"] == "physics"
            write_cover_variant(CASES["T-2.2k"][1], path, round_up_to_ms(cover["physical_min_unload_s"]))
        gate = run_gates(tag, path)
        release = gate["details"]["decompression"]
        after_s = gate["value"]
        metrics[name] = dict(
            cycle_before_s=before[name], cycle_after_s=after_s,
            delta_s=after_s - before[name] if after_s is not None else None,
            physical_min_unload_s=release["physical_min_unload_s"], binding=release["binding"],
            t_to_guard_ms=release["t_to_release_guard_s"] * 1000,
            t_to_eject_entry_ms=release["t_to_eject_entry_s"] * 1000,
            rms_power_kW=gate["details"].get("rms_power_kW"), gate_status=gate["status"],
        )
        params = load_yaml(path.read_bytes(), path)
        rows.append(dict(case=name, params=path.relative_to(ROOT).as_posix(),
                         cap_dead_L=params["cycle_model"]["oil"]["cap_dead_L"],
                         cap_volume_L=release["cap_volume_L"], unload_s=release["unload_s_input"], **metrics[name]))
    write_json(HERE / "decompression_t04b.json", {"cases": rows})
    write_json(ROOT / "metrics.json", metrics)


if __name__ == "__main__":
    main()
