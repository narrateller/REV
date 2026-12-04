"""Screen shaft settings before unchanged, two-density v6 acceptance replays."""

from concurrent.futures import ProcessPoolExecutor

from budget import dump_json
from cycle import HERE, MD, STEPS_S, params, screen


def evaluate(case):
    cc, motor_kW, setting_kW, mode = case
    p = params(cc, motor_kW, setting_kW, 90, md=MD)
    if mode == "catalog_contour":
        for point in p["cycle_model"]["pump"]["pump_set"][0]["efficiency_maps"][0]["points"]:
            point[2] = .92 / point[1]
    physical_s, reason = screen(p)
    handover_s = p["cycle_model"]["process"]["handover_interlock_s"]
    return dict(pump_cc=cc, motor_kW=motor_kW, power_setting_kW=setting_kW,
                mode=mode, cycle_s=physical_s+handover_s if physical_s is not None else None, reason=reason)


if __name__ == "__main__":
    cases = [(cc, 30, kW) for cc in (125, 180) for kW in (30, 32, 33.4)]
    cases += [(140, 30, 33.4)]
    cases += [(180, 37, n/2) for n in range(67, 77)]
    cases += [(cc, 37, kW) for cc in (125, 140) for kW in (35.5, 36., 36.5, 38., 42.)]
    cases = [(*case, "conservative") for case in cases]
    cases += [(140, 30 if kW == 33.4 else 37, kW, "catalog_contour") for kW in (33.4, 36., 36.5, 37.)]
    with ProcessPoolExecutor(max_workers=4) as executor:
        rows = list(executor.map(evaluate, cases))
    dump_json(HERE / "search.json", dict(
        mesh_step_s=STEPS_S[1], bulk_density_kg_m3=90, rows=rows,
        note="Предварительный экран. Для 140 см³ также контроль по верхней изолинии КПД 92 %. "
             "Критерием допуска служит двухточечная огибающая G-CYCLE после сходимости.",
    ))

