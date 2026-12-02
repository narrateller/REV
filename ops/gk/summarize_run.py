"""Summarize a REV executor run and replay its gates against a worktree."""

import sys

# The CLI must also stay read-only when launched without Python's -B flag.
if __name__ == "__main__":
    sys.dont_write_bytecode = True

import argparse
from collections import Counter
from io import BytesIO
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import yaml


ROOT = Path(__file__).resolve().parents[2]
MAIN = "refs/heads/main"
CRITERIA = "ops/criteria/design_criteria.yaml"
PARAMS_SCHEMA = "design/params.schema.yaml"
CALC_GATES = ("G-PFACE", "G-DOSE", "G-CYCLE")
META_FIELDS = ("status", "backend", "model", "reasoning_effort", "elapsed_s",
               "tokens_used", "returncode")
CARD_BLOCK = re.compile(r"^(\x60{3}|~{3})ya?ml[^\S\n]*\n(.*?)^\1[^\S\n]*$",
                        re.MULTILINE | re.DOTALL)
RESULT_HEADING = re.compile(r"^## Итог[ \t]*$")
SUMMARY_LINES = 40
DIFF_LINES = 30
MISSING = object()


class ParamsLoader(yaml.SafeLoader):
    """Match the gate loader's parsing of exponents such as 1e6."""


ParamsLoader.add_implicit_resolver(
    "tag:yaml.org,2002:float",
    re.compile(r"^[+-]?[0-9]+(?:\.[0-9]*)?[eE][+-]?[0-9]+$"),
    list("+-0123456789"),
)


def git_env():
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
        env.pop(key, None)
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1", GIT_LFS_SKIP_SMUDGE="1")
    return env


def git(worktree, env, *args):
    result = subprocess.run(
        ["git", "-C", str(worktree), *args], env=env, stdin=subprocess.DEVNULL,
        capture_output=True, check=False,
    )
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(f"{worktree}: git {args[0]}: {detail}")
    return result.stdout


def add_git_config(env, options):
    index = int(env.get("GIT_CONFIG_COUNT", "0"))
    for key, value in options.items():
        env[f"GIT_CONFIG_KEY_{index}"] = key
        env[f"GIT_CONFIG_VALUE_{index}"] = str(value)
        index += 1
    env["GIT_CONFIG_COUNT"] = str(index)


def records(data):
    return data.decode("utf-8", errors="surrogateescape").split("\0")[:-1]


