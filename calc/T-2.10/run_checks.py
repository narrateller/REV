"""Rebuild twice, run the released gates, and publish the T-2.10 handoff."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

import yaml

from mass_ledger import read_json, write_json


ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
CAD = ROOT / "cad/T-2.10"
LAYOUT = ROOT / "design/layout.a20.yaml"
CRITERIA = "ops/criteria/design_criteria.yaml"
GEOM = "ops/gates/geom_gates.py"
GEOM_REPORT = ROOT / "gates.t210.geom.json"
BASE_PARAMS = ROOT / "calc/T-1.9e/params"
FREECAD = os.environ.get("REV_FREECADCMD", "E:/Tools/FreeCAD-1.1/bin/freecadcmd.exe")
PYTHON = os.environ.get("REV_PYTHON", sys.executable)


def portable(path):
    return path.relative_to(ROOT).as_posix()


def load_yaml(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def call(args, *, env=None, codes=(0,), timeout=180):
    run = subprocess.run([str(arg) for arg in args], cwd=ROOT, env=env, encoding="utf-8",
                         errors="replace", timeout=timeout, capture_output=True)
    if run.returncode not in codes:
        raise RuntimeError(f"{args}: exit {run.returncode}\n{run.stdout[-1600:]}\n{run.stderr[-2000:]}")
    return run.returncode


def setup_freecad(work):
    startup = work / "runtime.py"
    startup.write_text("import sys\nsys.dont_write_bytecode = True\n",
                       encoding="utf-8", newline="\n")
    return [FREECAD, "--user-cfg", work / "user.cfg", startup]


def build_and_compare(freecad, work, env):
    oil = work / "oil.json"
    motion = work / "motion.json"
    env.update(REV_T210_MOVE_JSON=str(motion), REV_T210_OIL_JSON=str(oil))
    tracked = [CAD / "bodies.json", HERE / "results.json"]
    hashes = []
    for iteration in (1, 2):
        call([*freecad, "cad/T-2.10/build_skeleton.py"], env=env)
        call([*freecad, "calc/T-2.10/pressurized_volume.py"], env=env)
        call([PYTHON, "-B", "calc/T-2.10/mass_ledger.py", "--oil", oil, "--motion", motion], env=env)
        hashes.append({portable(path): digest(path) for path in tracked})
        if iteration == 1:
            first = {path: path.read_bytes() for path in tracked}
        print(f"CAD, oil and ledger pass {iteration}/2", flush=True)
    return {"runs": hashes, "byte_identical": all(first[path] == path.read_bytes() for path in tracked)}


def geometry(freecad, env):
    env["REV_GATE_ARGS"] = json.dumps({
        "model": "cad/T-2.10/skeleton_A20.FCStd", "roles": "cad/T-2.10/roles.yaml",
        "poses": "cad/T-2.10/poses.yaml", "criteria": CRITERIA, "out": portable(GEOM_REPORT),
    })
    code = call([*freecad, GEOM], env=env, codes=(0, 1))
    report = read_json(GEOM_REPORT)
    return report, {"exit_code":code, "args":json.loads(env["REV_GATE_ARGS"]),
                    "freecad_version":report["freecad_version"], "criteria_version":report["criteria_version"],
                    "statuses":{row["id"]:row["status"] for row in report["gates"]}}


def cap_dead_copy(src, dst, cap_dead_L):
    before_bytes = src.read_bytes()
    before = before_bytes.decode("utf-8")
    after, count = re.subn(r"(?m)^(    cap_dead_L: )[^\r\n]+", lambda match: match[1]+str(cap_dead_L), before)
    if count != 1:
        raise ValueError(f"{src}: expected one cap_dead_L")
    original, changed = yaml.safe_load(before), yaml.safe_load(after)
    original["cycle_model"]["oil"]["cap_dead_L"] = cap_dead_L
    if original != changed:
        raise ValueError(f"{dst}: changed a field outside cycle_model.oil.cap_dead_L")
    dst.write_bytes(after.encode("utf-8"))
    return {"base":portable(src), "only_changed":"cycle_model.oil.cap_dead_L",
            "base_sha256":sha256(before_bytes).hexdigest(), "params_sha256":digest(dst)}


def cycle_report(params_arg, output_arg, density, code):
    report = read_json(ROOT / output_arg)
    gates = {row["id"]:row for row in report["gates"]}
    cycle = gates["G-CYCLE"]
    details = cycle["details"]
    cases = {int(case["bulk_density_kg_m3"]):case for case in details.get("feed_overlap_by_density", [])}
    unload = details.get("decompression", {})
    return {
        "input":str(params_arg), "output":str(output_arg), "exit_code":code,
        "out_sha256":digest(ROOT/output_arg),
        "criteria_version":report["criteria_version"], "criteria_sha256":report["criteria_sha256"],
        "statuses":{name:row["status"] for name,row in gates.items()}, "cycle_s":cases.get(density, {}).get("cycle_s"),
        "physical_min_unload_s":unload.get("physical_min_unload_s"), "unload_s_input":unload.get("unload_s_input"),
        "cycle_reason":details.get("reason"),
        "rms_kW":cases.get(density, {}).get("rms_kW", details.get("rms_power_kW")),
        "peak_kW":cases.get(density, {}).get("peak_kW", details.get("peak_drive_power_kW")),
        "installed_kW":details.get("installed_kW", details.get("installed_power_kW")),
        "criteria_checks":details.get("checks", {}),
    }


def hydraulic_gate(params_arg, output_arg, density, env):
    code = call([PYTHON, "-B", "-m", "ops.gates.calc_gates", "--params", params_arg, "--criteria", CRITERIA,
                 "--gates", "G-PFACE,G-DOSE,G-CYCLE", "--out", output_arg], env=env, codes=(0, 1), timeout=2100)
    return cycle_report(params_arg, output_arg, density, code)


def hydraulic_cases(results, env):
    volume = results["volume"]
    cap_dead_L = volume["cap_dead_with_frame_compliance_L"]
    params_dir = HERE / "params"
    params_dir.mkdir(exist_ok=True)
    outputs = {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        for density in (90,160):
            suffix = "" if density==90 else ".160"
            source = BASE_PARAMS / f"params.a2-0_base{suffix}.yaml"
            dest = params_dir / f"params.a20_skeleton{suffix}.yaml"
            audit = cap_dead_copy(source, dest, cap_dead_L)
            output = f"gates.t210.skeleton.{density}.json"
            outputs[str(density)] = (
                audit, pool.submit(hydraulic_gate, portable(dest), output, density, env))
        return {density:{"copy_audit":audit, **future.result()} for density,(audit,future) in outputs.items()}


def main():
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    with TemporaryDirectory(prefix="rev-t210-check-") as directory:
        work = Path(directory)
        call([PYTHON, "-B", "calc/T-2.10/make_layout.py"], env=env)
        freecad = setup_freecad(work)
        repeated = build_and_compare(freecad, work, env)
        report, geom_check = geometry(freecad, env)
        print("Geometry " + ", ".join(f"{key} {value}" for key,value in geom_check["statuses"].items()), flush=True)
        results = read_json(HERE / "results.json")
        hydraulic = hydraulic_cases(results, env)
    publish_checked(repeated, report, geom_check, results, hydraulic)


def publish_checked(repeated, report, geom_check, results, hydraulic):
    from write_report import publish

    criteria_hash = digest(ROOT / CRITERIA)
    if report["criteria_version"] != 7 or report["criteria_sha256"] != criteria_hash:
        raise ValueError("Geometry result is not based on the released v7 criteria")
    if any(entry["criteria_version"]!=7 or entry["criteria_sha256"]!=criteria_hash
           for entry in hydraulic.values()):
        raise ValueError("Hydraulic result is not based on the released v7 criteria")
    for entry in hydraulic.values():
        audit = entry["copy_audit"]
        if digest(ROOT/entry["input"])!=audit["params_sha256"] or digest(ROOT/audit["base"])!=audit["base_sha256"]:
            raise ValueError(f"{entry['input']}: parameters changed after the gate")
    model_kg = next(row["value"] for row in report["gates"] if row["id"]=="G-MASS")
    if not math.isclose(model_kg, results["mass"]["mass_skeleton_kg"], rel_tol=1e-12):
        raise ValueError("FCStd gate mass and the body ledger differ")
    checks = {
        "repeatability":dict(repeated, commands={
            "cad/T-2.10/build_skeleton.py":[0,0], "calc/T-2.10/pressurized_volume.py":[0,0],
            "calc/T-2.10/mass_ledger.py":[0,0],
        }), "geometry":geom_check, "hydraulics":hydraulic,
        "criteria_sha256":criteria_hash,
        "python_version":sys.version.split()[0],
        "fcstd_sizes_B":{path.name:path.stat().st_size for path in sorted(CAD.glob("*.FCStd"))},
    }
    publish(load_yaml(LAYOUT), load_yaml(ROOT/CRITERIA)["criteria"], report, results, hydraulic, checks)
    print("Published report.md, metrics.json and self_check.json", flush=True)


if __name__ == "__main__":
    main()
