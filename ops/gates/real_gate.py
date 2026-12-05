"""Evaluate purchased-part lists against REV criteria and local standard tables."""

import argparse
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
import sys
import unicodedata
from urllib.parse import urlsplit

import yaml

if __package__:
    from .gate_report import GateLoader, InputError, error_result, load_yaml, read_criteria, result, write_report
else:
    from gate_report import GateLoader, InputError, error_result, load_yaml, read_criteria, result, write_report


GATE_ID = "G-REAL"
CRITERIA_IDS = ("C-REAL-01", "C-SUP-01")
STATUS_RANK = ("PASS", "WARN", "FAIL")
STOCK_KINDS = {"rolled_plate", "rolled_bar", "rolled_tube"}
TABLE_KINDS = STOCK_KINDS | {"cylinder", "motor", "valve_iso4401", "valve_iso7368"}
KINDS = TABLE_KINDS | {"seal", "pump", "fastener", "other"}
CATEGORIES = {"purchased", "custom_order", "own_make"}
ROUNDING = "округлить до ряда и пересчитать цикл"


class SizeLoader(GateLoader):
    """Preserve decimal input exactly, including values within one float ULP of a row."""

    def decimal(self, node):
        value = self.construct_scalar(node).replace("_", "")
        try:
            return Decimal(value)
        except InvalidOperation as error:
            raise InputError(f"Invalid decimal value {value!r}") from error


SizeLoader.add_constructor("tag:yaml.org,2002:float", SizeLoader.decimal)


def read_sizes(path):
    try:
        data = yaml.load(path.read_bytes(), Loader=SizeLoader)
    except (yaml.YAMLError, InputError) as error:
        raise InputError(f"{path}: {error}") from error
    if not isinstance(data, dict):
        raise InputError(f"{path}: expected a YAML mapping")
    return data


def nonblank(value):
    return isinstance(value, str) and bool(value.strip())


def positive(value):
    return (type(value) is int and value > 0) or (
        isinstance(value, Decimal) and value.is_finite() and value > 0
    )


def size_value(value):
    return nonblank(value) or positive(value)


def date_value(value):
    try:
        return date.fromisoformat(str(value)).isoformat() == str(value)
    except ValueError:
        return False


def catalog_url(value):
    if not nonblank(value) or any(char.isspace() for char in value):
        return False
    try:
        url = urlsplit(value)
        return url.scheme in {"http", "https"} and bool(url.hostname)
    except ValueError:
        return False


def required_fields(record, validators, details):
    for field, validator in validators.items():
        if field not in record:
            details.append({"field": field, "reason": "required_field_missing"})
        elif not validator(record[field]):
            details.append({"field": field, "reason": "invalid_field"})


def policy(criteria):
    settings = criteria["criteria"].get(CRITERIA_IDS[0], {})
    supply = criteria["criteria"].get(CRITERIA_IDS[1], {})
    minimum, target = settings.get("min_samples"), settings.get("target_samples")
    if not (type(minimum) is type(target) is int and 0 <= minimum <= target):
        raise InputError("C-REAL-01: invalid min_samples/target_samples")
    for field in ("countries", "item_fields", "sample_fields"):
        values = settings.get(field)
        if not isinstance(values, list) or not values or not all(map(nonblank, values)) or len(set(values)) != len(values):
            raise InputError(f"C-REAL-01: invalid {field}")
    if not nonblank(supply.get("rule")) or criteria.get("gates", {}).get(GATE_ID) != list(CRITERIA_IDS):
        raise InputError("G-REAL: missing C-SUP-01 rule or incorrect gate criteria mapping")
    return settings, supply["rule"]


