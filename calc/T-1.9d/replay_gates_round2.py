"""Run each frozen v7 input twice and verify both byte identity and PASS."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import gettempdir

ROOT = Path.cwd()
WORK = Path(gettempdir()) / "rev-t19d" / "gates"
PARAMS = {
    "baseline.90": "calc/T-1.9c/params/params.p180m37.s37.lc40.yaml",
    "a2-0_base.90": "calc/T-1.9d/params/params.a2-0_base.yaml",
    "a2-0_base.160": "calc/T-1.9d/params/params.a2-0_base.160.yaml",
}
CRITERIA = "ops/criteria/design_criteria.yaml"
GATES = ("G-PFACE", "G-DOSE", "G-CYCLE")


def run(item):
    tag, params = item
    copies = []
    for attempt in (1, 2):
        output = WORK / f"{tag}.{attempt}.json"
        subprocess.run([sys.executable, "-B", "-m", "ops.gates.calc_gates",
                        "--params", params, "--criteria", CRITERIA, "--gates", ",".join(GATES),
                        "--out", str(output)], cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
        copies.append(output.read_bytes())
    proof = json.loads(copies[0])
    statuses = {row["id"]: row["status"] for row in proof["gates"]}
    by_density = {
        row["bulk_density_kg_m3"]: dict(s=row["cycle_s"], status=row["status"])
        for row in proof["gates"][-1]["details"]["feed_overlap_by_density"]}
    assert statuses == dict.fromkeys(GATES, "PASS")
    assert set(by_density) == {90, 160}
    assert all(value["status"] == "PASS" for value in by_density.values())
    assert proof["criteria_version"] == 7
    assert copies[0] == copies[1]
    reference = ROOT / f"gates.t19d.{tag}.json"
    return tag, dict(params=params, criteria_version=proof["criteria_version"], statuses=statuses,
                     cycle_by_density=by_density, sha256=[sha256(copy).hexdigest() for copy in copies],
                     identical=copies[0] == copies[1], matches_worktree=copies[0] == reference.read_bytes())


def main():
    WORK.mkdir(exist_ok=True, parents=True)
    inputs = [ROOT / path for path in (CRITERIA, *PARAMS.values())]
    inputs.extend(sorted((ROOT / "ops/gates").rglob("*.py")))
    before = {path: sha256(path.read_bytes()).hexdigest() for path in inputs}
    with ThreadPoolExecutor(max_workers=3) as executor:
        proof = dict(executor.map(run, PARAMS.items()))
    assert all(sha256(path.read_bytes()).hexdigest() == value for path, value in before.items())
    (WORK / "proof.json").write_text(json.dumps(proof, indent=2)+"\n", encoding="utf-8")
    print(json.dumps(proof))


if __name__ == "__main__":
    main()
