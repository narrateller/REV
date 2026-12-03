"""Run study.py again and compare the required JSON files byte for byte."""
import hashlib
import subprocess
import sys

from round2_cycle import HERE, ROOT, write_json
from study import DIAG

FILES = (
    "calc/T-2.9g/results.json",
    "gates.t29g_cover.json",
    "gates.t29g_budget.json",
    "checks.pilot.cover.json",
    "checks.pilot.budget.json",
    "checks.trf.json",
)


def sha256(contents):
    return hashlib.sha256(contents).hexdigest()


def main():
    before = {name: (ROOT/name).read_bytes() for name in FILES}
    subprocess.run([sys.executable, "-X", "utf8", "-B", "-u", str(HERE/"study.py")], cwd=ROOT, check=True)
    after = {name: (ROOT/name).read_bytes() for name in FILES}
    comparison = {
        name: dict(first_sha256=sha256(before[name]), second_sha256=sha256(after[name]),
                   identical=before[name] == after[name])
        for name in FILES
    }
    write_json(DIAG/"reproducibility.json", comparison)
    assert all(row["identical"] for row in comparison.values())
    print("Both runs produced identical bytes for", len(comparison), "files.")


if __name__ == "__main__":
    main()
