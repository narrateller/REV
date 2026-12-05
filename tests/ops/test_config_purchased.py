import os
from pathlib import Path

import pytest
import yaml

from ops.lib import gates
from ops.lib.config import RunnerError, read_card


ROOT = Path(__file__).resolve().parents[2]
A20 = "ops/calibration/real_A20.yaml"
FRAME = "ops/calibration/real_T24a.yaml"


def write_card(tmp_path, gate_inputs):
    path = tmp_path / "T-TEST.yaml"
    path.write_text(yaml.safe_dump({
        "id": "T-TEST",
        "role": "TOOL-CALC",
        "objective": "Check purchased gate inputs",
        "allowed_paths": ["report.md"],
        "timebox_min": 1,
        "gates": ["G-REAL"],
        "gate_inputs": gate_inputs,
    }), encoding="utf-8")
    return path


@pytest.mark.parametrize("purchased, expected_paths", [(A20, [A20]), ([A20, FRAME], [A20, FRAME])])
def test_read_card_and_run_real_gate(tmp_path, monkeypatch, purchased, expected_paths):
    path = write_card(tmp_path, {"purchased": purchased})
    card = read_card(path, "T-TEST")
    assert card.gate_inputs == {"purchased": purchased}

    invoke = gates._invoke

    def invoke_with_scope_fixture(root, run_dir, tool, ids, build):
        if tool == "scope_gate":
            return {"G-SCOPE": gates.entry("G-SCOPE", "PASS", "scope fixture")}
        return invoke(root, run_dir, tool, ids, build)

    monkeypatch.setattr(gates, "_invoke", invoke_with_scope_fixture)
    meta = {
        "model": "fixture", "requested_model": "fixture",
        "reasoning_effort": "high", "requested_reasoning_effort": "high",
    }
    _, result = gates.run_gates(ROOT, ROOT, path, card, tmp_path, [], True, meta, None, dict(os.environ))

    assert result["id"] == "G-REAL"
    assert result["status"] == "FAIL"
    assert result["criteria_ids"] == ["C-REAL-01", "C-SUP-01"]
    assert [Path(row["input"]).resolve() for row in result["details"]["lists"]] == [
        ROOT / relative for relative in expected_paths
    ]


@pytest.mark.parametrize("gate_inputs", [
    {"purchased": []},
    {"purchased": "../outside.yaml"},
    {"purchased": [A20, "../outside.yaml"]},
    {"purchased": [A20, "C:/outside.yaml"]},
    {"purchased": [A20, 1]},
    {"unrecognized": A20},
    *({key: [A20]} for key in ("model", "roles", "poses", "params")),
])
def test_read_card_rejects_invalid_gate_inputs(tmp_path, gate_inputs):
    path = write_card(tmp_path, gate_inputs)
    with pytest.raises(RunnerError) as error:
        read_card(path, "T-TEST")
    assert str(error.value) == (
        f"{path}: gate_inputs must map model, roles, poses, params or purchased to repository-relative paths"
    )


def test_read_card_keeps_existing_gate_inputs(tmp_path):
    inputs = {key: f"inputs/{key}.yaml" for key in ("model", "roles", "poses", "params")}
    assert read_card(write_card(tmp_path, inputs), "T-TEST").gate_inputs == inputs
