"""Verify the integrated G-CYCLE against the pre-change worktree and replay fixtures."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from ops.calibration.cycle_t04 import write_json
from ops.calibration.cycle_t04c.fixtures import D1_ORIGINAL, HERE, PARAMS, ROOT


CRITERIA = "ops/criteria/design_criteria.yaml"
D1_FIXTURE = "ops/calibration/cycle_t04c/t29f_D1.params.yaml"
CASES = PARAMS | {"t29f_D1": D1_FIXTURE}
MUTATIONS = (
    "mutation_coupled_pilot", "mutation_no_BD", "mutation_low_BD", "mutation_diffuser_0p31",
    "mutation_or8_9p7", "mutation_cap_dead_3L_long_D1",
)
LEGACY = ("w02_04_params.yaml", "x1_overlap.params.yaml", "t12b_overlap.params.yaml",
          "t12b_overlap_feed064.params.yaml")
LEGACY_REPORTS = ("w02_04.json", "w02_A_V1.json", "w02_B_V1.json", "overlap_calibration.json")
CHECK_NAMES = ("pilot_x150_replay", "decompression_hp_dp_dt", "decompression_hp_flow", "decompression_lp_column")
BASELINE = "c527b68"  # Task card commit, before implementation.
CLI_LIMIT_S = 120


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, timeout=30)


def baseline_snapshot(folder, ref):
    model_files = git("ls-tree", "-r", "--name-only", ref, "--", "ops/gates/cycle_model").decode().splitlines()
    files = [
        "ops/gates/calc_gates.py", "ops/gates/gate_report.py", "design/params.schema.yaml", CRITERIA,
        *model_files, *PARAMS.values(), D1_ORIGINAL,
        *(f"ops/calibration/{name}" for name in LEGACY + LEGACY_REPORTS),
    ]
    for file in files:
        target = folder / file
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(git("show", f"{ref}:{file}"))
    return git("diff", "--name-only", "main", ref, "--", *files).decode().splitlines()


def cli(root, case, params, out):
    command = [sys.executable, "-B", "ops/gates/calc_gates.py", "--params", params,
               "--criteria", CRITERIA, "--out", str(out)]
    start_s = perf_counter()
    process = subprocess.run(command, cwd=root, timeout=CLI_LIMIT_S, check=False)
    elapsed_s = perf_counter() - start_s
    data = out.read_bytes()
    gates = {row["id"]: row for row in json.loads(data)["gates"]}
    if process.returncode not in (0, 1):
        raise RuntimeError(f"{case}: exit {process.returncode}, {gates}")
    print(f"{case}: {gates['G-CYCLE']['status']}, {elapsed_s:.2f} s", flush=True)
    return gates, dict(exit_code=process.returncode, elapsed_s=elapsed_s, sha256=sha256(data).hexdigest())


def summarize(params, gate):
    details = gate["details"]
    pilot = details.get("pilot_x150_replay", {})
    hp = details.get("decompression_hp", {})
    lp = details.get("decompression_lp", {})
    return dict(params=params, G_CYCLE=gate["status"], cycle_s=gate["value"],
                rms_kW=details.get("rms_power_kW"), X150_min_bar=pilot.get("X150_min_bar"),
                pilot_model_floor_reached=pilot.get("model_floor_reached"),
                dp_dt_bar_ms=hp.get("dp_dt_bar_ms"), Q_L_min_by_element=hp.get("Q_L_min_by_element"),
                discharge_topology=lp.get("topology"), P1_peak_gauge_bar=lp.get("P1_peak_gauge_bar"),
                P3_min_abs_bar=lp.get("P3_min_abs_bar"), P3_collapse_peak_gauge_bar=lp.get("P3_collapse_peak_gauge_bar"),
                checks={name: details["checks"][name] for name in CHECK_NAMES})


def legacy_regression(folder, old):
    data = {}
    for name in LEGACY:
        path = f"ops/calibration/{name}"
        old_gates, baseline = cli(old, name, path, folder / "old.json")
        _, current = cli(ROOT, name, path, folder / "new.json")
        data[name] = dict(identical=baseline["sha256"] == current["sha256"],
                          gates={key: row["status"] for key, row in old_gates.items()})
    for name in LEGACY_REPORTS:
        path = Path("ops/calibration") / name
        current = (ROOT / path).read_bytes()
        data[name] = dict(identical=(old / path).read_bytes() == current,
                          verdict=json.loads(current).get("verdict"))
    return data


def run(ref, evidence_path):
    with TemporaryDirectory(prefix="verify-", dir=HERE) as name:
        folder = Path(name)
        old = folder / "baseline"
        differs_from_main = baseline_snapshot(old, ref)
        legacy = legacy_regression(folder, old)
        baseline_cases = {}
        for case, params in CASES.items():
            path = D1_ORIGINAL if case == "t29f_D1" else params
            baseline_cases[case], _ = cli(old, f"before/{case}", path, folder / "old.json")
        fixture_paths = {case: (HERE / f"{case}.params.yaml").relative_to(ROOT).as_posix() for case in MUTATIONS}
        # Snapshot each pass before comparing. The table comes from the actual
        # CLI reports from that pass and participates in the byte comparison.
        table = HERE / "decompression_t04c.json"
        passes = []
        for index in (1, 2):
            rows, mutation_rows, evidence = {}, {}, {}
            for case, params in (CASES | fixture_paths).items():
                out = ROOT / f"gates.t04c.{case}.json" if case in CASES else folder / "mutation.json"
                gates, record = cli(ROOT, f"pass{index}/{case}", params, out)
                gate = gates["G-CYCLE"]
                row = summarize(params, gate)
                if case in CASES:
                    old_gates = baseline_cases[case]
                    old_cycle = old_gates["G-CYCLE"]
                    previous = old_cycle["details"]
                    details = gate["details"]
                    old_checks = previous["checks"]
                    old_release, release = previous["decompression"], details["decompression"]
                    same_exit_checks = (gate["threshold"] == old_cycle["threshold"] and
                                        all(details["checks"].get(key) == value for key, value in old_checks.items()))
                    record.update(pface_dose_identical=all(gates[g] == old_gates[g] for g in ("G-PFACE", "G-DOSE")),
                                  legacy_cycle_checks_identical=same_exit_checks,
                                  cycle_and_rms_identical=(gate["value"] == old_cycle["value"]
                                                           and row["rms_kW"] == previous.get("rms_power_kW")),
                                  unload_identical=all(release[key] == old_release[key] for key in
                                                       ("t_to_eject_entry_s", "t_to_release_guard_s", "physical_min_unload_s")))
                    row.update(cycle_s_before=old_cycle["value"], rms_kW_before=previous.get("rms_power_kW"),
                               G_CYCLE_before=old_cycle["status"], G_PFACE=gates["G-PFACE"]["status"],
                               G_DOSE=gates["G-DOSE"]["status"])
                    rows[case] = row
                else:
                    mutation_rows[case] = row
                evidence[case] = record
            write_json(table, dict(cases=rows, mutations=mutation_rows))
            passes.append((evidence, table.read_bytes()))

    evidence = {case: dict(
        runs=[first, passes[1][0][case]],
        identical=first["sha256"] == passes[1][0][case]["sha256"],
    ) for case, first in passes[0][0].items()}
    record = dict(gate_command="REV_PYTHON -B ops/gates/calc_gates.py --params <params> --criteria "
                              f"{CRITERIA} --out <worktree>/gates.t04c.<case>.json",
                  baseline_ref=git("rev-parse", ref).decode().strip(), baseline_differs_from_main=differs_from_main,
                  legacy_calibrations=legacy, gates=evidence, decompression_t04c=dict(
                      identical=passes[0][1] == passes[1][1], sha256=sha256(passes[1][1]).hexdigest()))
    write_json(evidence_path, record)
    return int(not (all(row["identical"] for row in evidence.values())
                    and all(row["identical"] for row in legacy.values())
                    and record["decompression_t04c"]["identical"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-ref", default=BASELINE)
    parser.add_argument("--evidence", type=Path, default=ROOT / "self_check.json")
    args = parser.parse_args()
    raise SystemExit(run(args.baseline_ref, args.evidence))
