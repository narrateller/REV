"""Screen the floating punch and its replaceable entrance guides."""

import json
import math
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def evaluate_guide(spec, mass_kg):
    w, h = (spec[k] for k in ("punch_width_mm", "punch_height_mm"))
    I_mm4 = min(w*h**3, h*w**3)/12
    E_MPa = spec["E_MPa"]
    t = spec["bearing_thickness_mm"]
    contact_mm2 = spec["guide_bearing_length_mm"]*spec["guide_bearing_width_mm"]
    entry_X = spec["cassette_end_X_mm"]
    exit_X = spec["liner_end_X_mm"]
    alignment_mm = spec["alignment_mm"]
    guide_gap_mm = spec["guide_per_side_mm"]
    die_gap_mm = spec["liner_per_side_mm"]
    weight_N = spec["punch_mass_kg"] * 9.80665
    rows = {}
    for name, pose in spec["stroke_poses"].items():
        heel_X, face_X = (pose[key] for key in ("heel_X_mm","face_X_mm"))
        rear_support_X = max(heel_X, entry_X-spec["guide_length_mm"])
        front_support_X = min(face_X, exit_X)
        span_mm = front_support_X-rear_support_X
        if span_mm < spec["guide_bearing_length_mm"]:
            raise ValueError(f"{name}: the guide no longer has an engaged bearing land")
        overhang_mm = face_X-front_support_X
        front_gap_mm = die_gap_mm if face_X>entry_X else guide_gap_mm
        camber_angle = (front_gap_mm+guide_gap_mm)/span_mm
        axial_N = spec["proof_N"] if pose["travel_mm"]<=spec["press_end_mm"] else spec["eject_bound_N"]
        # At most the axial reaction times offset acts as a transverse
        # moment. Use full coupling float as eccentricity and conservatively
        # place the entire punch weight at the face for the lip reactions.
        moment_N_mm = axial_N*spec["radial_float_mm"]
        R_N = moment_N_mm/span_mm+weight_N*(1+overhang_mm/span_mm)
        pad_mm = R_N*t/(E_MPa*contact_mm2)
        # Position of the face in the lined part is constrained by the
        # continuous liner. Past that part, give no credit for the larger
        # front plate aperture and use tip on a two-bearing overhang.
        elastic_mm = (pad_mm*(1+2*overhang_mm/span_mm)
                      + weight_N*overhang_mm**2*(span_mm+overhang_mm)/(3*E_MPa*I_mm4)
                      + moment_N_mm*span_mm*overhang_mm/(6*E_MPa*I_mm4))
        geometric_mm = front_gap_mm+alignment_mm+camber_angle*overhang_mm
        if rear_support_X <= entry_X <= front_support_X:
            entry_geometric_mm = guide_gap_mm+alignment_mm
            entry_elastic_mm = pad_mm
        else:
            entry_geometric_mm, entry_elastic_mm = geometric_mm, elastic_mm
        rows[name] = {
            "guide_engagement_mm":entry_X-rear_support_X, "support_span_mm":span_mm,
            "face_overhang_mm":overhang_mm,"eccentric_moment_N_mm":moment_N_mm,
            "support_reaction_N":R_N,"at_entry_geometric_mm":entry_geometric_mm,
            "at_entry_elastic_mm":entry_elastic_mm,"at_entry_total_mm":entry_geometric_mm+entry_elastic_mm,
            "tip_geometric_mm":geometric_mm,"tip_elastic_mm":elastic_mm,"tip_total_mm":geometric_mm+elastic_mm,
            "tip_limit_location":"вкладыш" if not overhang_mm else "после вкладыша, в открытом тракте выдачи",
        }
    max_mm = max(row["at_entry_total_mm"] for row in rows.values())
    max_elastic_mm = max(row["at_entry_elastic_mm"] for row in rows.values())
    return {
        "mass_kg":mass_kg,"mass_pass":20<=mass_kg<=40, "worst_at_entry_mm":max_mm,
        "worst_entry_elastic_mm":max_elastic_mm, "entry_offset_pass":max_mm<=.3 and max_elastic_mm<=.15,
        "poses":rows, "min_punch_I_mm4":I_mm4,
        "scheme":"Кассета со сменными планками, выставленная по каналу. Плавающий хвостовик передаёт осевую нагрузку; "
                 "радиально пуансон опирается на кассету и вкладыш, шток на собственные направляющие.",
        "bounds":"Статический эскиз. Поперечный момент ограничен осевой силой через эксцентриситет до 2 мм, "
                 "поперечные удары и перекос от неоднородной дозы не нормированы. "
                 "Разъём удержания, трение торца под нагрузкой, плоскостность и упругость крепления кассеты требуют КД.",
        "sources":spec["sources"],
    }


if __name__ == "__main__":
    import yaml

    layout = yaml.safe_load((ROOT/"design/layout.a20.yaml").read_text(encoding="utf-8"))
    ledger = json.loads((ROOT/"calc/T-2.10/results.json").read_text(encoding="utf-8"))
    print(json.dumps(evaluate_guide(layout["punch_guide"], ledger["mass"]["additions"]["new.punch_guide"]["cad_kg"]),
                     ensure_ascii=False, indent=2))
