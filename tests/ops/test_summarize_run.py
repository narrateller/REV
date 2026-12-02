from dataclasses import dataclass
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from ops.gk import summarize_run


TASK = "T-TEST"
RUN = "20261129T092412.005085Z-a0853718"
CALC = """\
import argparse
from pathlib import Path

from gate_report import error_result, result, write_report

parser = argparse.ArgumentParser()
for name in ("params", "criteria", "gates", "out"):
    parser.add_argument("--" + name, required=True)
args = parser.parse_args()
rows = []
for gate in args.gates.split(","):
    if not Path(args.params).is_file():
        rows.append(error_result(gate, (), "missing params"))
    else:
        rows.append(result(gate, 5.97, 6, "s", (), {
            "checks": {"test": True}, "rms_power_kW": 29.8,
        }))
raise SystemExit(write_report(args.out, "calc_gates", args.params, 5,
                              Path(args.criteria).read_bytes(), rows))
"""


def put(root, relative, text):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], stderr=subprocess.PIPE).decode().strip()


@dataclass
class Fixture:
    root: Path
    worktree: Path
    run: Path
    params: Path
    out: Path
    commit: str

    def summary(self, capture, *extra):
        args = ["--task", TASK, "--worktree", str(self.worktree), "--out", str(self.out), *extra]
        assert summarize_run.main(args, root=self.root) == 0
        data = (self.out / "summary.md").read_bytes()
        assert capture.readouterr().out == data
        return data.decode("utf-8"), summarize_run.read_json(self.out / "summary.json")


@pytest.fixture
def case(tmp_path):
    root, worker, out = (tmp_path / name for name in ("main", "worktree", "out"))
    root.mkdir()
    git(root, "init", "-q", "--initial-branch=main")
    git(root, "config", "user.name", "REV test")
    git(root, "config", "user.email", "rev-test@example.invalid")
    git(root, "config", "commit.gpgsign", "false")
    put(root, ".gitattributes", "* -text\n")
    put(root, summarize_run.CRITERIA, "version: 5\ncriteria: {}\n")
    put(root, summarize_run.PARAMS_SCHEMA, "{}\n")
    put(root, "ops/gates/calc_gates.py", CALC)
    for name in ("scope_gate.py", "gate_report.py"):
        shutil.copyfile(summarize_run.ROOT / "ops/gates" / name, root / "ops/gates" / name)
    put(root, f"ops/tasks/{TASK}.yaml", f"""
id: {TASK}
gates: [G-CYCLE]
allowed_paths: [calc/**, ops/gates/**]
allow_protected: [ops/gates/**]
gate_inputs:
  params: calc/{TASK}/params/declared.yaml
""")
    put(root, "calc/tracked.txt", "original\n")
    git(root, "add", ".")
    # The commit tree belongs exclusively to the disposable test repository.
    tree = git(root, "write-tree")
    commit = git(root, "commit-tree", tree, "-m", "Fixture")
    git(root, "update-ref", "refs/heads/main", commit)
    git(root, "worktree", "add", "--detach", worker, commit)
    params = put(worker, f"calc/{TASK}/params/declared.yaml", "process:\n  unload_s: 0.22\n  fixed: 1e3\n")
    put(worker, f"calc/{TASK}/params/other.yaml", "process: {unload_s: 0.25}\n")
    put(worker, "calc/tracked.txt", "changed\n")
    run = root / "ops" / "runs" / TASK / RUN
    put(run, "meta.json", json.dumps({
        "task_id": TASK, "status": "BLOCKED", "backend": "bos", "model": "gpt-6.2-sol",
        "reasoning_effort": "high", "elapsed_s": 12, "tokens_used": 1234,
        "returncode": 1, "base_commit": commit,
    }))
    return Fixture(root, worker, run, params, out, commit)


def snapshot(base, excluded):
    return {
        path.relative_to(base): path.read_bytes()
        for path in base.rglob("*")
        if path.is_file() and not path.is_relative_to(excluded)
    }


