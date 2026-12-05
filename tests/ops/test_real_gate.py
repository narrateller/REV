"""Boundary cases and offline report contract for G-REAL."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

from ops.gates import real_gate
from ops.lib import gates
from ops.lib.config import Card


ROOT = Path(__file__).resolve().parents[2]
CRITERIA = ROOT / "ops/criteria/design_criteria.yaml"
STANDARDS = ROOT / "ops/gates/standards"


@pytest.fixture(scope="module")
def tables():
    return real_gate.load_standards(STANDARDS)


@pytest.fixture(scope="module")
def settings():
    return real_gate.policy(real_gate.read_criteria(CRITERIA.read_bytes()))[0]


def sample(manufacturer, **extra):
    return dict({"manufacturer": manufacturer, "country": "RU", "series": "Test",
                 "url": "https://example.com/catalog"}, **extra)


def item(kind="other", **extra):
    return dict({"id": "item", "quantity": 1, "kind": kind, "category": "purchased", "function": "fixture",
                 "min_params": {"pressure_bar": 300}, "target_params": {"pressure_bar": 315},
                 "samples": [sample("A"), sample("B", country="CN")]}, **extra)


def evaluate(value, settings, tables):
    return real_gate.evaluate_item(value, 0, settings, tables, set())


def write_yaml(path, data):
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


def cli(tmp_path, *paths, criteria=CRITERIA, standards=STANDARDS):
    out = tmp_path / "gate.json"
    run = subprocess.run([sys.executable, "-B", str(ROOT / "ops/gates/real_gate.py"), "--list", *map(str, paths),
                          "--criteria", str(criteria), "--standards", str(standards), "--out", str(out)],
                         check=False, capture_output=True, text=True)
    assert out.is_file(), run.stderr
    report = json.loads(out.read_text(encoding="utf-8"))
    gate = gates.validate_report(report, "real_gate", ["G-REAL"], run.returncode)["G-REAL"]
    return gate, report


@pytest.mark.parametrize("kind, field, good, bad, defaults, neighbors", [
    ("cylinder", "bore_mm", 280, 274.27, {"rod_mm": 200, "stroke_mm": 400}, (250, 280)),
    ("valve_iso4401", "size_NG", 25, 24, {}, (16, 25)),
    ("valve_iso7368", "size_DN", 40, 41, {}, (40, 50)),
    ("motor", "frame_IEC", "225S", "220", {}, ("200L", "225S")),
    ("rolled_plate", "thickness_mm", 160, 170, {}, (160, None)),
    ("rolled_bar", "diameter_mm", 80, 80.1, {}, (80, 82)),
])
def test_size_series(kind, field, good, bad, defaults, neighbors, settings, tables):
    from decimal import Decimal

    assert evaluate(item(kind, **defaults, **{field: good}), settings, tables)["status"] == "PASS"
    value = Decimal(str(bad)) if isinstance(bad, float) else bad
    row = evaluate(item(kind, **defaults, **{field: value}), settings, tables)
    assert row["status"] == "FAIL"
    check = next(check for check in row["dimensions"] if check["field"] == field)
    assert (check["nearest_lower"], check["nearest_upper"]) == neighbors
    assert check["action"] == real_gate.ROUNDING


def test_cylinder_zero_tolerance_in_yaml(tmp_path):
    path = write_yaml(tmp_path / "list.yaml", {"node": "fixture", "accessed_on": "2026-12-05", "items": [
        item("cylinder", bore_mm=280, rod_mm=200, stroke_mm=400)]})
    assert cli(tmp_path, path)[0]["status"] == "PASS"
    path.write_text(path.read_text(encoding="utf-8").replace("bore_mm: 280", "bore_mm: 280.000000000000000001"),
                    encoding="utf-8")
    gate, _ = cli(tmp_path, path)
    assert gate["status"] == "FAIL"
    check = gate["details"]["lists"][0]["items"][0]["dimensions"][0]
    assert check["value"] == "280.000000000000000001"


@pytest.mark.parametrize("forged, field, reason", [
    ({"sanctioned_reference": True}, "sanctioned_reference", "excluded"),
    ({"country": "US"}, "country", "country_not_eligible"),
    ({"supplier": "Only supplier", "manufacturer": None}, "manufacturer", "invalid_field"),
    ({"function_match": False}, "function_match", "excluded"),
    ({"url": "file:///catalog.pdf"}, "url", "invalid_field"),
    ({"series": " "}, "series", "invalid_field"),
])
def test_rejected_sample(forged, field, reason, settings, tables):
    candidate = sample("A") | forged
    if field == "manufacturer":
        del candidate[field]
        reason = "required_field_missing"
    row = evaluate(item(samples=[candidate]), settings, tables)
    assert row["counted"] == 0 and row["status"] == "FAIL"
    assert {"field": field, "reason": reason} in row["samples"][0]["issues"]


def test_deduplication_confirmation_and_target(settings, tables):
    candidates = [sample("Sample Maker", params_confirmed=False), sample("  sample   MAKER  ", country="CN")]
    row = evaluate(item(samples=candidates), settings, tables)
    assert row["counted"] == 1 and row["status"] == "WARN"
    assert row["samples"][1]["issues"] == [{"field": "manufacturer", "reason": "duplicate_manufacturer"}]
    assert evaluate(item(samples=[*candidates, sample("Another")]), settings, tables)["status"] == "PASS"


@pytest.mark.parametrize("category, omitted", [("purchased", "samples"), ("own_make", "stock"),
                                                 ("custom_order", "makers"), ("purchased", "function"),
                                                 ("purchased", "min_params"), ("purchased", "target_params")])
def test_missing_fields(category, omitted, settings, tables):
    value = item(category=category)
    value.pop(omitted, None)
    row = evaluate(value, settings, tables)
    assert row["status"] == "FAIL"
    assert {"field": omitted, "reason": "required_field_missing"} in row["issues"]


def test_stock_pair_and_preferred_series(settings, tables):
    stock = {"kind": "rolled_tube", "standard": "ГОСТ 8732-78", "grade": "20", "OD_mm": 133, "wall_mm": 25}
    value = item(category="own_make", stock=stock, operations=["cut"])
    assert evaluate(value, settings, tables)["status"] == "PASS"
    stock["wall_mm"] = 75  # Standard thickness on other ODs.
    row = evaluate(value, settings, tables)
    assert row["status"] == "FAIL"
    dims = {check["field"]: check for check in row["dimensions"]}
    assert dims["stock.OD_mm"]["status"] == "PASS"
    assert dims["stock.wall_mm"]["nearest_lower"] == 32
    cylinder = item("cylinder", bore_mm=280, rod_mm=200, stroke_mm=400, standard="ISO 3320:2013")
    row = evaluate(cylinder, settings, tables)
    assert row["dimensions"][0]["matches"] == [{"standard": "ISO 3320:2013", "series": "additional"}]


def test_mounting_code_must_match_ng(settings, tables):
    assert evaluate(item("valve_iso4401", size_NG=25, mounting_code="4401-08-08-0-05"), settings, tables)["status"] == "PASS"
    assert evaluate(item("valve_iso4401", size_NG=25, mounting_code="4401-05-04-0-05"), settings, tables)["status"] == "FAIL"


def test_single_custom_order_maker_is_enough(settings, tables):
    maker = {"manufacturer": "Maker", "url": "https://example.com/custom", "params_confirmed": False}
    assert evaluate(item(category="custom_order", makers=[maker]), settings, tables)["status"] == "PASS"
    assert evaluate(item(category="custom_order", makers=[{"manufacturer": "Maker"}]), settings, tables)["status"] == "FAIL"


def test_policy_threshold_and_country_copy(tmp_path):
    listing = write_yaml(tmp_path / "list.yaml", {"node": "fixture", "accessed_on": "2026-12-05", "items": [
        item(samples=[sample("A")])]})
    original, _ = cli(tmp_path, listing)
    assert original["status"] == "WARN"
    criteria = real_gate.read_criteria(CRITERIA.read_bytes())
    criteria["criteria"]["C-REAL-01"]["min_samples"] = 2
    changed, _ = cli(tmp_path, listing, criteria=write_yaml(tmp_path / "criteria.yaml", criteria))
    assert changed["status"] == "FAIL" and changed["threshold"]["min_samples"] == 2
    criteria["criteria"]["C-REAL-01"].update(min_samples=1, target_samples=1)
    assert cli(tmp_path, listing, criteria=write_yaml(tmp_path / "criteria.yaml", criteria))[0]["status"] == "PASS"
    criteria["criteria"]["C-REAL-01"]["countries"] = ["CN"]
    assert cli(tmp_path, listing, criteria=write_yaml(tmp_path / "criteria.yaml", criteria))[0]["status"] == "FAIL"


def test_missing_or_unreadable_inputs_are_errors(tmp_path):
    missing = tmp_path / "missing.yaml"
    gate, report = cli(tmp_path, missing)
    assert gate["status"] == "ERROR" and "missing.yaml" in gate["details"]["error"]
    assert report["criteria_sha256"] == hashlib.sha256(CRITERIA.read_bytes()).hexdigest()
    bad = tmp_path / "bad.yaml"
    bad.write_text("items: [", encoding="utf-8")
    assert cli(tmp_path, bad)[0]["status"] == "ERROR"
    bad.write_text("node: Fixture\nitems: []", encoding="utf-8")
    gate, _ = cli(tmp_path, bad)
    assert gate["status"] == "FAIL"
    assert {"field": "accessed_on", "reason": "required_field_missing"} in gate["details"]["lists"][0]["issues"]
    assert cli(tmp_path, bad, standards=tmp_path / "absent")[0]["status"] == "ERROR"


def test_calibration_reports_and_worst_list_status(tmp_path):
    a20 = ROOT / "ops/calibration/real_A20.yaml"
    frame = ROOT / "ops/calibration/real_T24a.yaml"
    gate, _ = cli(tmp_path, a20, frame)
    assert gate["status"] == "FAIL"
    rows_a20, rows_frame = [{row["id"]: row for row in listing["items"]} for listing in gate["details"]["lists"]]
    assert {rows_a20[key]["status"] for key in ("main_cylinder", "gate_cylinder", "priority", "pilot_pumps", "cooler")} == {"FAIL"}
    assert all(rows_a20[key]["status"] in {"PASS", "WARN"} for key in ("motor", "starter", "decompression"))
    assert all(rows_frame[key]["status"] in {"PASS", "WARN"} for key in ("swivel_lifting_point", "floor_anchor", "bar_40X"))
    assert rows_frame["sheet_front"]["dimensions"][0]["status"] == "FAIL"
    assert rows_frame["guide_sleeves"]["dimensions"][1]["status"] == "PASS"
    assert rows_a20["main_cylinder"]["rounding_targets_mm"]["fixed_rod_mm"] == [70]


@pytest.mark.parametrize("shape", ["missing", "path", "list", "escape"])
def test_runner_hook(tmp_path, monkeypatch, shape):
    relative = "ops/calibration/real_A20.yaml"
    paths = {"path": relative, "list": [relative, "ops/calibration/real_T24a.yaml"], "escape": ["../escape.yaml"]}
    card = Card("T-TEST", "", {}, (), 60, ("G-SCOPE", "G-REAL"),
                {"purchased": paths[shape]} if shape in paths else {})
    invoke = gates._invoke

    def without_scope(root, run_dir, tool, ids, build):
        if tool == "scope_gate":
            return {"G-SCOPE": gates.entry("G-SCOPE", "PASS", "scope fixture")}
        return invoke(root, run_dir, tool, ids, build)

    monkeypatch.setattr(gates, "_invoke", without_scope)
    meta = {"model": "fixture", "requested_model": "fixture", "reasoning_effort": "high", "requested_reasoning_effort": "high"}
    _, result = gates.run_gates(ROOT, ROOT, tmp_path / "card.yaml", card, tmp_path, [], True, meta, None, {})
    if shape in {"missing", "escape"}:
        assert result["status"] == "ERROR"
        assert ("gate_inputs.purchased" if shape == "missing" else "outside the executor worktree") in result["details"]["reason"]
    else:
        assert result["status"] == "FAIL"
        assert len(result["details"]["lists"]) == (2 if shape == "list" else 1)