def load_standards(directory):
    tables = defaultdict(list)
    for path in sorted(directory.glob("*.yaml")):
        table = read_sizes(path)
        kind, standard = table.get("kind"), table.get("standard")
        source, series = table.get("source"), table.get("series")
        if not (
            nonblank(kind) and kind in KINDS and nonblank(standard)
            and isinstance(source, dict) and catalog_url(source.get("url"))
            and date_value(source.get("accessed_on")) and nonblank(source.get("page"))
            and isinstance(series, dict) and series
            and all(existing["standard"] != standard for existing in tables[kind])
        ):
            raise InputError(f"{path}: invalid or duplicate standard table")
        for field, groups in series.items():
            if not (nonblank(field) and isinstance(groups, dict) and groups and all(
                nonblank(group) and isinstance(values, list) and all(map(size_value, values))
                for group, values in groups.items()
            ) and any(groups.values())):
                raise InputError(f"{path}: invalid series for {field}")
        if "combinations" in table:
            rule = table["combinations"]
            if not isinstance(rule, dict) or not (
                rule.get("selector") in series and nonblank(rule.get("field"))
                and isinstance(rule.get("rows"), dict) and rule["rows"]
                and all(size_value(key) and isinstance(values, list) and values and all(map(size_value, values))
                        for key, values in rule["rows"].items())
            ):
                raise InputError(f"{path}: invalid combinations")
            groups = series[rule["selector"]]
            if set(rule["rows"]) != {value for values in groups.values() for value in values}:
                raise InputError(f"{path}: combinations must cover the selector series")
        tables[kind].append(table)
    missing = TABLE_KINDS - tables.keys()
    if missing:
        raise InputError(f"{directory}: missing standard tables for {', '.join(sorted(missing))}")
    return tables


def nearest(value, choices):
    if positive(value):
        numeric = [choice for choice in choices if positive(choice)]
        return (max((choice for choice in numeric if choice < value), default=None),
                min((choice for choice in numeric if choice > value), default=None))
    if isinstance(value, str):
        frame = re.fullmatch(r"(\d+)([SML]?)", value)
        frames = [choice for choice in choices if isinstance(choice, str) and re.fullmatch(r"\d+[SML]", choice)]
        if frame and frames:
            def order(text):
                return (int(text.rstrip("SML")), " SML".index(text[-1]) if text[-1] in "SML" else 0)

            return (max((choice for choice in frames if order(choice) < order(value)), key=order, default=None),
                    min((choice for choice in frames if order(choice) > order(value)), key=order, default=None))
    return None, None


def dimension(field, values, evidence, prefix=""):
    value = values.get(field)
    matches = [{"standard": table["standard"], "series": group} for table, group, choices in evidence
               if size_value(value) and value in choices]
    row = {"field": prefix + field, "value": value, "status": "PASS" if matches else "FAIL"}
    if matches:
        row["matches"] = matches
    elif field not in values:
        row["reason"] = "required_field_missing"
    else:
        lower, upper = nearest(value, [choice for _, _, choices in evidence for choice in choices])
        row.update(reason="outside_standard_series", nearest_lower=lower, nearest_upper=upper, action=ROUNDING)
    return row


def standard_checks(kind, values, tables, prefix="", required=True):
    relevant = tables.get(kind, [])
    if relevant and "standard" in values:
        relevant = [table for table in relevant if table["standard"] == values["standard"]]
        if not relevant:
            return [{"field": prefix + "standard", "value": values["standard"], "status": "FAIL",
                     "reason": "unknown_standard_for_kind"}]
    series = defaultdict(list)
    for table in relevant:
        for field, groups in table["series"].items():
            for group, choices in groups.items():
                series[field].append((table, group, choices))
    if kind == "cylinder" and "bore_mm" in series and "rod_mm" in series:
        for field, base in (("fast_bore_mm", "bore_mm"), ("fixed_rod_mm", "rod_mm")):
            if field in values:
                series[field] = series[base]
    checks = [dimension(field, values, evidence, prefix) for field, evidence in series.items()
              if required or field in values]
    for table in relevant:
        rule = table.get("combinations")
        if rule is None:
            continue
        selector, field = rule["selector"], rule["field"]
        if not size_value(values.get(selector)) or values[selector] not in rule["rows"]:
            continue
        choices = rule["rows"][values[selector]]
        if field in values or (required and rule.get("required", True)):
            # Use the conditional row instead of an independent size match.
            checks = [check for check in checks if check["field"] != prefix + field]
            check = dimension(field, values, [(table, f"{selector}={values[selector]}", choices)], prefix)
            if not rule.get("required", True):
                check["allowed_values"] = choices
            checks.append(check)
        elif field not in series:
            checks.append({"field": prefix + field, "status": "PASS", "allowed_values": choices,
                           "standard": table["standard"]})
    return checks


