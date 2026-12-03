"""Materialize T-0.4c inputs from design records, without changing legacy settings."""

import argparse
from copy import deepcopy
from math import pi
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
RELEASE = "calc/T-2.9g/release_checks"
G_CIRCUIT = "design/hydraulics/T-2.9g_circuit.yaml"
C_CIRCUIT = "design/hydraulics/T-2.9c_circuit.yaml"
C_SOURCES = "calc/T-2.9c/sources.yaml"
F_SOURCES = "calc/T-2.9f/sources.yaml"
G_SOURCES = "calc/T-2.9g/sources.yaml"
PARAMS = {
    "t29g_cover": "calc/T-2.9g/params/params.t29g_cover.yaml",
    "t29g_budget": "calc/T-2.9g/params/params.t29g_budget.yaml",
    "t29c": "calc/T-2.9c/params/params.t29c.yaml",
    "t22k": "calc/T-2.2k/params/params.t22k.yaml",
    "t22d": "design/params.t22d.yaml",
    "A": "calc/T-2.6/params/params.t26a.yaml",
}
D1_ORIGINAL = "calc/T-2.9f/diagnostics/round2_trial_cover.yaml"
COMMANDS = ("pre_down", "prefill", "regen", "press", "unload", "gate_open", "eject",
            "return", "gate_close", "pre_up")


def load(path):
    return yaml.safe_load((ROOT / path).read_bytes())


def pilot_inputs(model, control, old_sources, independent):
    pilot = model["pilot"]
    eng = old_sources["engineering_screen"]
    consumers = [
        dict(name="spools", command=command, volume_L=pilot["valve_shift_budget_L"] / len(COMMANDS),
             source="params cycle_model.pilot.valve_shift_budget_L, equal allocation across ten commands")
        for command in COMMANDS
    ]
    consumers += [
        dict(name="DFE1Z", command="press", volume_L=pilot["dfe1z_shift_budget_L"],
             source="params cycle_model.pilot.dfe1z_shift_budget_L"),
        dict(name="regeneration", command="prefill", volume_L=model["rapid_pair"]["regen_pilot_shift_L"],
             source="params cycle_model.rapid_pair.regen_pilot_shift_L"),
        dict(name="MF", command="return", volume_L=model["valves"]["mf_extra_pilot_shift_L"],
             source="params cycle_model.valves.mf_extra_pilot_shift_L"),
        dict(name="XZV", command="gate_open",
             volume_L=(old_sources["catalogs"]["zsf_2020"]["pilot_volume_cm3"] + eng["opening_extra_volume_cm3"]) / 1000,
             source=f"{C_SOURCES}:catalogs.zsf_2020.pilot_volume_cm3, engineering_screen.opening_extra_volume_cm3"),
    ]
    if model["mp"]:
        consumers.append(dict(name="MP", command="return", volume_L=model["mp"]["pilot_shift_L"],
                              source="params cycle_model.mp.pilot_shift_L"))
    return dict(
        sections=control["sections"], independent_unloaders=independent, charge_priority=control["charge_priority"],
        control_source=(f"{G_CIRCUIT}:pilot_control" if independent else
                        "D-GK-34/35 and T-2.9c, common mode before T-2.9f; section labels from T-2.9g"),
        consumers=consumers,
        continuous_leaks=[dict(name="XZV", leak_L_min_at_100_bar=eng["extra_pilot_leak_L_min_at_100_bar"],
                               source=f"{C_SOURCES}:engineering_screen.extra_pilot_leak_L_min_at_100_bar")],
    )


def path_element(name, index, component, source, **data):
    # Zero length represents an algebraic loss. Null flow limits are project
    # passages without a catalogue ceiling, as opposed to purchased valves.
    return dict(name=name, flow_index=index, component=component, volume_L_after=0., K_after=1.,
                length_m=0., ID_mm=None, Q_max_L_min=None, source=source) | data


def line_volume_L(length_m, ID_mm):
    return length_m * pi / 4 * (ID_mm / 1000)**2 * 1000


def open_tank(circuit, source):
    bd, df = (circuit["elements"][name] for name in ("BD", "DFBD"))
    return dict(topology="open_tank", diffuser_length_m=df["length_m"], vented=bd["open_to_atmosphere"],
                diffuser_submergence_mm=bd["diffuser_min_head_mm"],
                BD_clearance_over_T0_max_mm=bd["bottom_z_mm"] - bd["T0_max_z_mm"],
                source=f"{source}:elements.BD/DFBD and requirements.T-2.3")


