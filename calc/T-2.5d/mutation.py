"""Check permissions on valid inputs, independent single faults and thresholds."""

from copy import deepcopy
from math import inf, isfinite, nextafter
import operator

from cycle import WORK, read, write_json

COMPARISONS = {"le": operator.le, "lt": operator.lt, "ge": operator.ge, "gt": operator.gt}
STRICT_MATE = {"le": "lt", "lt": "le", "ge": "gt", "gt": "ge"}
INCLUSIVE = {"le": True, "lt": False, "ge": True, "gt": False}
EXPECTED_DENY = {"m1_start": "inhibit_m1", "pxa_charge": "unload_pxa",
                 "priority_return": "inhibit_or_controlled_stop", "air_auto": "inhibit_or_controlled_stop",
                 "water_auto": "inhibit_or_controlled_stop", "kidney_auto": "inhibit_or_controlled_stop",
                 "mode_switch": "inhibit_both_modes", "circulation_enable": "inhibit_cp",
                 "circulation_run": "stop_cp_and_inhibit_cycle",
                 "water_demand": "inhibit_water_condition_or_controlled_stop"}


def permit(rule, sample):
    discrete = all(sample.get(key) is value for key, value in rule["conditions"].items())
    analog = all(type(sample.get(key)) in (int, float)
                 and isfinite(sample[key])
                 and COMPARISONS[test["op"]](sample[key], test["value"])
                 for key, test in rule.get("compare", {}).items())
    return discrete and analog


def action(rule, sample):
    return "permit" if permit(rule, sample) else rule["deny"]


def calculate():
    document = read(WORK / "interlocks_delta.yaml")
    rules = document["rules"] | {"mode_switch": {"conditions": dict.fromkeys(
        document["mode_switch"]["conditions"], True), "deny": document["mode_switch"]["invalid"]}}
    checks = []
    for name, rule in rules.items():
        compares = rule.get("compare", {})
        valid = dict(rule["conditions"]) | {
            key: nextafter(test["value"], -inf if test["op"] in {"le", "lt"} else inf)
            for key, test in compares.items()}
        assert action(rule, valid) == "permit"
        for key in rule["conditions"]:
            fault = valid | {key: not valid[key]}
            assert action(rule, fault) == EXPECTED_DENY[name]
            assert action(rule, {k: v for k, v in valid.items() if k != key}) == EXPECTED_DENY[name]
            mutant = deepcopy(rule)
            del mutant["conditions"][key]
            checks.append(dict(rule=name, fault=key, mutation="drop_boolean_guard",
                               caught=action(mutant, fault) != EXPECTED_DENY[name]))
        for key, test in compares.items():
            edge = valid | {key: test["value"]}
            direction = inf if test["op"] in {"le", "lt"} else -inf
            beyond = valid | {key: nextafter(test["value"], direction)}
            assert permit(rule, edge) == INCLUSIVE[test["op"]]
            assert action(rule, beyond) == EXPECTED_DENY[name]
            for invalid in (float("nan"), inf, -inf, None, "sensor_error"):
                assert action(rule, valid | {key: invalid}) == EXPECTED_DENY[name]
            mutant = deepcopy(rule)
            del mutant["compare"][key]
            checks.append(dict(rule=name, fault=key, mutation="drop_analog_guard",
                               caught=action(mutant, beyond) != EXPECTED_DENY[name]))
            mutant = deepcopy(rule)
            mutant["compare"][key]["op"] = STRICT_MATE[test["op"]]
            checks.append(dict(rule=name, fault=key, mutation="change_threshold_inclusion",
                               caught=permit(mutant, edge) != INCLUSIVE[test["op"]]))
        mutant = deepcopy(rule)
        mutant["deny"] = "permit"
        key = next(iter(rule["conditions"]))
        fault = valid | {key: not valid[key]}
        checks.append(dict(rule=name, mutation="lose_inhibit_or_stop",
                           caught=action(mutant, fault) != EXPECTED_DENY[name]))
    caught = sum(check["caught"] for check in checks)
    return dict(mutations=len(checks), caught=caught, passed=caught == len(checks), checks=checks,
                scope="Дельта проектных разрешений, без проверки ПЛК/монтажа или уровня PL")


if __name__ == "__main__":
    write_json(WORK / "mutation.json", calculate())
