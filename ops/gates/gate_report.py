"""Shared JSON report contract for the Python command-line gates."""

from functools import cache
import hashlib
import json
import math
from pathlib import Path
import re

import yaml


class InputError(ValueError):
    """Invalid gate input or unavailable data required to evaluate it."""


class GateLoader(yaml.SafeLoader):
    """Read scientific notation without a decimal point and reject duplicate keys."""

    def construct_mapping(self, node, deep=False):
        mapping = super().construct_mapping(node, deep=deep)
        if len(mapping) != len(node.value):
            raise InputError("Duplicate YAML key")
        return mapping


GateLoader.add_implicit_resolver(
    "tag:yaml.org,2002:float",
    re.compile(r"^[+-]?[0-9]+(?:\.[0-9]*)?[eE][+-]?[0-9]+$"),
    list("+-0123456789"),
)


def load_yaml(data, source):
    try:
        document = yaml.load(data, Loader=GateLoader)
    except (yaml.YAMLError, InputError) as exc:
        raise InputError(f"{source}: {exc}") from exc
    if not isinstance(document, dict):
        raise InputError(f"{source}: expected a YAML mapping")
    return document


def read_criteria(data):
    document = load_yaml(data, "design_criteria.yaml")
    if type(document.get("version")) is not int or not isinstance(document.get("criteria"), dict):
        raise InputError("design_criteria.yaml: expected integer version and criteria mapping")
    return document


def result(gate_id, value, threshold, unit, criteria_ids, details, *, status=None):
    if status is None:
        status = "PASS" if all(details["checks"].values()) else "FAIL"
    return dict(id=gate_id, status=status, value=value, threshold=threshold,
                unit=unit, criteria_ids=list(criteria_ids), details=details)


def error_result(gate_id, criteria_ids, exc):
    return result(gate_id, None, None, "", criteria_ids, {"error": str(exc)}, status="ERROR")


def write_report(out, tool, source, criteria_version, criteria_data, gates):
    statuses = {gate["status"] for gate in gates}
    exit_code = 2 if "ERROR" in statuses else int("FAIL" in statuses)
    overall = "FAIL" if exit_code else "WARN" if statuses & {"WARN", "NOT_AVAILABLE"} else "PASS"
    report = {
        "schema": "rev.gate_report/1",
        "tool": tool,
        "tool_version": "1.1.0",
        "input": str(source),
        "criteria_version": criteria_version,
        "criteria_sha256": hashlib.sha256(criteria_data).hexdigest() if criteria_data is not None else "",
        "overall": overall,
        "gates": gates,
    }
    Path(out).write_text(json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
                         encoding="utf-8", errors="backslashreplace", newline="\n")
    return exit_code


def finite_number(value):
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


@cache
def params_schema():
    path = Path(__file__).resolve().parents[2] / "design/params.schema.yaml"
    return load_yaml(path.read_bytes(), path)


TYPE_CHECKS = {
    "object": lambda value: isinstance(value, dict),
    "array": lambda value: isinstance(value, list),
    "number": finite_number,
    "integer": lambda value: type(value) is int and finite_number(value),
    "string": lambda value: isinstance(value, str),
    "boolean": lambda value: type(value) is bool,
    "null": lambda value: value is None,
}


def validate(value, rule, definitions, path="params"):
    """Apply the JSON Schema keywords used by params.schema.yaml."""
    if rule is False:
        raise InputError(f"{path}: field is not allowed")
    if "$ref" in rule:
        validate(value, definitions[rule["$ref"].removeprefix("#/$defs/")], definitions, path)
    if "anyOf" in rule:
        for alternative in rule["anyOf"]:
            try:
                validate(value, alternative, definitions, path)
            except InputError:
                continue
            break
        else:
            raise InputError(f"{path}: expected a value matching one of {rule['anyOf']}")
    if "type" in rule:
        kinds = rule["type"] if isinstance(rule["type"], list) else [rule["type"]]
        if not any(TYPE_CHECKS[kind](value) for kind in kinds):
            raise InputError(f"{path}: expected {' or '.join(kinds)}")
    if "const" in rule and value != rule["const"]:
        raise InputError(f"{path}: expected {rule['const']!r}")
    if "enum" in rule and value not in rule["enum"]:
        raise InputError(f"{path}: expected one of {rule['enum']}")
    if isinstance(value, dict):
        properties = rule.get("properties", {})
        for key in rule.get("required", []):
            if key not in value:
                raise InputError(f"{path}.{key}: required field missing")
        for key, child in value.items():
            if key in properties:
                validate(child, properties[key], definitions, f"{path}.{key}")
            elif rule.get("additionalProperties") is False:
                raise InputError(f"{path}.{key}: unexpected field (check units in the field name)")
    if isinstance(value, list):
        if not rule.get("minItems", 0) <= len(value) <= rule.get("maxItems", math.inf):
            raise InputError(f"{path}: invalid number of entries")
        for index, (child, item_rule) in enumerate(zip(value, rule.get("prefixItems", ()))):
            validate(child, item_rule, definitions, f"{path}[{index}]")
        if "items" in rule:
            for index, child in enumerate(value):
                validate(child, rule["items"], definitions, f"{path}[{index}]")
    if isinstance(value, str) and len(value) < rule.get("minLength", 0):
        raise InputError(f"{path}: string is too short")
    if isinstance(value, str) and "pattern" in rule and not re.search(rule["pattern"], value):
        raise InputError(f"{path}: expected a nonblank value")
    if finite_number(value) and (
        value < rule.get("minimum", -math.inf)
        or value <= rule.get("exclusiveMinimum", -math.inf)
        or value > rule.get("maximum", math.inf)
    ):
        raise InputError(f"{path}: numeric value outside its schema bounds")
    if "if" in rule:
        try:
            validate(value, rule["if"], definitions, path)
        except InputError:
            validate(value, rule.get("else", {}), definitions, path)
        else:
            validate(value, rule.get("then", {}), definitions, path)
