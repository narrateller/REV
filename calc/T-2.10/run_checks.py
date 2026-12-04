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
BASE_PARAMS = ROOT / "calc/T-1.9d/params"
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
        "criteria_version":report["criteria_version"], "criteria_sha256":report["criteria_sha256"],
        "statuses":{name:row["status"] for name,row in gates.items()}, "cycle_s":cases.get(density, {}).get("cycle_s"),
        "physical_min_unload_s":unload.get("physical_min_unload_s"), "unload_s_input":unload.get("unload_s_input"),
        "cycle_reason":details.get("reason"),
    }


def hydraulic_gate(params_arg, output_arg, density, env):
    code = call([PYTHON, "-B", "-m", "ops.gates.calc_gates", "--params", params_arg, "--criteria", CRITERIA,
                 "--gates", "G-PFACE,G-DOSE,G-CYCLE", "--out", output_arg], env=env, codes=(0, 1), timeout=900)
    return cycle_report(params_arg, output_arg, density, code)


def baseline(source, density, env):
    output = f"gates.t210.base.{density}.json"
    if "--replay-base" in sys.argv[1:]:
        result = hydraulic_gate(portable(source), output, density, env)
        provenance = "replayed"
    else:
        # Round 1 already executed these same immutable inputs. The measured
        # skeleton cases below still run from scratch on both parameter files.
        result = cycle_report(portable(source), output, density, 0)
        provenance = "round_1"
    expected = read_json(ROOT/"calc/T-1.9d/gate_replay.json")["runs"][0]["gate_sha256"][f"a2-0_base.{density}"]
    actual = digest(ROOT/output)
    if actual!=expected:
        raise ValueError(f"{output}: baseline report differs from the accepted T-1.9d replay")
    return dict(result, provenance=provenance, sha256=actual, matches_T19d_replay=True)


def hydraulic_cases(results, env, work):
    volume = results["volume"]
    base_cap_L = volume["cap_dead_base_L"]
    geometry_L = volume["V_out_L_method2"] + volume["unswept_bore_L"]
    effective_L = geometry_L + volume["compliance"]["V_comp_L"]
    params_dir = HERE / "params"
    params_dir.mkdir(exist_ok=True)
    limits = {"base_L":base_cap_L, "geometry_L":geometry_L, "with_compliance_L":effective_L}
    with ThreadPoolExecutor(max_workers=2) as pool:
        cases = {}
        for density in (90, 160):
            suffix = "" if density==90 else ".160"
            source = BASE_PARAMS / f"params.a2-0_base{suffix}.yaml"
            dst = params_dir / f"params.a20_skeleton{suffix}.yaml"
            audit = cap_dead_copy(source, dst, effective_L)
            cases[density] = {
                "base":pool.submit(baseline, source, density, env),
                "skeleton":pool.submit(hydraulic_gate, portable(dst), f"gates.t210.skeleton.{density}.json", density, env),
                "audit":audit,
            }
        source = BASE_PARAMS / "params.a2-0_base.yaml"
        geometry_only = work / "params.geometry_only.yaml"
        cap_dead_copy(source, geometry_only, geometry_L)
        sensitivity = pool.submit(hydraulic_gate, geometry_only, work / "geometry_only.json", 90, env)
        outputs = {str(density):{"base":case["base"].result(), "skeleton":case["skeleton"].result(),
                                 "cap_dead_copy":case["audit"]} for density, case in cases.items()}
        sensitivity = sensitivity.result()
    for key in ("input", "output"):
        sensitivity.pop(key)
    return {"cap_dead_L":limits, "by_density_kg_m3":outputs, "geometry_only_at_90":sensitivity}


def main():
    from write_report import publish

    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    with TemporaryDirectory(prefix="rev-t210-check-") as directory:
        work = Path(directory)
        if "--refresh-layout" in sys.argv[1:]:
            call([PYTHON, "-B", "calc/T-2.10/make_layout.py"], env=env)
        freecad = setup_freecad(work)
        repeated = build_and_compare(freecad, work, env)
        report, geom_check = geometry(freecad, env)
        print("Geometry " + ", ".join(f"{key} {value}" for key,value in geom_check["statuses"].items()), flush=True)
        results = read_json(HERE / "results.json")
        hydraulic = hydraulic_cases(results, env, work)
    criteria_hash = digest(ROOT / CRITERIA)
    if report["criteria_version"] != 7 or report["criteria_sha256"] != criteria_hash:
        raise ValueError("Geometry result is not based on the released v7 criteria")
    if any(entry["criteria_version"]!=7 or entry["criteria_sha256"]!=criteria_hash
           for cases in hydraulic["by_density_kg_m3"].values() for name,entry in cases.items()
           if name in {"base", "skeleton"}):
        raise ValueError("Hydraulic result is not based on the released v7 criteria")
    model_kg = next(row["value"] for row in report["gates"] if row["id"]=="G-MASS")
    if not math.isclose(model_kg, results["mass"]["mass_skeleton_kg"], rel_tol=1e-12):
        raise ValueError("FCStd gate mass and the body ledger differ")
    checks = {
        "repeatability":repeated, "geometry":geom_check, "hydraulics":hydraulic,
        "criteria_sha256":criteria_hash,
        "python_version":sys.version.split()[0],
        "fcstd_sizes_B":{path.name:path.stat().st_size for path in sorted(CAD.glob("*.FCStd"))},
    }
    publish(load_yaml(LAYOUT), load_yaml(ROOT/CRITERIA)["criteria"], report, results, hydraulic, checks)
    print("Published report.md, metrics.json and self_check.json", flush=True)


if __name__ == "__main__":
    main()
