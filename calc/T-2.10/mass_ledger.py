"""Reconcile each released mass-tree line to the skeleton body inventory."""

import argparse
import json
import math
from pathlib import Path

import yaml

from punch_guide import evaluate_guide

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BODY_FILE = ROOT / "cad/T-2.10/bodies.json"
TREE_FILE = ROOT / "calc/T-1.9e/mass_tree.json"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8", newline="\n")


def mass_ledger():
    tree = read_json(TREE_FILE)
    bodies = read_json(BODY_FILE)
    rows = {f"{group}.{name}": dict(reference_kg=mass_kg, bodies=[])
            for group, items in tree["items"].items() for name, mass_kg in items.items()}
    guide = dict(reference_kg=0, bodies=[])
    vessel_change = dict(reference_kg=0, bodies=[])
    oil_change = dict(reference_kg=0, bodies=[])
    for body in bodies:
        if body["role"] == ["feed_path"]:
            continue
        name, mass_kg = body["name"], body["mass_kg"]
        key = body["mass_row"]
        row = guide if key == "new.punch_guide" else rows[key]
        nose = body.get("nose")
        if nose:
            rows[nose["reference_row"]]["bodies"].append(dict(
                name=name, zone="replaceable_nose", mass_kg=nose["mass_kg"], base_share=1,
                basis=nose["material"]))
            mass_kg -= nose["mass_kg"]
        basis = body["material"]
        if basis.startswith("equiv:") and not math.isclose(
                mass_kg, body["base_share"]*row["reference_kg"], rel_tol=1e-12):
            raise ValueError(f"{name}: equivalent mass differs from the base row and share")
        if name in {"PrefillOil", "PrefillVessel"}:
            # Reconcile the prior inventory and show the measured replacement
            # delta separately. The actual CAD mass is never adjusted.
            original_kg = body["base_share"]*row["reference_kg"]
            change = oil_change if name == "PrefillOil" else vessel_change
            change["bodies"].append(dict(name=name, original_kg=original_kg, actual_kg=mass_kg,
                                          mass_kg=mass_kg-original_kg, basis=basis))
            mass_kg = original_kg
        row["bodies"].append(dict(name=name, mass_kg=mass_kg, base_share=body["base_share"], basis=basis))
    for key, row in rows.items():
        expected_share = int(row["reference_kg"] > 0)
        if not math.isclose(math.fsum(b["base_share"] for b in row["bodies"]), expected_share, abs_tol=1e-12):
            raise ValueError(f"{key}: incomplete or duplicate mass-tree coverage")
        actual_kg = math.fsum(b["mass_kg"] for b in row["bodies"])
        ref_kg = row["reference_kg"]
        row.update(cad_kg=actual_kg, delta_kg=actual_kg-ref_kg,
                   delta_pct=(actual_kg-ref_kg)/ref_kg*100 if ref_kg else None)
    additions = {"new.punch_guide":guide,
                 "new.prefill_vessel_shell_change":vessel_change,
                 "new.prefill_vessel_oil_change":oil_change}
    for row in additions.values():
        row["cad_kg"] = math.fsum(body["mass_kg"] for body in row["bodies"])
    actual_kg = math.fsum(body["mass_kg"] for body in bodies)
    ref_kg = tree["total_kg"]
    mapped_kg = math.fsum(row["cad_kg"] for row in (*rows.values(), *additions.values()))
    if not math.isclose(mapped_kg, actual_kg, rel_tol=1e-12):
        raise ValueError("Mass ledger does not reproduce the skeleton mass")
    if not math.isclose(math.fsum(row["reference_kg"] for row in rows.values()), ref_kg, rel_tol=1e-12):
        raise ValueError("Mass tree sum does not reproduce the released total")
    return dict(mass_tree_kg=ref_kg, mass_skeleton_kg=actual_kg,
                mass_delta_kg=actual_kg-ref_kg, mass_delta_pct=(actual_kg-ref_kg)/ref_kg*100,
                base_row_exceptions={key:row["delta_pct"] for key,row in rows.items()
                                     if row["delta_pct"] is not None and abs(row["delta_pct"])>1},
                physical_bodies_count=sum(body["role"] != ["feed_path"] for body in bodies),
                total_bodies_count=len(bodies), rows=rows, additions=additions)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--oil", type=Path, required=True)
    cli.add_argument("--motion", type=Path, required=True)
    args = cli.parse_args()
    mass = mass_ledger()
    layout = yaml.safe_load((ROOT/"design/layout.a20.yaml").read_text(encoding="utf-8"))
    guide = evaluate_guide(layout["punch_guide"], mass["additions"]["new.punch_guide"]["cad_kg"])
    motion = read_json(args.motion)
    write_json(HERE / "results.json", dict(
        mass=mass, volume=read_json(args.oil), moving_clearances=motion["clearances"],
        fill_passage=motion["fill_passage"],
        punch_guide=guide, vessel=layout["hydraulics"]["vessel"]))


if __name__ == "__main__":
    main()