def candidates(item, field, settings):
    rows, seen = [], set()
    values = item.get(field)
    if not isinstance(values, list):
        return rows, 0
    for index, value in enumerate(values):
        errors = []
        candidate = value if isinstance(value, dict) else {}
        validators = {name: nonblank for name in settings["sample_fields"]} if field == "samples" else {"manufacturer": nonblank}
        validators["url"] = catalog_url
        required_fields(candidate, validators, errors)
        if field == "samples" and candidate.get("country") not in settings["countries"]:
            errors.append({"field": "country", "reason": "country_not_eligible" if "country" in candidate else "required_field_missing"})
        for flag, excluded in (("sanctioned_reference", True), ("function_match", False)):
            if flag in candidate and type(candidate[flag]) is not bool:
                errors.append({"field": flag, "reason": "invalid_field"})
            elif candidate.get(flag) is excluded:
                errors.append({"field": flag, "reason": "excluded"})
        if "params_confirmed" in candidate and type(candidate["params_confirmed"]) is not bool:
            errors.append({"field": "params_confirmed", "reason": "invalid_field"})
        manufacturer = candidate.get("manufacturer")
        if not errors:
            key = " ".join(unicodedata.normalize("NFKC", manufacturer).casefold().split())
            if key in seen:
                errors.append({"field": "manufacturer", "reason": "duplicate_manufacturer"})
            else:
                seen.add(key)
        row = {"index": index, "counted": not errors, "issues": errors}
        row.update({name: candidate[name] for name in ("manufacturer", "country", "series", "url", "supplier",
                    "params_confirmed", "function_match", "sanctioned_reference") if name in candidate})
        rows.append(row)
    return rows, len(seen)


def evaluate_item(item, index, settings, tables, duplicate_ids):
    issues = []
    if not isinstance(item, dict):
        return {"index": index, "status": "FAIL", "issues": [{"field": "item", "reason": "expected_mapping"}]}
    category, kind = item.get("category"), item.get("kind")
    validators = {
        "id": nonblank, "quantity": lambda value: type(value) is int and value > 0,
        "category": lambda value: nonblank(value) and value in CATEGORIES,
        "kind": lambda value: nonblank(value) and value in KINDS,
    }
    for field in settings["item_fields"]:
        validators[field] = (lambda value: isinstance(value, dict) and bool(value)) if field.endswith("_params") else nonblank
    if kind == "cylinder":
        validators["stroke_mm"] = positive
    if kind == "fastener":
        validators["thread"] = nonblank
    required_fields(item, validators, issues)
    if nonblank(item.get("id")) and item["id"] in duplicate_ids:
        issues.append({"field": "id", "reason": "duplicate_id"})
    sizes = standard_checks(kind, item, tables) if nonblank(kind) else []
    details = {"index": index, "id": item.get("id"), "category": category, "kind": kind,
               "issues": issues, "dimensions": sizes}
    if "rounding_targets_mm" in item:
        details["rounding_targets_mm"] = item["rounding_targets_mm"]
    if kind in ("cylinder", "seal"):
        details["catalog_review"] = "Ход по каталогу изготовителя" if kind == "cylinder" else "Типоразмер уплотнения по каталогу или ISO 5597"
    status = "PASS"
    if category in ("purchased", "custom_order"):
        field = "samples" if category == "purchased" else "makers"
        required_fields(item, {field: lambda value: isinstance(value, list)}, issues)
        rows, count = candidates(item, field, settings)
        details[field] = rows
        for row in rows:
            supplied = item[field][row["index"]]
            if isinstance(supplied, dict) and nonblank(kind):
                sizes.extend(standard_checks(kind, supplied, tables, f"{field}[{row['index']}].", required=False))
        minimum = settings["min_samples"] if field == "samples" else 1
        target = settings["target_samples"] if field == "samples" else minimum
        details.update(counted=count, min_required=minimum, target_count=target)
        if count < minimum:
            issues.append({"field": field, "reason": "below_minimum"})
        elif count < target:
            status = "WARN"
    elif category == "own_make":
        required_fields(item, {
            "stock": lambda value: isinstance(value, dict),
            "operations": lambda value: isinstance(value, list) and bool(value) and all(map(nonblank, value)),
        }, issues)
        if isinstance(stock := item.get("stock"), dict):
            stock_issues = []
            required_fields(stock, {"kind": lambda value: nonblank(value) and value in STOCK_KINDS,
                                    "grade": nonblank, "standard": nonblank}, stock_issues)
            issues.extend({**issue, "field": "stock." + issue["field"]} for issue in stock_issues)
            stock_kind = stock.get("kind")
            if nonblank(stock_kind) and stock_kind in STOCK_KINDS:
                sizes.extend(standard_checks(stock_kind, stock, tables, "stock."))
    if issues or any(row["status"] == "FAIL" for row in sizes):
        status = "FAIL"
    return dict(details, status=status)