def test_run_summary(case, capsysbinary):
    put(case.run, "report.md", "# Archived\n## Итог\nDONE\n\n## Подробности\nprivate\n")
    put(case.worktree, "report.md", "Current worktree report\n")
    put(case.run, "events.log", 'first line\n{"code":"usage_limit_reached"}\n')
    put(case.run, "metrics.json", json.dumps({"acceptance": {
        "Цикл": {"value": 5.97, "limit": 5.98, "pass": True},
        "Мощность | RMS": {"value": 31, "limit": 30, "pass": False},
    }}))
    reference = put(case.root, "reference.yaml", "process:\n  unload_s: 0.20\n  fixed: 1000.0\n  old: null\n")
    put(case.run.parent / "20261128T000000.000000Z-00000000", "meta.json", "{}")
    put(case.run.parent / "20261201-incomplete", "events.log", "no metadata")
    # Dirt in the main checkout must not replace the version committed to main.
    put(case.root, "ops/gates/calc_gates.py", "raise RuntimeError('dirty main checkout')\n")
    root = case.out.parent
    before = snapshot(root, case.out)

    markdown, data = case.summary(capsysbinary, "--ref-params", str(reference))

    assert "## Итог\nDONE" in markdown
    assert all(text not in markdown for text in ("# Archived", "private", "Current worktree report"))
    assert "| Цикл | 5.97 | 5.98 | PASS |" in markdown
    assert "| Мощность &#124; RMS | 31 | 30 | FAIL |" in markdown
    assert "**QUOTA**" in markdown
    assert "process.unload_s: 0.2 → 0.22" in markdown
    assert "process.old: null → ∅" in markdown
    assert [row["path"] for row in data["params_diff"]["entries"][0]["changes"]] == [
        "process.old", "process.unload_s",
    ]
    assert "G-SCOPE PASS" in markdown
    assert "G-CYCLE PASS · G-CYCLE value=5.97 s · rms_power_kW=29.8" in markdown
    assert data["calc"]["source"] == "main"
    assert len(data["calc"]["entries"]) == 2
    assert data["git_status"] == {"changed": {"calc": 1}, "untracked": {".": 1, f"calc/{TASK}/params": 2}}
    assert set(p.name for p in case.out.iterdir()) == {
        "summary.md", "summary.json", "scope_gate.json", "calc_gates.01.json", "calc_gates.02.json",
    }
    assert len(markdown.splitlines()) <= 40
    assert snapshot(root, case.out) == before


def test_legacy_fallback_and_missing_card_params(case, capsysbinary):
    case.params.unlink()
    put(case.worktree, "report.md", "".join(f"Строка {n:02d}\n" for n in range(1, 16)))
    put(case.worktree, "metrics.json", '{"legacy": 5}')
    put(case.run, "events.log", "completed\n")

    markdown, data = case.summary(capsysbinary, "--run", str(case.run), "--base", case.commit)

    assert "WARN · нет блока «## Итог»" in markdown
    assert "> Строка 01" in markdown and "> Строка 12" in markdown
    assert "Строка 13" not in markdown
    assert "WARN · нет metrics.json acceptance" in markdown
    assert "G-CYCLE ERROR" in markdown and "файл отсутствует" in markdown
    assert data["report"]["source"] == str(case.worktree / "report.md")
    assert data["calc"]["entries"][0]["returncode"] == 2
    assert not data["quota"]


def test_changed_gate_and_line_limits(case, capsysbinary):
    put(case.worktree, "ops/gates/calc_gates.py", CALC.replace("5.97", "5.42"))
    put(case.run, "report.md", "## Итог\n" + "Строка\n" * 10 + "\n## Скрытый раздел\n")
    put(case.run, "metrics.json", json.dumps({"acceptance": {
        f"Критерий {n}": {"value": n, "limit": 100, "pass": True} for n in range(100)
    }}))
    case.params.write_text("".join(f"key_{n:02d}: {n}\n" for n in range(50)), encoding="utf-8")
    reference = put(case.root, "ref.yaml", "{}\n")

    markdown, data = case.summary(capsysbinary, "--params", str(case.params), str(case.params),
                                  "--params", str(case.params), "--ref-params", str(reference))

    assert data["calc"]["source"] == "worktree"
    assert len(data["calc"]["entries"]) == 1
    assert "G-CYCLE value=5.42 s" in markdown
    assert "Остальные строки" in markdown
    assert "key_00: ∅ → 0" in markdown
    assert len(markdown.splitlines()) == 40
    assert len(markdown.split("## Diff params\n", 1)[1].strip().splitlines()) <= 30
    assert len(data["params_diff"]["entries"][0]["changes"]) == 50
    assert len(data["acceptance"]["entries"]) == 100
