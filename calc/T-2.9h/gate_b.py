"""Evaluate the unchanged force and dose equations at a B input.

The CLI requires one of the two supported cycle topologies even when requested
gates are only G-PFACE and G-DOSE. Call those two gate functions directly and
leave the CLI rejection in separate reports.
"""

from pathlib import Path
import sys

from prepare import HERE, ROOT, load

sys.path.insert(0, str(ROOT))
from ops.gates.calc_gates import evaluate_dose, evaluate_pface
from ops.gates.gate_report import params_schema, read_criteria, validate, write_report


def calculate(path):
    criteria_file = ROOT / "ops/criteria/design_criteria.yaml"
    criteria_blob = criteria_file.read_bytes()
    criteria = read_criteria(criteria_blob)
    data = load(path)
    schema = params_schema()
    geometry_fields = ("product", "raw", "main_cylinder", "chamber", "precompaction", "drive")
    fields = {name: data[name] for name in geometry_fields}
    rule = {"type":"object","properties":{name:schema["properties"][name] for name in geometry_fields},
            "required":list(geometry_fields), "additionalProperties":False}
    validate(fields, rule, schema["$defs"])
    result_rows = [func(fields, criteria["criteria"]) for func in (evaluate_pface, evaluate_dose)]
    for row in result_rows:
        row["details"]["invocation"] = "Официальная функция гейта; проверена геометрическая часть схемы params."
    suffix = ".160" if path.stem.endswith(".160") else ""
    target = ROOT / f"gates.t29h.b{suffix}.geometry.json"
    return write_report(target, "calc_gates", path.relative_to(ROOT), criteria["version"], criteria_blob, result_rows)


if __name__ == "__main__":
    raise SystemExit(max(calculate(HERE / "params" / f"params.b{suffix}.yaml") for suffix in ("", ".160")))