def evaluate_list(path, settings, tables):
    document = read_sizes(path)
    issues = []
    required_fields(document, {"node": nonblank, "accessed_on": date_value,
                               "items": lambda value: isinstance(value, list) and bool(value)}, issues)
    entries = document.get("items")
    items = entries if isinstance(entries, list) else []
    counts = Counter(item["id"] for item in items if isinstance(item, dict) and nonblank(item.get("id")))
    duplicates = {item_id for item_id, count in counts.items() if count > 1}
    rows = [evaluate_item(item, index, settings, tables, duplicates) for index, item in enumerate(items)]
    status = "FAIL" if issues else max((row["status"] for row in rows), key=STATUS_RANK.index)
    return {"input": path.as_posix(), "node": document.get("node"), "status": status, "issues": issues, "items": rows}


def json_values(value):
    if isinstance(value, Decimal):
        candidate = float(value)
        return candidate if value.is_finite() and Decimal(str(candidate)) == value else str(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, list):
        return [json_values(child) for child in value]
    if isinstance(value, dict):
        return {str(key): json_values(child) for key, child in value.items()}
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", required=True, type=Path, nargs="+")
    parser.add_argument("--criteria", required=True, type=Path)
    parser.add_argument("--standards", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    criteria_data, criteria_version = None, 0
    try:
        criteria_data = args.criteria.read_bytes()
        criteria = read_criteria(criteria_data)
        criteria_version = criteria["version"]
        settings, supply_rule = policy(criteria)
        tables = load_standards(args.standards)
        lists = [evaluate_list(path, settings, tables) for path in args.list]
        counts = Counter(row["status"] for listing in lists for row in listing["items"])
        status = max((listing["status"] for listing in lists), key=STATUS_RANK.index)
        details = {"lists": lists, "supply_rule": supply_rule, "standard_series": settings.get("standard_series", {}),
                   "sources": {table["standard"]: table["source"] for group in tables.values() for table in group}}
        threshold = {field: settings[field] for field in ("min_samples", "target_samples", "countries")}
        gate = result(GATE_ID, {label: counts[label] for label in STATUS_RANK}, threshold,
                      "items", CRITERIA_IDS, json_values(details), status=status)
    except (OSError, ValueError, TypeError, AttributeError, RecursionError, OverflowError) as error:
        gate = error_result(GATE_ID, CRITERIA_IDS, error)
    source = args.list[0].as_posix() if len(args.list) == 1 else ", ".join(path.as_posix() for path in args.list)
    try:
        return write_report(args.out, "real_gate", source, criteria_version, criteria_data, [gate])
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
