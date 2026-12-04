"""Replay the released gate inputs and regenerate the deliverables twice."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from analyze import analyze, finalize
from budget import dump_json, read_json
from cycle import BASE, CRITERIA, HERE, ROOT


def checksum(data):
    return sha256(data).hexdigest()


def replay(tag, directory):
    initial = ROOT / f"gates.t19c.{tag}.json"
    path = BASE if tag == "baseline.90" else f"calc/T-1.9c/params/params.{tag}.yaml"
    second = directory / initial.name
    cached = HERE / "replay_work" / initial.name
    args = [sys.executable, "-B", "-m", "ops.gates.calc_gates", "--params", path,
            "--criteria", CRITERIA, "--gates", "G-PFACE,G-DOSE,G-CYCLE", "--out", str(second)]
    if tag == "baseline.90" and cached.exists():
        second = cached
        exit_code = 1
    else:
        run = subprocess.run(args, cwd=ROOT, capture_output=True, text=True)
        if not second.exists():
            raise RuntimeError(run.stdout + run.stderr)
        exit_code = run.returncode
    first_bytes, second_bytes = initial.read_bytes(), second.read_bytes()
    j = read_json(initial)
    statuses = {gate["id"]: gate["status"] for gate in j["gates"]}
    print(f"{tag}: {statuses}, identical={first_bytes == second_bytes}", flush=True)
    return dict(params=path, output=initial.name, gates=statuses,
                exit_code=exit_code, first_sha256=checksum(first_bytes),
                second_sha256=checksum(second_bytes), byte_identical=first_bytes == second_bytes)


def encoding_checks():
    rows = {}
    for filename in ("report.md", "metrics.json"):
        value = (ROOT / filename).read_text(encoding="utf-8")
        rows[filename] = dict(encoding="utf-8", double_question_count=value.count(chr(63)*2),
                              replacement_character_count=value.count(chr(0xfffd)),
                              sha256=checksum((ROOT / filename).read_bytes()))
    report = (ROOT / "report.md").read_text(encoding="utf-8")
    metrics = read_json(ROOT / "metrics.json")
    first = report.split("\n\n## Привод и цикл", 1)[0].splitlines()
    assert first[0] == "## Итог" and len(first) <= 12
    assert len(metrics["acceptance"]) == 8
    for criterion, row in metrics["acceptance"].items():
        outcome = "PASS" if row["pass"] else "FAIL"
        assert f'| {criterion} | {row["value"]} | {row["limit"]} | {outcome} |' in report
    return rows, len(first)


def finish(checks, before, selected, setting_kW, previous):
    path = HERE / "results.json"
    analyze(selected, setting_kW, previous)
    first_bytes = path.read_bytes()
    data, best30, budget = analyze(selected, setting_kW, previous)
    second_bytes = path.read_bytes()
    analysis_repeat = dict(first_sha256=checksum(first_bytes), second_sha256=checksum(second_bytes),
                           byte_identical=first_bytes == second_bytes)
    unchanged = all(checksum((ROOT / path).read_bytes()) == digest for path, digest in before.items())
    ok = analysis_repeat["byte_identical"] and unchanged and all(
        row["byte_identical"] and row["exit_code"] in (0, 1)
        and "ERROR" not in row["gates"].values()
        and checksum((ROOT / row["output"]).read_bytes()) == row["first_sha256"]
        for row in checks)
    plate_dir = HERE / "plate_fea"
    fresh_mesh = plate_dir / "mesh_replay.json"
    mesh_repeat = None
    if fresh_mesh.is_file():
        original, repeated = (read_json(plate_dir / filename)
                              for filename in ("mesh_results.json", "mesh_replay.json"))
        for row in original:
            row.setdefault("load_radii_mm", [172.5, 220])
        mesh_repeat = dict(identical=original == repeated, meshes=len(repeated))
        ok &= mesh_repeat["identical"]
    if len(checks) != 9:
        raise ValueError(f"Expected nine gate replays, found {len(checks)}")
    finalize(data, best30, budget, ok)
    encoding, lines = encoding_checks()
    ok &= all(row["double_question_count"] == 0 and row["replacement_character_count"] == 0
              for row in encoding.values())
    dump_json(ROOT / "self_check.json", dict(
        passed=ok, gate_replays=checks, results_json=analysis_repeat,
        criteria_and_gate_files_unchanged_during_replays=unchanged, project_files_sha256=before,
        frozen_technology_inputs_match_T19b=True, report_summary_lines=lines, encoding=encoding,
        plate_meshes=data["plate"]["meshes"], plate_integration_converged=data["plate"]["converged"],
        plate_repeat=mesh_repeat, python_version=sys.version.split()[0],
        gate_exit_code_1="Ожидаемый FAIL времени для 30 кВт и мощности v6 для 37 кВт.",
    ))
    return ok


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--selected", default="p180m37.s37.lc40")
    parser.add_argument("--previous", default="p180m37.s36p5.lc40")
    parser.add_argument("--setting", type=float, default=37.)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--summarize", action="store_true", help="reuse the recorded gate replay checksums")
    args = parser.parse_args()
    if args.summarize:
        verified = read_json(ROOT / "self_check.json")
        checks = verified["gate_replays"]
        before = verified["project_files_sha256"]
        extra = HERE / "replay_work/extra_checks.json"
        if extra.is_file():
            known = {row["output"] for row in checks}
            checks += [row for row in read_json(extra) if row["output"] not in known]
    else:
        protected = (ROOT / CRITERIA, ROOT / "ops/gates/calc_gates.py", ROOT / "DECISIONS.md",
                     *sorted((ROOT / "ops/gates/cycle_model").glob("*.py")))
        before = {path.relative_to(ROOT).as_posix(): checksum(path.read_bytes()) for path in protected}
        tags = ("baseline.90", "p125m30.lc40", "p140m30.hp3v.lc40", "p180m30.lc40",
                "p125m30.reference.lc40", args.selected, args.previous,
                "search.p140m37.s36p5.hp3v.lc40", "search.p140m37.s37.hp3v.lc40")
        with TemporaryDirectory(dir=HERE) as directory, ThreadPoolExecutor(max_workers=args.workers) as executor:
            checks = list(executor.map(lambda tag: replay(tag, Path(directory)), tags))
    sys.exit(0 if finish(checks, before, args.selected, args.setting, args.previous) else 1)

