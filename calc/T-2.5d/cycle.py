"""Run the project gates on the water-cooled A110 and sensitivity cases."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys

import yaml


ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "calc/T-2.5d"
OUTPUT = ROOT
CRITERIA = "ops/criteria/design_criteria.yaml"


def read(path):
    return yaml.safe_load(Path(path).read_text(encoding="utf-8-sig"))


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write(path, data):
    Path(path).write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")


def write_json(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def configure(density_kg_m3, description, rpm, installed_kW, pilot_cm3_rev, priority_dp_bar):
    suffix = "" if density_kg_m3 == 90 else ".160"
    params = read(ROOT / f"calc/T-2.9h/params/params.a_std{suffix}.yaml")
    params["description"] = f"T-2.5d, round 2, A110, {density_kg_m3} кг/м³. {description}"
    cycle = params["cycle_model"]
    cycle["pump"].update(motor_rpm=rpm, rated_motor_rpm=rpm)
    cycle["pilot"].update(tandem_displacement_cm3_rev=pilot_cm3_rev, tandem_rpm=rpm,
                          control_source="Hengyuhang 1PU1F+1PUF на K01, адаптер открыт")
    params["drive"]["installed_kW"] = installed_kW
    sequence = cycle["sequence"]
    if priority_dp_bar is None:
        del sequence["tail_oil_priority"]
    else:
        sequence["tail_oil_priority"]["hardware"].update(
            pressure_drop_bar=priority_dp_bar,
            source="Hengli 2FRM16, PDF 4–5, 5–12 бар минимальный перепад A→B. "
                   "Модель эквивалента PRI с ISO 7368 DN25; паспорт узла CF/EF открыт.")
    return params


def gate(script, arguments, out):
    command = [sys.executable, "-B", f"ops/gates/{script}.py", *arguments,
               "--criteria", CRITERIA, "--out", str(Path(out).relative_to(ROOT))]
    run = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    data = read_json(out)
    if run.returncode not in (0, 1, 2) or not data["gates"]:
        raise RuntimeError(f"{command}: {run.returncode}\n{run.stdout}\n{run.stderr}")
    return {"exit_code": run.returncode, "artifact": str(Path(out).relative_to(ROOT)),
            "overall": data["overall"], "gates": data["gates"]}


def run_cycles(sources, installed_kW):
    spec = sources["round_2"]
    rpm = spec["motor"]["screening_rpm"]
    drop_bar = spec["priority"]["applied_dp_bar"]
    pilot_cm3_rev = spec["through_drive"]["tandem_cm3_rev"]
    scenarios = {
        "": ("ESQ: 1470 об/мин по старому шильдику семейства, паспорт IM2001 открыт; PRI 12 бар", rpm, drop_bar),
        ".no_priority": ("Без приоритета, штатное совмещение фаз", rpm, None),
        ".iek": ("IEK DRIVE АИР200M4 IM2081, PRI 12 бар", sources["cycle_screen"]["iek_rpm"], drop_bar),
        ".elmash": ("ЭЛМАШ АИР200M4 IM2081, PRI 12 бар", sources["cycle_screen"]["elmash_rpm"], drop_bar),
        ".esq1460": ("Чувствительность ESQ 1460 об/мин, PRI 12 бар", spec["motor"]["sensitivity_rpm"], drop_bar),
    }
    jobs = {}
    for suffix, (description, speed_rpm, dp_bar) in scenarios.items():
        for density_kg_m3 in (90, 160):
            label = f"a110{suffix}" + (".160" if density_kg_m3 == 160 else "")
            path = WORK / "params" / f"params.{label}.yaml"
            write(path, configure(density_kg_m3, description, speed_rpm, installed_kW, pilot_cm3_rev, dp_bar))
            jobs[label] = path

    def evaluate(job):
        label, path = job
        return label, gate("calc_gates", ["--params", path.relative_to(ROOT).as_posix()],
                           OUTPUT / f"gates.t25d.{label}.json")

    with ThreadPoolExecutor(max_workers=4) as pool:
        return dict(pool.map(evaluate, jobs.items()))


if __name__ == "__main__":
    from heat import calculate
    sources = read(WORK / "sources.yaml")
    run_cycles(sources, calculate(sources)["installed_kW"])
