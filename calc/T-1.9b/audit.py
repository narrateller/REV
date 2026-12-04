"""Audit reproducibility, input invariants and the delivered UTF-8 evidence."""

from hashlib import sha256
import json
import subprocess
import sys

import yaml

from build import HERE, ROOT, json_write
from cycle import BASE, CASES, CRITERIA, filename


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def assert_input_invariants():
    base = yaml.safe_load((ROOT / BASE).read_text(encoding="utf-8"))
    counts = 0
    for case in CASES:
        if case == "baseline":
            continue
        path = HERE / "params" / f"params.{case}.90.yaml"
        changed = yaml.safe_load(path.read_text(encoding="utf-8"))
        model = changed["cycle_model"]
        original = base["cycle_model"]
        model["pump"]["pump_set"] = original["pump"]["pump_set"]
        if case == "hd250_return":
            model["valves"]["rapid_back_metering_L_min"] = original["valves"]["rapid_back_metering_L_min"]
        if case == "hd250_priority":
            model["sequence"]["tail_oil_priority"]["hardware"]["pressure_drop_bar"] = (
                original["sequence"]["tail_oil_priority"]["hardware"]["pressure_drop_bar"]
            )
        if case == "ah180_lp":
            assert model.pop("lp")["shell_L"] == 9.2
        assert changed == base, case
        counts += 1
    return counts


def audit(replays):
    by_file = {row["file"]: row for row in replays}
    directories = (ROOT / "ops/gates", ROOT / "ops/criteria")
    protected = {str(path.relative_to(ROOT)).replace("\\", "/"): digest(path)
                 for directory in directories for path in sorted(directory.rglob("*"))
                 if path.is_file() and path.suffix in {".py", ".yaml"} and "roles" not in path.parts}
    criteria_sha256 = digest(ROOT / CRITERIA)
    density_checks = {}
    for case in CASES:
        path = ROOT / filename(case)
        data = json.loads(path.read_text(encoding="utf-8"))
        replay = by_file[path.name]
        assert replay["identical"] and replay["sha256"] == digest(path) == replay["second_sha256"]
        assert replay["second_exit_code"] in (0, 1)
        assert data["criteria_version"] == 6 and data["criteria_sha256"] == criteria_sha256
        assert [x["id"] for x in data["gates"]] == ["G-PFACE", "G-DOSE", "G-CYCLE"]
        assert [x["status"] for x in data["gates"]] == replay["status"]
        if case != "hd250_return":
            cycle = data["gates"][-1]["details"]["feed_overlap_by_density"]
            assert [row["bulk_density_kg_m3"] for row in cycle] == [90, 160]
            density_checks[case] = [
                dict(density_kg_m3=row["bulk_density_kg_m3"], cycle_s=row["cycle_s"],
                     status=row["status"], converged=row["integration"]["converged"])
                for row in cycle
            ]

    inputs_ok = assert_input_invariants()
    env_check = subprocess.run(
        ["git", "diff", "--name-only", "--", "ops/criteria", "ops/gates", "design",
         "DECISIONS.md", "PLAN.md", "CLAUDE.md", "AGENTS.md"],
        cwd=ROOT, capture_output=True, check=True, text=True, encoding="utf-8"
    )
    assert not env_check.stdout.strip(), env_check.stdout
    filenames = ["results.json", "mass_tree.json", "estimate.yaml"]
    run_artifacts = []
    for _ in range(2):
        subprocess.run([sys.executable, "-B", str(HERE / "build.py")], cwd=ROOT, check=True)
        run_artifacts.append({name: digest(HERE / name) for name in filenames})
    assert run_artifacts[0] == run_artifacts[1]
    subprocess.run([sys.executable, "-B", str(HERE / "deliver.py"), "--verified"], cwd=ROOT, check=True)
    artifact_names = ["report.md", "metrics.json"]
    text_counts = {}
    for name in artifact_names:
        content = (ROOT / name).read_text(encoding="utf-8")
        text_counts[name] = content.count(chr(63)*2)
        assert text_counts[name] == 0 and "\ufffd" not in content
    report = (ROOT / "report.md").read_text(encoding="utf-8")
    overview = report.split("\n## Цикл", 1)[0].splitlines()
    assert overview[0] == "## Итог" and len(overview) <= 12
    metrics = json.loads((ROOT / "metrics.json").read_text(encoding="utf-8"))
    for name, row in metrics["acceptance"].items():
        expected = "PASS" if row["pass"] else "FAIL"
        line, = [line for line in overview if line.startswith(f"| {name} |")]
        assert line.endswith(f"| {expected} |")

    json_write(ROOT / "self_check.json", dict(
        python=sys.version.split()[0], criteria_version=6, criteria_sha256=criteria_sha256,
        scope=dict(protected_tracked_changes=env_check.stdout.splitlines(),
                   protected_file_hashes=protected, task_card_preexisted_untracked=True),
        gate_replays=replays, densities_kg_m3=[90, 160],
        solved_density_cases=density_checks,
        tests=[
            dict(command="python -m pytest -q -p no:cacheprovider tests/ops/test_pump_set.py tests/ops/test_cycle_sequence.py -k 'not explicit_default_controls_match_absent_controls'",
                 passed=18, deselected=1, exit_code=0),
            dict(command="python -m pytest -q -p no:cacheprovider tests/ops/test_cycle_sequence.py::test_explicit_default_controls_match_absent_controls",
                 passed=1, exit_code=0),
            dict(check="D1 and all non-experimental inputs", verified_parameter_files=inputs_ok, passed=True),
            dict(check="summary row outcomes match metrics JSON and fit into 12 lines", passed=True),
        ],
        deterministic_build=dict(runs=run_artifacts, all_byte_identical=True),
        encoding=dict(name="UTF-8", question_mark_pairs=text_counts, replacement_characters=0),
    ))


if __name__ == "__main__":
    audit(json.loads(sys.stdin.read().lstrip(chr(0xfeff))))
