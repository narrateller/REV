"""Regression checks on the in-memory second-round candidate."""

import pytest

from check_circuit import check_diagnostic


@pytest.fixture(scope="module")
def candidate():
    return check_diagnostic()


def test_inherited_routes_and_parameter_match(candidate):
    assert candidate["diagnostic_inherited_rules_passed"]
    assert candidate["parameter_path_match"]


@pytest.mark.parametrize("mutation", [
    "or8_diameter_outside_tolerance",
    "or8_shunted",
    "t0_e_below_peak",
])
def test_reject_decompression_mutations(candidate, mutation):
    assert candidate["mutation_rejections"][mutation]


def test_pressure_stop(candidate):
    assert candidate["provisional_pressure_defects"]
    assert "RV0.T" in candidate["unqualified_elements"]
    assert not candidate["release_passed"]
