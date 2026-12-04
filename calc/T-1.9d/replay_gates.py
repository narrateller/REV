"""Replay both density inputs and the task runner input against the v7 gates."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from build import CRITERIA, GATE_TAGS, HERE, ROOT, read_json, write_json


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def replay(tag, params, work):
    name = f"gates.t19d.{tag}.json"
    path = ROOT / name
    reference_hash = digest(path)
    output = work / name
    args = [sys.executable, "-B", "-m", "ops.gates.calc_gates", "--params", params,
            "--criteria", CRITERIA, "--gates", "G-PFACE,G-DOSE,G-CYCLE", "--out", str(output)]
    run = subprocess.run(args, cwd=ROOT, capture_output=True, text=True)
    if not output.is_file():
        raise RuntimeError(run.stdout + run.stderr)
    replay_hash = digest(output)
    gate = read_json(output)
    statuses = {row["id"]: row["status"] for row in gate["gates"]}
    by_density = {row["bulk_density_kg_m3"]: row["status"] for row in
                  gate["gates"][-1]["details"]["feed_overlap_by_density"]}
    print(f"{tag}: {statuses}, {by_density}, identical: {reference_hash == replay_hash}", flush=True)
    return dict(params=params, output=name, exit_code=run.returncode, statuses=statuses,
                G_CYCLE_by_density=by_density, criteria_version=gate["criteria_version"],
                first_sha256=reference_hash, replay_sha256=replay_hash,
                identical=reference_hash == replay_hash)


def main():
    frozen = [ROOT / CRITERIA, *(ROOT / "ops/gates").rglob("*.py"),
              ROOT / "design/params.schema.yaml", *(ROOT / name for name in GATE_TAGS.values())]
    inputs = {path.relative_to(ROOT).as_posix(): digest(path) for path in sorted(frozen)}
    with TemporaryDirectory(dir=HERE) as name, ThreadPoolExecutor(max_workers=3) as pool:
        futures = [pool.submit(replay, tag, params, Path(name)) for tag, params in GATE_TAGS.items()]
        replays = {tag: run.result() for tag, run in zip(GATE_TAGS, futures, strict=True)}
    unchanged = all(digest(ROOT / path) == first_hash for path, first_hash in inputs.items())
    passed = unchanged and all(
        row["exit_code"] == 0 and row["identical"] and row["criteria_version"] == 7
        and set(row["statuses"]) == {"G-PFACE", "G-DOSE", "G-CYCLE"}
        and set(row["statuses"].values()) == {"PASS"}
        and row["G_CYCLE_by_density"] == {90: "PASS", 160: "PASS"}
        for row in replays.values())
    write_json(HERE / "gate_replay.json", dict(passed=passed, unchanged=unchanged, replays=replays, inputs=inputs))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
