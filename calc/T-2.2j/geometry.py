"""Rebuild the T-2.2 reference and compare dry cover masses in OpenCASCADE."""

from math import cos, hypot, pi, sin
from pathlib import Path
import re
import subprocess


def polar(radius_mm, angle_deg, z_mm):
    angle_rad = angle_deg * pi / 180
    return [radius_mm * cos(angle_rad), radius_mm * sin(angle_rad), z_mm]


def screen(candidate, cover, inputs):
    d_mm = candidate["d_mm"]
    thickness_mm = cover["thickness_mm"]
    r0, r1 = candidate["front_r_mm"], candidate["rear_r_mm"]
    n = candidate["n"]
    L_mm = hypot(thickness_mm, r1 - r0)
    # Inclined cylindrical drill section in any XY plane is an ellipse.
    # Its circumscribed circle gives a lower bound on every gap in that plane.
    projected_radius_mm = d_mm / 2 * L_mm / thickness_mm
    deg = 360 / n
    candidates = {
        "M36": minimum_to_grid(r0, r1, thickness_mm, 0, 225, 11.25, 19.5),
        "M36_bearing_patch": minimum_to_grid(
            r0, r1, thickness_mm, thickness_mm, 225, 11.25,
            inputs["nominal_M36_bearing_R_mm"],
        ),
        "ZSF_studs": minimum_to_grid(
            r0, r1, thickness_mm, thickness_mm - cover["ZSF_blind_hole_depth_mm"],
            120, 22.5, 15.3,
        ),
        "MJT_nut_OD60": minimum_to_grid(
            r0, r1, thickness_mm, thickness_mm, 120, 22.5, inputs["nominal_MJT_nut_R_mm"],
        ),
        "ZSF_bore": {
            "axis_xyz_mm": [r0, 0, 0],
            "reference_xyz_mm": [cover["through_ZSF_ID_mm"] / 2 + inputs["pressure_bore_entry_R_mm"], 0, 0],
            "clearance_to_axis_mm": r0 - cover["through_ZSF_ID_mm"] / 2
            - inputs["pressure_bore_entry_R_mm"],
        },
        "barrel_seat_and_seal_envelope": {
            "axis_xyz_mm": [r0, 0, 0],
            "reference_xyz_mm": [inputs["chamber_inner_R_mm"], 0, 0],
            "clearance_to_axis_mm": inputs["chamber_inner_R_mm"] - r0,
        },
        "ZSF_body_OD212_projection": {
            "axis_xyz_mm": [r1, 0, thickness_mm],
            "reference_xyz_mm": [inputs["conservative_ZSF_body_R_mm"], 0, thickness_mm],
            "clearance_to_axis_mm": r1 - inputs["conservative_ZSF_body_R_mm"],
        },
    }
    for row in candidates.values():
        row["nominal_sharp_bore_lower_bound_mm"] = row["clearance_to_axis_mm"] - projected_radius_mm
    return {
        **candidate, "L_mm": L_mm, "L_over_D": L_mm / d_mm,
        "angles_deg": [i * deg for i in range(n)],
        "axis_ends_xyz_mm": [
            [polar(r0, i * deg, 0), polar(r1, i * deg, thickness_mm)] for i in range(n)
        ],
        "projected_radius_mm": projected_radius_mm,
        "ligament_screen": candidates,
        "minimum_nominal_sharp_bore_lower_bound_mm": min(
            row["nominal_sharp_bore_lower_bound_mm"] for row in candidates.values()
        ),
        "sharp_volume_L": n * pi / 4 * d_mm**2 * L_mm / 1e6,
    }


def minimum_to_grid(front_r_mm, rear_r_mm, thickness_mm, z_start_mm,
                    reference_r_mm, pitch_offset_deg, reference_feature_r_mm):
    x, y, _ = polar(reference_r_mm, pitch_offset_deg, 0)
    slope = (rear_r_mm - front_r_mm) / thickness_mm
    z_mm = (
        min(thickness_mm, max(z_start_mm, (x - front_r_mm) / slope)) if slope else z_start_mm
    )
    r_mm = front_r_mm + slope * z_mm
    return {
        "axis_xyz_mm": [r_mm, 0, z_mm],
        "reference_xyz_mm": [x, y, z_mm],
        "reference_feature_radius_mm": reference_feature_r_mm,
        "clearance_to_axis_mm": hypot(x - r_mm, y) - reference_feature_r_mm,
    }


