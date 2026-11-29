"""Check the diagnostic OR8 edits against the existing T-2.9c circuit rules."""

from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from math import ceil
import sys

from round2_cycle import HERE, ROOT, read_json, read_yaml
from round2_hydraulics import candidate_model, path_from


LEGACY = ROOT / "calc/T-2.9c"


def legacy_checker():
    spec = spec_from_file_location("t29c_circuit_checker", LEGACY / "check_circuit.py")
    module = module_from_spec(spec)
    sys.path.append(str(LEGACY))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(LEGACY))
    return module


def candidate_defects(draft, params, data, peak_bar, expected_nominal_mm):
    orifice = draft["elements"]["OR8"]
    md = draft["elements"]["MD"]
    t0 = draft["elements"]["T0"]
    expected_tolerance = data["orifice"]["tolerance_mm"]
    errors = []
    if orifice["DN_mm"] != expected_nominal_mm or orifice["d_tol_mm"] != expected_tolerance:
        errors.append("OR8 diameter or manufacturing tolerance differs from the candidate")
    if orifice["Cd"] != data["orifice"]["Cd"] or params["cycle_model"]["decompression"]["path"] != path_from(draft):
        errors.append("Decompression parameters differ from the circuit")
    if (md["ports"]["A"] != orifice["ports"]["A"] or md["ports"]["A"] == "TRF"
            or orifice["ports"]["T"] != "TRF" or t0["ports"]["E"] != "TRF"):
        errors.append("MD.A must lead through OR8 to TRF and T0.E")
    if min(t0["port_rated_bar"]["E"], draft["lines"]["TRF"]["p_design_bar"]) < peak_bar:
        errors.append("TRF or T0.E rating is below the transient peak")
    return errors


def check_diagnostic():
    result = read_json(HERE / "results.json")
    data = read_yaml(HERE / "sources.yaml")["round_2"]
    reference = read_yaml("calc/T-2.9c/params/params.t29c.yaml")
    params = read_yaml(HERE / "diagnostics/t29e_candidate.yaml")
    baseline = read_yaml("design/hydraulics/T-2.9c_circuit.yaml")
    logic = read_yaml("design/hydraulics/T-2.9c_interlocks.yaml")
    d_nom_mm = result["diagnostic_candidate_mm"]
    draft, cfg = candidate_model(reference, d_nom_mm, data, baseline)
    assert params["cycle_model"]["decompression"] == cfg
    peak_bar = result["diameters"][str(d_nom_mm)]["transient"]["peak_TRF_bar"]
    checker = legacy_checker()
    base_structure = checker.check(draft, logic, params, checker.load_sources())

    def defects(model):
        return candidate_defects(model, params, data, peak_bar, d_nom_mm)

    incompatibilities = defects(draft)
    # Positive control for testing the validator only. Its synthetic
    # ratings never enter a parameter set or any persistent circuit.
    test_only = deepcopy(draft)
    test_rating_bar = ceil(peak_bar)
    test_only["elements"]["T0"]["port_rated_bar"]["E"] = test_rating_bar
    test_only["lines"]["TRF"]["p_design_bar"] = test_rating_bar
    assert not defects(test_only)
    cases = [
        ("or8_diameter_outside_tolerance", ("elements", "OR8", "DN_mm"),
         d_nom_mm + data["orifice"]["tolerance_mm"]["plus"] + .01, "diameter"),
        ("or8_shunted", ("elements", "MD", "ports", "A"), "TRF", "through OR8"),
        ("t0_e_below_peak", ("elements", "T0", "port_rated_bar", "E"), peak_bar - .01, "transient peak"),
    ]
    rejections = {}
    for name, path, value, expected in cases:
        mutated = deepcopy(test_only)
        target = mutated
        for part in path[:-1]:
            target = target[part]
        target[path[-1]] = value
        rejections[name] = [error for error in defects(mutated) if expected in error]
    assert all(rejections.values())
    assert base_structure["passed"], base_structure
    assert incompatibilities and result["line_unqualified"]
    return {"diagnostic_inherited_rules_passed": True, "parameter_path_match": True,
            "provisional_pressure_defects": incompatibilities,
            "release_passed": False, "unqualified_elements": result["line_unqualified"],
            "mutation_rejections": rejections}
