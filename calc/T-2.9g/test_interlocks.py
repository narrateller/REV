"""Check every inherited and T-2.9g mutation on the release artifacts."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import pytest

from check_circuit import CIRCUIT, INTERLOCKS, ROOT, check, inherited, specs
from release import save_yaml
from round2_cycle import read_yaml
from safety_checks import mutate

CIRCUIT_DATA = read_yaml(CIRCUIT)
LOGIC = read_yaml(INTERLOCKS)
PARAMS = read_yaml(LOGIC["reference"])
SOURCES = inherited.load_sources()
MUTATIONS = specs(PARAMS)


def test_release_circuit():
    report = check(CIRCUIT_DATA, LOGIC, PARAMS, SOURCES)
    assert report["passed"], report


@pytest.mark.parametrize("spec", MUTATIONS, ids=[spec[0] for spec in MUTATIONS])
def test_each_interlock_mutation(spec):
    model, logic = mutate(CIRCUIT_DATA, LOGIC, spec)
    result = check(model, logic, PARAMS, SOURCES)
    assert not result["passed"], spec[0]
    if spec[0] in {"remove_close_orifice", "oversize_close_orifice", "shunt_close_orifice"}:
        assert any("t_close=" in diagnostic for diagnostic in result["safety_errors"])


def test_cli():
    here = Path(__file__).resolve().parent
    with TemporaryDirectory(prefix="test_interlocks_", dir=here) as directory:
        output = Path(directory) / "status.json"
        altered = Path(directory) / "bad.yaml"
        fault = next(spec for spec in MUTATIONS if spec[0] == "BD_without_level_interlock")
        _, logic = mutate(CIRCUIT_DATA, LOGIC, fault)
        save_yaml(altered, logic)
        for path, code in ((INTERLOCKS, 0), (altered, 1)):
            run = subprocess.run([sys.executable, "-X", "utf8", "-B", str(here / "check_circuit.py"),
                                  "--circuit", str(CIRCUIT), "--interlocks", str(path), "--out", str(output)],
                                 cwd=ROOT, capture_output=True, encoding="utf-8")
            assert run.returncode == code, run.stdout + run.stderr
            result = json.loads(output.read_text(encoding="utf-8"))["circuit"]
            assert result["passed"] == (code == 0)
