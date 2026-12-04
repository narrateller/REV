"""Screen both load paths with the T-1.9 beam model and local shop routing."""

from copy import deepcopy
from math import fsum, radians, tan
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "calc/T-1.9"), str(ROOT)]
from engineering import beam_screen, frame_screen, steel_kg


def compare_frames(rates, masses):
    output = {}
    finished_front_mm = 155
    stock_front_mm = 160
    for name in ("columns", "welded"):
        parts, checks = frame_screen(name)
        nominal_masses = {key: value[0] for key, value in parts.items()}
        current_masses = deepcopy(nominal_masses)
        current_masses["front_plate"] *= finished_front_mm / parts["front_plate"][1][2]
        front_delta_kg = nominal_masses["front_plate"] - current_masses["front_plate"]
        checks["front"] = beam_screen(finished_front_mm, 287.5)
        for key in ("front", "rear"):
            checks[key]["yield_safety"] = 265 / checks[key]["proof_MPa"]
        if name == "columns":
            # Keep preload, thread engagement and free span. The column blank
            # can be shortened by the same thickness delta.
            current_masses["columns"] *= (parts["columns"][1][2] - 15) / parts["columns"][1][2]
            connection = checks["VDI_2230_screen"]
            connection_yield = connection["yield_safety"]
            fatigue_factor = connection["fatigue_screen_safety"]
            detail = "Условие ресурса — накатанная М72×4 до ТО, подтверждение укладывается в маршрут подрядчика."
        else:
            connection = checks["window_IIW_screen"]
            connection["window_yield_safety"] = 265 / connection["window_proof_MPa"]
            connection_yield = connection["window_yield_safety"]
            fatigue_factor = connection["weld_safety"]
            detail = "Полный провар, наружный контроль и УЗК. Отпуск до обработки баз. FAT 71 — расчётное назначение по T-1.9."
        layout = masses["frame_shop"][name]
        weld_kg = steel_kg(layout["base_weld_length_mm"] * layout["base_weld_leg_mm"] ** 2 / 2)
        if name == "welded":
            # Two side plates, two ends each, double-V 60 degrees, flat root 4 mm.
            seam_area_mm2 = 2 * tan(radians(30)) * ((80 - 4) / 2) ** 2
            weld_kg += steel_kg(4 * 540 * seam_area_mm2)
        wire_kg = weld_kg / .90
        arc_h = weld_kg / layout["deposition_kg_h"]
        welding_h = arc_h / layout["arc_on_fraction"] + layout["fit_up_h"]
        metal = []
        for key, finished_kg in current_masses.items():
            stock_kg = finished_kg * (
                stock_front_mm / finished_front_mm if key == "front_plate" else 1.)
            cls = "alloy" if key in {"columns", "sleeves", "nuts_and_washers"} else "plate"
            stock_kg *= 1 + rates["stock_waste_fraction"][cls]
            metal.append(dict(part=key, finished_kg=finished_kg, stock_kg=stock_kg,
                              cost_RUB=stock_kg * rates["steel_RUB_kg"][cls]))
        contractor = [
            dict(parts=keys, work=operation,
                 mass_kg=fsum(current_masses[key] for key in keys),
                 labor_h=hours, cost_RUB=hours * rates["contractor_RUB_h"][rate])
            for keys, operation, hours, rate in layout["contractor"]
        ]
        shop_RUB = ((layout["cutting_h"] + welding_h) * rates["shop_RUB_h"]
                    + wire_kg * rates["wire_RUB_kg"] + arc_h * rates["shield_gas_RUB_arc_h"])
        minimum_yield = min(connection_yield, checks["front"]["yield_safety"],
                            checks["rear"]["yield_safety"])
        minimum_fatigue = min(fatigue_factor, checks["front"]["goodman_screen_safety"],
                              checks["rear"]["goodman_screen_safety"])
        mass_kg = fsum(current_masses.values()) + weld_kg
        total_RUB = shop_RUB + fsum(row["cost_RUB"] for row in metal + contractor)
        output[name] = dict(
            parts_kg=current_masses, mass_kg=mass_kg,
            old_mass_kg=fsum(nominal_masses.values()), front_saving_kg=front_delta_kg,
            cutting_h=layout["cutting_h"], welding_h=welding_h, filler_wire_kg=wire_kg,
            weld_deposit_kg=weld_kg, metal=metal, shop_cost_RUB=shop_RUB, contractor=contractor,
            total_RUB=total_RUB, total_RUB_kg=total_RUB/mass_kg,
            min_yield_factor=minimum_yield, min_fatigue_factor=minimum_fatigue,
            deflection_ok=all(checks[x]["axial_deflection_at_proof_mm"] <= .15 for x in ("front", "rear")),
            note=detail, checks=checks,
        )
    return output