def flooded_discharge(cfg, loss, trial, assumptions, length_m, ID_mm, wall_mm, source):
    trf = trial["trf"]
    return dict(
        topology="lp_line", length_m=length_m, ID_mm=ID_mm, wall_mm=wall_mm,
        wall_modulus_Pa=trf["pipe_E_Pa"], darcy_factor=trf["physical_roughness_darcy_floor"],
        outlet_gauge_bar=cfg["discharge_backpressure_bar"], vapour_abs_bar=trf["two_phase_model"]["vapour_abs_bar"],
        local_loss_dp_bar=loss["dp_bar"], local_loss_Q_L_min=loss["Q_L_min"],
        opening_s=trial["md"]["response_typical_ms"] / 1000, closing_s=assumptions["normal_close_ms"] / 1000,
        post_close_transits=32,
        source=(f"{source}; {F_SOURCES}:trf, md and {G_SOURCES}:assumptions.normal_close_ms; "
                "local loss and backpressure from params; 32 transits from T-0.4c round 2"),
    )


def additions(name, model, circuit, old_circuit, trial, assumptions, old_sources):
    decompression = model["decompression"]
    md = trial["md"]
    is_g = name.startswith("t29g_")
    is_f = name == "t29f_D1"
    near = circuit["lines"]["D1"]
    orifice_tol_mm = round(assumptions["OR8_max_mm"] - assumptions["OR8_min_mm"], 6)
    md_input = path_element("MD", 0, "valve", f"{F_SOURCES}:md / RE 29406 / D-GK-33",
                            Q_max_L_min=md["rated_L_min"])
    orifice = path_element("OR8", 2 if is_g or is_f else 1, "orifice",
                           f"{G_CIRCUIT if is_g else C_CIRCUIT}:elements.OR8; "
                           f"upper tolerance {G_SOURCES}:assumptions.OR8_min_mm/OR8_max_mm",
                           d_tol_plus_mm=orifice_tol_mm)
    if is_g or is_f:
        if is_f:
            tube = trial["round2"]["D1"]
            OD_mm, wall_mm = tube["nominal_OD_wall_mm"]
            ID_mm, length_m = OD_mm - 2 * wall_mm, max(tube["length_m"])
            K_after = 1 + model["oil"]["bulk_modulus_Pa"] * ID_mm / (trial["trf"]["pipe_E_Pa"] * wall_mm)
            source = f"{F_SOURCES}:round2.D1, trf.pipe_E_Pa; ops/reports/T-2.9f/r2/GK_review.md"
            outlet_ID_mm, outlet_length_mm, outlet_wall_mm = trial["round2"]["low_side"]["trial_ID_length_wall_mm"]
            outlet_length_m = outlet_length_mm / 1000
            outlet_source = f"{F_SOURCES}:round2.low_side"
            orifice["source"] = f"{F_SOURCES}:or8; {G_SOURCES}:assumptions.OR8_min_mm/OR8_max_mm"
            discharge = flooded_discharge(decompression, decompression["path"][-1], trial, assumptions,
                                          outlet_length_m, outlet_ID_mm, outlet_wall_mm, outlet_source)
        else:
            ID_mm, length_m, K_after = near["DN_mm"], near["length_m"], 1.
            source = f"{G_CIRCUIT}:lines.D1 and TASK round 2 D2 (rigid steel)"
            df = circuit["elements"]["DFBD"]
            outlet_ID_mm, outlet_length_m = df["DN_mm"], df["length_m"]
            outlet_source = f"{G_CIRCUIT}:elements.DFBD"
            discharge = open_tank(circuit, G_CIRCUIT)
        path = [
            md_input,
            path_element("D1", 1, "line", source, length_m=length_m, ID_mm=ID_mm, K_after=K_after,
                         volume_L_after=line_volume_L(length_m, ID_mm)),
            orifice,
            path_element("diffuser", 3, "line", outlet_source, length_m=outlet_length_m, ID_mm=outlet_ID_mm),
        ]
    else:
        ID_mm = old_circuit["lines"]["D1"]["DN_mm"]
        length_m = near["length_m"]  # T-2.9c does not specify the length, per TASK round 3 R2.
        md_input.update(length_m=length_m, ID_mm=ID_mm, volume_L_after=line_volume_L(length_m, ID_mm))
        md_input["source"] += f"; {C_CIRCUIT}:lines.D1, assumed 10 mm per TASK round 3 R2"
        trf = trial["trf"]
        OD_mm, wall_mm = trf["pipe_od_wall_mm"][0]
        assert OD_mm - 2 * wall_mm == old_circuit["lines"]["TRF"]["DN_mm"]
        discharge = flooded_discharge(decompression, decompression["path"][-1], trial, assumptions,
                                      max(trf["length_sweep_m"]), OD_mm - 2 * wall_mm, wall_mm,
                                      f"{C_CIRCUIT}:lines.TRF and {F_SOURCES}:trf geometry")
        path = [orifice, md_input, path_element("TRF", 2, "line", discharge["source"])]
    return path, discharge, pilot_inputs(model, circuit["pilot_control"], old_sources, is_g or is_f)