def read_json(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: ожидается объект JSON")
    return data


def read_card(path, task):
    source = path.read_text(encoding="utf-8-sig")
    if path.suffix == ".md":
        block = CARD_BLOCK.search(source)
        if block is None:
            raise ValueError(f"{path}: нет блока YAML")
        source = block[2]
    card = yaml.safe_load(source)
    if not isinstance(card, dict) or card.get("id") != task:
        raise ValueError(f"{path}: ожидается карточка {task}")
    spec = card.get("spec")
    if isinstance(spec, dict):
        for field in ("gate_inputs", "gates"):
            if field in spec:
                card.setdefault(field, spec[field])
    return card


def metadata(run):
    meta = read_json(run / "meta.json")
    log = run / "events.log"
    quota = meta.get("status") == "QUOTA" or bool(meta.get("exhausted_until"))
    if log.is_file() and not quota:
        with log.open("rb") as stream:
            quota = any(b"usage_limit" in line.lower() for line in stream)
    return meta, quota


def run_deliverable(run, worktree, name):
    archived = run / name
    return archived if archived.is_file() else worktree / name


def report_excerpt(path):
    if not path.is_file():
        return {"source": None, "lines": [], "warning": "report.md отсутствует"}
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    for start, line in enumerate(lines):
        if RESULT_HEADING.fullmatch(line):
            end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
            return {"source": str(path), "lines": lines[start:end], "warning": None}
    return {"source": str(path), "lines": lines[:12], "warning": "нет блока «## Итог»"}


def acceptance_result(path):
    if not path.is_file():
        return {"source": None, "entries": None, "warning": "metrics.json отсутствует"}
    try:
        entries = read_json(path).get("acceptance")
    except (OSError, ValueError) as exc:
        return {"source": str(path), "entries": None, "warning": str(exc)}
    warning = None
    if entries is None:
        warning = "нет metrics.json acceptance"
    elif not isinstance(entries, dict) or any(
        not isinstance(entry, dict) or type(entry.get("pass")) is not bool
        for entry in entries.values()
    ):
        warning = "metrics.json acceptance: ожидаются записи с логическим полем pass"
    return {"source": str(path), "entries": entries, "warning": warning}


def status_counts(entries):
    counts = {"changed": Counter(), "untracked": Counter()}
    for entry in entries:
        directory = PurePosixPath(entry[3:]).parent.as_posix()
        counts["untracked" if entry.startswith("?? ") else "changed"][directory] += 1
    return {kind: dict(sorted(counter.items())) for kind, counter in counts.items()}


def paths_for_params(worktree, task, card, explicit):
    if explicit:
        paths = explicit
    else:
        declared = card.get("gate_inputs", {}).get("params", [])
        if isinstance(declared, str):
            declared = [declared]
        paths = [worktree / path for path in declared]
        paths += sorted((worktree / "calc" / task / "params").glob("*.yaml"))
    return list(dict.fromkeys(path.resolve() for path in paths))


def path_label(path, worktree):
    return path.relative_to(worktree).as_posix() if path.is_relative_to(worktree) else path.as_posix()


def load_params(path):
    data = yaml.load(path.read_text(encoding="utf-8-sig"), Loader=ParamsLoader)
    if not isinstance(data, dict):
        raise ValueError(f"{path}: ожидается словарь YAML")
    return data


def diff_params(before, after, path=""):
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(before.keys() | after.keys(), key=str):
            child = f"{path}.{key}" if path else str(key)
            yield from diff_params(before.get(key, MISSING), after.get(key, MISSING), child)
    elif isinstance(before, list) and isinstance(after, list):
        for index in range(max(len(before), len(after))):
            left = before[index] if index < len(before) else MISSING
            right = after[index] if index < len(after) else MISSING
            yield from diff_params(left, right, f"{path}[{index}]")
    elif before != after or isinstance(before, bool) != isinstance(after, bool):
        yield {
            "path": path, "before": None if before is MISSING else before,
            "after": None if after is MISSING else after,
            "before_present": before is not MISSING, "after_present": after is not MISSING,
        }


def param_diffs(reference, params, worktree):
    try:
        baseline = load_params(reference)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        return {"reference": str(reference), "entries": [], "warning": str(exc)}
    entries = []
    for path in params:
        entry = {"params": path_label(path, worktree), "changes": []}
        try:
            entry["changes"] = list(diff_params(baseline, load_params(path)))
        except (OSError, ValueError, yaml.YAMLError, RecursionError) as exc:
            entry["warning"] = str(exc)
        entries.append(entry)
    return {"reference": str(reference), "entries": entries, "warning": None}


def invoke_gate(script, scratch, name, env, ids, *args):
    output = scratch / name
    executed = subprocess.run(
        [sys.executable, "-B", str(script), *map(str, args), "--out", str(output)],
        cwd=scratch, env=env, stdin=subprocess.DEVNULL, capture_output=True, check=False,
    )
    result = {"returncode": executed.returncode, "report": name if output.is_file() else None}
    try:
        gates = read_json(output)["gates"]
        rows = {}
        for gate in gates:
            row = {field: gate[field] for field in ("status", "value", "unit")}
            if gate["id"] == "G-CYCLE":
                row["rms_power_kW"] = gate["details"].get("rms_power_kW")
            if "error" in gate["details"]:
                row["error"] = gate["details"]["error"]
            rows[gate["id"]] = row
        if rows.keys() != set(ids) or len(rows) != len(gates):
            raise ValueError(f"ожидались гейты {', '.join(ids)}")
        return {**result, "gates": rows}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        stderr = executed.stderr.decode("utf-8", errors="replace").strip()
        return {**result, "gates": {}, "error": stderr or str(exc)}


def calc_source(control, worktree, env, scratch, base):
    local = git(worktree, env, "status", "--porcelain=v1", "--no-renames", "-z",
                "--untracked-files=all", "--", "ops/gates")
    committed = git(worktree, env, "diff", "--name-only", "--no-ext-diff", "--no-textconv",
                    f"{base}...HEAD", "--", "ops/gates")
    if local or committed:
        criteria = scratch / "design_criteria.yaml"
        criteria.write_bytes(git(control, env, "show", f"{MAIN}:{CRITERIA}"))
        return "worktree", worktree / "ops/gates/calc_gates.py", criteria

    snapshot = scratch / "main"
    archive = git(control, env, "archive", "--format=zip", MAIN, "--",
                  "ops/gates/*.py", PARAMS_SCHEMA, CRITERIA)
    with ZipFile(BytesIO(archive)) as files:
        files.extractall(snapshot)
    return "main", snapshot / "ops/gates/calc_gates.py", snapshot / CRITERIA


def one_line(value):
    if value is None:
        return "—"
    if isinstance(value, str):
        return " ".join(value.split())
    return " ".join(json.dumps(value, ensure_ascii=False, default=str, separators=(",", ":")).splitlines())


def table_cell(value):
    return one_line(value).replace("|", "&#124;")


def gate_line(result):
    if "error" in result:
        return f"ERROR · {one_line(result['error'])}"
    parts = [f"{name} {gate['status']}" for name, gate in result["gates"].items()]
    if cycle := result["gates"].get("G-CYCLE"):
        parts.append(f"G-CYCLE value={one_line(cycle['value'])} {cycle['unit']}".rstrip())
        parts.append(f"rms_power_kW={one_line(cycle['rms_power_kW'])}")
    return " · ".join(parts)


def diff_lines(diff):
    if diff["warning"]:
        return [f"- WARN · {one_line(diff['warning'])}"]
    lines = []
    for entry in diff["entries"]:
        if entry.get("warning"):
            lines.append(f"- {entry['params']} · WARN · {one_line(entry['warning'])}")
        for change in entry["changes"]:
            before, after = (
                json.dumps(change[side], ensure_ascii=False, default=str)
                if change[f"{side}_present"] else "∅" for side in ("before", "after")
            )
            lines.append(f"- {entry['params']} · {change['path']}: {before} → {after}")
    return lines or ["- Изменённых ключей нет."]


def render(summary):
    meta = summary["meta"]
    fields = " · ".join(f"{key}={one_line(meta[key])}" for key in META_FIELDS)
    if summary["quota"]:
        fields += " · **QUOTA**"
    scope = summary["scope"]
    scope_row = scope["gates"].get("G-SCOPE", {})
    scope_detail = scope_row.get("error") or scope.get("error")
    scope_line = f"G-SCOPE {scope_row.get('status', 'ERROR')}"
    if scope_detail:
        scope_line += f" · {one_line(scope_detail)}"
    elif scope_row.get("value") is not None:
        scope_line += f" · {one_line(scope_row['value'])} {scope_row['unit']}"
    lines = [f"# {summary['task']} · {one_line(Path(summary['run']).name)}", "", f"- {fields}", f"- {scope_line}"]
    for kind, title in (("changed", "Изменено"), ("untracked", "Новых")):
        counts = summary["git_status"][kind]
        ordered = sorted(counts, key=lambda path: (-counts[path], path))
        groups = [f"{one_line(path)} {counts[path]}" for path in ordered[:8]]
        if len(ordered) > 8:
            groups.append(f"ещё {len(ordered) - 8} каталогов в summary.json")
        lines.append(f"- {title} {sum(counts.values())}" + (" · " + ", ".join(groups) if groups else ""))
    if summary["base_fallback"]:
        lines.append("- WARN · нет base_commit в meta.json, использован main.")

    report = summary["report"]
    lines.append("")
    if report["warning"]:
        lines += ["## Отчёт", "", f"WARN · {report['warning']}", ""]
        lines += [f"> {line}" if line else ">" for line in report["lines"]]
    else:
        lines += report["lines"][:12]
        if len(report["lines"]) > 12:
            lines.append("Остальные строки блока в summary.json.")

    calc = summary["calc"]
    gate_rows = [
        f"- {entry['params']} · {gate_line(entry)}" + (" · файл отсутствует" if entry["missing"] else "")
        for entry in calc["entries"]
    ]
    source = f" ({calc['source']})" if calc["source"] else ""
    sections = [
        (["", f"## Расчётные гейты{source}", ""], gate_rows or ["- Нет входных params."], SUMMARY_LINES),
    ]
    acceptance = summary["acceptance"]
    header = ["", "## Acceptance", ""]
    if acceptance["warning"]:
        rows = [f"- WARN · {one_line(acceptance['warning'])}"]
    elif acceptance["entries"]:
        header += ["| Критерий | Значение | Предел | Статус |", "| --- | --- | --- | --- |"]
        rows = [
            f"| {table_cell(key)} | {table_cell(entry.get('value'))} | {table_cell(entry.get('limit'))} "
            f"| {'PASS' if entry['pass'] else 'FAIL'} |"
            for key, entry in acceptance["entries"].items()
        ]
    else:
        rows = ["- Критериев в acceptance нет."]
    sections.append((header, rows, SUMMARY_LINES))
    if summary["params_diff"] is not None:
        sections.append((["", "## Diff params", ""], diff_lines(summary["params_diff"]), DIFF_LINES))

    # Reserve one row per section and share the remaining rows across sections.
    budgets = [1] * len(sections)
    free = SUMMARY_LINES - len(lines) - sum(len(header) + 1 for header, _, _ in sections)
    while free > 0:
        available = [i for i, (_, rows, limit) in enumerate(sections) if budgets[i] < min(len(rows), limit)]
        if not available:
            break
        for index in available[:free]:
            budgets[index] += 1
            free -= 1
    for (header, rows, _), budget in zip(sections, budgets):
        lines += header
        row_count = len(rows)
        rows = [" ".join(row.splitlines()) for row in rows[:budget]]
        if budget < row_count:
            marker = f"Остальные строки ({row_count - budget + 1}) в summary.json."
            if header[-1].startswith("|"):
                marker = f"| {marker} | | | |"
            lines += rows[:budget - 1] + [marker]
        else:
            lines += rows
    return "\n".join(lines) + "\n"


def summarize(args, root):
    env = git_env()
    first = records(git(root, env, "worktree", "list", "--porcelain", "-z"))[0]
    control = Path(first.removeprefix("worktree ")).resolve()
    task = args.task
    worktree = (args.worktree or Path("E:/Projects/REV-wt") / task).resolve(strict=True)
    if args.run is None:
        runs = (control / "ops" / "runs" / task).glob("*/meta.json")
        run = max((path.parent for path in runs), default=None)
        if run is None:
            raise ValueError(f"{task}: в {control / 'ops' / 'runs' / task} нет прогонов с meta.json")
    else:
        run = args.run.resolve(strict=True)
    meta, quota = metadata(run)
    if meta.get("task_id", task) != task:
        raise ValueError(f"{run}: meta.json относится к {meta['task_id']}")
    base = args.base or meta.get("base_commit")
    card_path = control / "ops" / "tasks" / f"{task}.yaml"
    if not card_path.is_file():
        card_path = worktree / "TASK.md"
    card = read_card(card_path, task)
    params = paths_for_params(worktree, task, card, args.params)
    report = report_excerpt(run_deliverable(run, worktree, "report.md"))
    acceptance = acceptance_result(run_deliverable(run, worktree, "metrics.json"))
    differences = param_diffs(args.ref_params.resolve(), params, worktree) if args.ref_params else None
    out = (args.out or control / "ops" / "reports" / task / "gk_summary").resolve()
    out.mkdir(parents=True, exist_ok=True)

    with TemporaryDirectory(prefix="gk-", suffix=".tmp", dir=out) as directory:
        scratch = Path(directory)
        # Git status and G-SCOPE can run the LFS clean filter even with index locking disabled.
        add_git_config(env, {"lfs.storage": scratch / "lfs", "core.fsmonitor": "false"})
        revision = git(worktree, env, "rev-parse", "--verify", "--end-of-options",
                       f"{base or MAIN}^{{commit}}").decode().strip()
        status = records(git(worktree, env, "status", "--porcelain=v1", "--no-renames",
                             "--untracked-files=all", "-z"))
        scope = invoke_gate(root / "ops/gates/scope_gate.py", scratch, "scope_gate.json",
                            env, ("G-SCOPE",), "--worktree", worktree, "--task", card_path,
                            "--base", revision, "--meta", run / "meta.json")
        calc = {"source": None, "entries": []}
        if params:
            calc["source"], script, criteria = calc_source(control, worktree, env, scratch, revision)
            declared = card.get("gates", [])
            ids = [gate for gate in CALC_GATES if gate in declared] or CALC_GATES
            for index, path in enumerate(params, start=1):
                result = invoke_gate(
                    script, scratch, f"calc_gates.{index:02d}.json", env, ids,
                    "--params", path, "--criteria", criteria, "--gates", ",".join(ids),
                )
                calc["entries"].append({"params": path_label(path, worktree), "missing": not path.is_file(), **result})

        summary = {
            "task": task, "run": str(run), "worktree": str(worktree), "base_commit": revision,
            "base_fallback": not base, "meta": {key: meta.get(key) for key in META_FIELDS}, "quota": quota,
            "report": report, "acceptance": acceptance, "scope": scope, "calc": calc,
            "params_diff": differences, "git_status": status_counts(status),
        }
        markdown = render(summary)
        for result in [scope, *calc["entries"]]:
            if result["report"]:
                name = result["report"]
                (scratch / name).replace(out / name)
        (scratch / "summary.md").write_text(markdown, encoding="utf-8", errors="backslashreplace", newline="\n")
        payload = json.dumps(summary, ensure_ascii=False, indent=2, default=str) + "\n"
        (scratch / "summary.json").write_text(payload, encoding="utf-8", errors="backslashreplace", newline="\n")
        for name in ("summary.json", "summary.md"):
            (scratch / name).replace(out / name)
    return markdown


def main(argv=None, *, root=ROOT):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", required=True)
    parser.add_argument("--worktree", type=Path)
    parser.add_argument("--run", type=Path)
    parser.add_argument("--base")
    parser.add_argument("--params", type=Path, nargs="+", action="extend", help="Replace auto-discovered params")
    parser.add_argument("--ref-params", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    if not re.fullmatch(r"T-[\w.-]+", args.task, re.ASCII):
        parser.error("--task: expected a REV task ID")
    try:
        markdown = summarize(args, root)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    # Keep redirected stdout byte-for-byte identical to summary.md, including on Windows.
    sys.stdout.buffer.write(markdown.encode("utf-8", errors="backslashreplace"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
