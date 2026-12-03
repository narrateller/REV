"""Exercise every circuit mutation and the circuit check CLI."""
import json
import subprocess
import sys
from tempfile import TemporaryDirectory
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "T-2.9c"))

from check_circuit import CIRCUIT, INTERLOCKS, ROOT, HERE, check, load_sources, read_yaml
from safety_checks import mutate, mutation_specs
from revision_checks import CASES
from zsf_checks import CASES as ZSF_CASES


CIRCUIT_DATA = read_yaml(CIRCUIT)
LOGIC = read_yaml(INTERLOCKS)
PARAMS = read_yaml(ROOT / LOGIC["reference"])
SOURCES = load_sources()
MUTATIONS = mutation_specs(PARAMS) + CASES + ZSF_CASES


def test_base_circuit():
    assert check(CIRCUIT_DATA, LOGIC, PARAMS, SOURCES)["passed"]


@pytest.mark.parametrize("spec", MUTATIONS, ids=[spec[0] for spec in MUTATIONS])
def test_each_interlock_mutation(spec):
    model, logic = mutate(CIRCUIT_DATA, LOGIC, spec)
    result = check(model, logic, PARAMS, SOURCES)
    assert not result["passed"], spec[0]
    if spec[0] in {"remove_close_orifice", "oversize_close_orifice", "shunt_close_orifice"}:
        assert any("t_close=" in diagnostic for diagnostic in result["safety_errors"])


def test_cli():
    with TemporaryDirectory(prefix="test_interlocks_", dir=Path(__file__).resolve().parent) as directory:
        directory = Path(directory)
        output = directory / "status.json"
        altered = directory / "bad.yaml"
        fault = next(spec for spec in ZSF_CASES if spec[0] == "return_without_open_feedback")
        _, logic = mutate(CIRCUIT_DATA, LOGIC, fault)
        altered.write_text(yaml.safe_dump(logic, allow_unicode=True), encoding="utf-8")
        for interlocks, exit_code in ((INTERLOCKS, 0), (altered, 1)):
            run = subprocess.run([
                sys.executable, str(HERE / "check_circuit.py"), "--circuit", str(CIRCUIT),
                "--interlocks", str(interlocks), "--out", str(output),
            ], check=False, capture_output=True, text=True, encoding="utf-8")
            assert run.returncode == exit_code, run.stdout + run.stderr
            result = json.loads(output.read_text(encoding="utf-8"))["circuit"]
            assert result["passed"] == (exit_code == 0)


if __name__ == "__main__":
    test_base_circuit()
    for case in MUTATIONS:
        test_each_interlock_mutation(case)
    test_cli()
    print(f"PASS: {len(MUTATIONS)} mutations and both CLI exit codes")