def append_inputs(source, path, discharge, pilot):
    """Keep the original YAML and its comments byte-for-byte outside insertions."""
    doc = dict((key.value, value) for key, value in yaml.compose(source).value)
    model = dict((key.value, value) for key, value in doc["cycle_model"].value)
    dec = dict((key.value, value) for key, value in model["decompression"].value)
    lines = source.splitlines(keepends=True)

    def insertion(line, values, indent):
        rendered = yaml.safe_dump(values, allow_unicode=True, sort_keys=False, width=110)
        lines[line:line] = [" " * indent + row + "\n" for row in rendered.splitlines()]

    insertion(model["pilot"].end_mark.line, pilot, 4)
    insertion(dec["path"].end_mark.line, {"discharge": discharge}, 4)
    for node, element in reversed(list(zip(dec["path"].value, path, strict=True))):
        fields = {key.value for key, _ in node.value}
        last_value = node.value[-1][1]
        insertion(last_value.end_mark.line + 1, {k: v for k, v in element.items() if k not in fields}, 6)
    return "".join(lines)


def write_fixture(name, params):
    (HERE / f"{name}.params.yaml").write_text(
        yaml.safe_dump(params, allow_unicode=True, sort_keys=False, width=110), encoding="utf-8", newline="\n")


def materialize(update_params):
    circuit, old_circuit = load(G_CIRCUIT), load(C_CIRCUIT)
    trial, assumptions, old_sources = load(F_SOURCES), load(G_SOURCES)["assumptions"], load(C_SOURCES)
    for name, file in (PARAMS | {"t29f_D1": D1_ORIGINAL}).items():
        src_path = ROOT / file
        source = src_path.read_text(encoding="utf-8")
        model = yaml.safe_load(source)["cycle_model"]
        if "discharge" not in model["decompression"]:
            sourced = additions(name, model, circuit, old_circuit, trial, assumptions, old_sources)
            source = append_inputs(source, *sourced)
            if update_params and name != "t29f_D1":
                src_path.write_text(source, encoding="utf-8", newline="\n")
        if name == "t29f_D1":
            (HERE / "t29f_D1.params.yaml").write_text(source, encoding="utf-8", newline="\n")
    cover = load(PARAMS["t29g_cover"])
    model = cover["cycle_model"]
    cfg = model["decompression"]
    loss = load(PARAMS["t29c"])["cycle_model"]["decompression"]["path"][-1]
    no_BD_path = f"{RELEASE}/mutation_no_BD.yaml"
    dlp = load(no_BD_path)["lines"]["DLP"]
    no_BD = flooded_discharge(cfg, loss, trial, assumptions, dlp["length_m"], dlp["ID_mm"],
                              trial["trf"]["pipe_od_wall_mm"][0][1], f"{no_BD_path}:lines.DLP")
    low_BD_path = f"{RELEASE}/mutation_low_BD.yaml"
    coupled_path = f"{RELEASE}/mutation_coupled_pilot.yaml"
    cases = {
        "mutation_coupled_pilot": [("pilot", "independent_unloaders",
                                   load(coupled_path)["pilot_reservation"]["independent_unloaders"]),
                                  ("pilot", "control_source", f"{coupled_path}:pilot_reservation")],
        "mutation_no_BD": [("decompression", "discharge", no_BD)],
        "mutation_low_BD": [("decompression", "discharge", open_tank(load(low_BD_path), low_BD_path))],
        "mutation_diffuser_0p31": [("decompression", "discharge", cfg["discharge"] | {
            "diffuser_length_m": .31, "source": "TASK T-0.4c mutation against the 0.30 m limit"})],
    }
    for name, changes in cases.items():
        params = deepcopy(cover)
        for section, key, value in changes:
            params["cycle_model"][section][key] = value
        if name == "mutation_no_BD":
            params["cycle_model"]["decompression"]["path"][-1] = {
                **loss, **path_element("TRF", 3, "line", no_BD["source"])}
        write_fixture(name, params)
    params = deepcopy(cover)
    params["cycle_model"]["decompression"]["path"][2].update(
        d_mm=9.7, source="TASK T-0.4c fixture OR8 9.7 mm with the design upper tolerance")
    write_fixture("mutation_or8_9p7", params)
    params = load(HERE / "t29f_D1.params.yaml")
    params["cycle_model"]["oil"]["cap_dead_L"] = 3.
    write_fixture("mutation_cap_dead_3L_long_D1", params)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--update-params", action="store_true")
    materialize(parser.parse_args().update_params)