def candidate_geo(source, study, thickness_mm, fillet_mm):
    # Copy the identical ZSF and bolt cuts from the accepted T-2.2 source.
    # Its OCC coordinates are the manufacturing-axis convention used here.
    zsf_geo, sep, remainder = source.partition("Cylinder(4122)")
    assert sep and zsf_geo.rstrip().endswith("};")
    fixed_tools = remainder[remainder.index("Cylinder(4130)") : remainder.index('Printf("VOL')]
    fixed_tools = fixed_tools.replace("rounded_volumes[0]", "fixed_pressure_body[0]")
    text = zsf_geo + "\n".join((
        'Printf("BLANK %.15g", Mass Volume{101});',
        "zsf_cover[] = BooleanIntersection{Volume{101};}{Volume{tool[]};};",
        'Printf("ZSF %.15g", Mass Volume{zsf_cover[0]});',
        "Delete{Volume{zsf_cover[]};}",
        "fixed_pressure_body[] = BooleanDifference{Volume{101}; Delete;}{Volume{tool[]}; Delete;};",
    )) + "\n" + fixed_tools
    text += 'Printf("FIXED %.15g", Mass Volume{cap[0]});\n'
    tags, edge_selectors = [], []
    radius_mm = study["d_mm"] / 2
    radius_box_mm = study["projected_radius_mm"] + 1
    for index, (front, rear) in enumerate(study["axis_ends_xyz_mm"]):
        # Extend beyond both planes so slanted entrances remain complete ellipses.
        span = [b - a for a, b in zip(front, rear)]
        start = [a - 0.2 * d for a, d in zip(front, span)]
        delta = [1.4 * d for d in span]
        tags.append(str(6000 + index))
        text += f"Cylinder({tags[-1]}) = {{{','.join(str(x) for x in [*start, *delta, radius_mm])}}};\n"
        for end_id, (x, y, z) in enumerate((front, rear)):
            box = [x - radius_box_mm, y - radius_box_mm, z - 0.01,
                   x + radius_box_mm, y + radius_box_mm, z + 0.01]
            selector = f"e{index}_{end_id}"
            edge_selectors.append(
                f"{selector}[] = Curve In BoundingBox {{{','.join(str(v) for v in box)}}};"
            )
    text += (
        "new_cap[] = BooleanDifference{Volume{cap[0]}; Delete;}{"
        + f"Volume{{{','.join(tags)}}}; Delete;}};\n"
        + 'Printf("SHARP %.15g", Mass Volume{new_cap[0]});\n'
    )
    text += "\n".join(edge_selectors) + "\n"
    curves = ",".join(f"e{i}_{e}[]" for i in range(len(tags)) for e in (0, 1))
    text += f"ma_edges[] = {{{curves}}};\n"
    text += 'Printf("MA_EDGE_COUNT %g", #ma_edges[]);\n'
    text += f"Fillet {{new_cap[0]}} {{ma_edges[]}} {{{fillet_mm}}}\n"
    text += 'finished_cap[] = Volume{:};\nPrintf("FINISHED_COUNT %g", #finished_cap[]);\n'
    text += 'Printf("ROUNDED %.15g", Mass Volume{finished_cap[0]});\n'
    return text


def measure(exe, path):
    process = subprocess.run(
        [str(exe), path.name, "-parse_and_exit", "-nopopup", "-nt", "1"],
        cwd=path.parent, capture_output=True, timeout=180,
    )
    output = (process.stdout + process.stderr).decode(errors="replace").replace("\r", "\n")
    names = ("VOL", "BLANK", "ZSF", "FIXED", "SHARP", "ROUNDED",
             "MA_EDGE_COUNT", "FINISHED_COUNT", "FLUTE_EDGE_COUNT", "BLOCK",
             "GALLERY_COUNT", "BLOCK_SHELL_COUNT", "STEEL")
    if process.returncode or "Error" in output:
        raise RuntimeError(output)
    return {
        name: float(value)
        for name, value in re.findall(rf"(?m)^({'|'.join(names)}) ([\d.eE+-]+)$", output)
    }


