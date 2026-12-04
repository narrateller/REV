"""Replay the A2-0 shaft settings using the unchanged v6 gates."""

import argparse
from copy import deepcopy
from pathlib import Path
import sys

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from ops.gates.calc_gates import main as gates
from ops.gates.cycle_model import STEPS_S
from ops.gates.cycle_model.hydraulics import periodic_run
from ops.gates.cycle_model.inputs import configure

BASE = "calc/T-1.9b/params/params.ah180_eta_total.90.yaml"
REFERENCE = "calc/T-1.9b/params/params.ah180_reference_efficiency.90.yaml"
CRITERIA = "ops/criteria/design_criteria.yaml"
DENSITIES = (90, 160)
MD = dict(Q_L_min=800, dp_bar=5., Q_max_L_min=1100,
          source="T-1.9c sources.yaml: Huade LC40/LFA40, conservative fully-open rating")
PUMPS = {
    125: "AccessHydro AH-A4VSO125LR2G/30R-PPB13N00",
    140: "Hengli HP3V140 LP0",
    180: "AccessHydro AH-A4VSO180LR2G/30R-PPB13N00",
}


def read_yaml(path):
    return yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))


def write_yaml(path, data):
    (ROOT / path).write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
                            encoding="utf-8")


def params(cc, motor_kW, setting_kW, density, *, reference=False, md=None):
    data = read_yaml(BASE)
    cfg = data["cycle_model"]
    cfg["process"]["bulk_density_kg_m3"] = density
    pump = cfg["pump"]
    drive = data["drive"]
    section = pump["pump_set"][0]
    nominal = read_yaml(REFERENCE)["cycle_model"]["pump"]["pump_set"][0]
    drive["installed_kW"] += motor_kW - drive["motor_kW"]
    drive["motor_kW"] = motor_kW
    pump["main_shaft_limit_kW"] = setting_kW
    tolerance = (1 + pump["torque_tolerance"]) * pump["speed_ceiling_rpm"] / pump["rated_motor_rpm"]
    if motor_kW == 37:
        pump["combined_shaft_limit_kW"] = min(setting_kW + 2.6, 45 / tolerance)
    drive["peak_kW"] = pump["combined_shaft_limit_kW"] * tolerance
    section.update(name=PUMPS[cc], displacement_cm3_rev=cc, power_limit_kW=setting_kW)
    section["zero_stroke_loss_kW"] = nominal["zero_stroke_loss_kW"] * cc / 180 * (1 if reference else 1.30)
    if reference:
        section["efficiency_maps"] = deepcopy(nominal["efficiency_maps"])
    if cc == 140:
        # HP3V catalogue gives total-efficiency contours but no independent
        # full-stroke leakage/power pair at 1,480 rpm. Keep the surrogate's
        # leakage and bound the mechanical efficiency by the 92% contour.
        for point in section["efficiency_maps"][0]["points"]:
            point[2] = min(point[2], .92 / point[1])
    drive["idle_kW"] = section["zero_stroke_loss_kW"] + drive["idle_kW"] - 2.964
    if md:
        cfg["decompression"]["path"][0].update(md)
    return data


def screen(data):
    model, cylinder, settings, _ = configure(data, 300)
    process = data["cycle_model"]["process"]
    run = periodic_run(model, cylinder, process["bulk_density_kg_m3"], process["feed_s"],
                       settings, STEPS_S[1])
    return run.get("cycle_s"), run.get("reason")


def run_case(tag, data, out=None):
    path = f"calc/T-1.9c/params/params.{tag}.yaml"
    write_yaml(path, data)
    return gates(["--params", path, "--criteria", CRITERIA, "--gates", "G-PFACE,G-DOSE,G-CYCLE",
                  "--out", str(out or f"gates.t19c.{tag}.json")])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screen", action="store_true")
    parser.add_argument("--cc", type=int, default=180)
    parser.add_argument("--motor", type=int, default=30)
    parser.add_argument("--setting", type=float, default=33.4)
    parser.add_argument("--density", type=int, default=90)
    parser.add_argument("--tag")
    parser.add_argument("--lc40", action="store_true")
    parser.add_argument("--reference", action="store_true")
    args = parser.parse_args()
    if args.screen:
        for cc in PUMPS:
            for kW in (33.4, 36., 38., 40., 42.):
                print(cc, kW, screen(params(cc, 30 if kW == 33.4 else 37, kW, 90)), flush=True)
    else:
        sys.exit(run_case(args.tag, params(args.cc, args.motor, args.setting, args.density,
                                          reference=args.reference, md=MD if args.lc40 else None)))