def with_dry_flutes(geo, pocket, cover):
    """Cut identical, bull-nose-milled open pockets between M36 pads."""
    c_mm, r_mm, z_mm, floor_R_mm = (
        pocket[key] for key in ("center_r_mm", "cutter_r_mm", "floor_z_mm", "floor_R_mm")
    )
    t_mm = cover["thickness_mm"]
    text = [geo]
    holes, floor_edges = [], []
    for i in range(pocket["n"]):
        x, y, _ = polar(c_mm, i * 360 / pocket["n"], 0)
        holes.append(f"mill[{i}]")
        text.append(f"mill[{i}] = newv; Cylinder(mill[{i}]) = "
                    f"{{{x:.14g},{y:.14g},{z_mm},0,0,{t_mm-z_mm+10},{r_mm}}};")
        b = r_mm + .1
        floor_edges.append(f"floor{i}[]")
        text.append(f"floor{i}[] = Curve In BoundingBox "
                    f"{{{x-b:.14g},{y-b:.14g},{z_mm-.01},{x+b:.14g},{y+b:.14g},{z_mm+.01}}};")
    text.extend((
        f"floor_edges[] = {{{','.join(floor_edges)}}};",
        'Printf("FLUTE_EDGE_COUNT %g", #floor_edges[]);',
        f"Fillet {{{','.join(holes)}}} {{floor_edges[]}} {{{floor_R_mm}}}",
        "tools_and_cap[] = Volume{:};",
        "tools_and_cap[] -= {finished_cap[0]};",
        "dry_cap[] = BooleanDifference{Volume{finished_cap[0]}; Delete;}"
        "{Volume{tools_and_cap[]}; Delete;};",
        'Printf("VOL %.15g", Mass Volume{dry_cap[0]});',
    ))
    return "\n".join(text) + "\n"


def run_brep(exe, source, study, cover, inputs, scratch):
    geo = Path(__file__).with_name("oblique_volume.geo")
    blank = candidate_geo(source, study, cover["thickness_mm"], inputs["fillet_mm"])
    geo.write_text(with_dry_flutes(blank, inputs["dry_pockets"], cover), encoding="utf-8", newline="\n")
    replay = scratch / "reference.geo"
    replay.write_text(source, encoding="utf-8")
    old_volume = measure(exe, replay)["VOL"]
    measured = measure(exe, geo)
    assert measured["MA_EDGE_COUNT"] == 2 * study["n"], measured
    assert measured["FINISHED_COUNT"] == 1, measured
    assert measured["FLUTE_EDGE_COUNT"] == inputs["dry_pockets"]["n"], measured
    assert measured["FIXED"] > measured["SHARP"] > measured["ROUNDED"] > old_volume, measured
    return {
        "blank_L": measured["BLANK"] / 1e6,
        "ZSF_L": measured["ZSF"] / 1e6,
        "legacy_MA_L": (measured["FIXED"] - old_volume) / 1e6,
        "oblique_MA_sharp_L": (measured["FIXED"] - measured["SHARP"]) / 1e6,
        "oblique_MA_rounded_L": (measured["FIXED"] - measured["ROUNDED"]) / 1e6,
        "steel_excluding_MA_L": measured["FIXED"] / 1e6,
        "legacy_cover_steel_L": old_volume / 1e6,
        "oblique_cover_steel_L": measured["ROUNDED"] / 1e6,
        "finished_cover_steel_L": measured["VOL"] / 1e6,
        "dry_pockets_L": (measured["ROUNDED"] - measured["VOL"]) / 1e6,
        "oblique_face_fillet_edge_count": int(measured["MA_EDGE_COUNT"]),
    }
