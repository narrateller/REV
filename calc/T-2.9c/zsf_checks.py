"""Check ZSF command sequencing, all supply/vent paths, and closing margin."""

from build_scheme import (PILOT_IN, PILOT_OFF, PILOT_ON, PILOT_OPEN_GUARDS, PILOT_OUT,
                          PILOT_PHASES, REMOVED_ELEMENTS, REMOVED_LINES, RETURN_GUARDS)
from pilot_close import fastest_closing_s


CASES = (
    ("remove_ZSF", "circuit", ("elements", "ZSF"), None, True),
    ("reverse_ZSF", "circuit", ("elements", "ZSF", "ports", "A"), "AH", True),
    ("return_through_cover_MA", "circuit", ("elements", "ZSF", "ports", "B"), "MA", True),
    ("no_piloted_reverse", "circuit", ("elements", "ZSF", "states", "piloted"), ["A>B"], True),
    ("open_ZSF_in_press", "interlocks", ("phases", "press", "commands", "ZSF"), "piloted", True),
    ("pilot_enabled_in_press", "interlocks", ("phases", "press", "commands", "XZV"), "supply", True),
    ("ZSF_not_closed_for_press", "interlocks", ("phases", "press", "additional_conditions"),
     ("drop", "zsf_closed"), True),
    ("pilot_open_at_eject", "interlocks", ("zsf_sequence", "open_at"), "eject_complete", True),
    ("open_pilot_while_unloading", "interlocks", ("phases", "unload", "commands", "XZV"), "supply", True),
    ("ZSF_release_above_3bar", "interlocks", ("zsf_sequence", "open_conditions"),
     ("drop", "cap2_bar <= 3"), True),
    ("open_without_decompression", "interlocks", ("switching_windows", "zsf_after_unload", "conditions"),
     ("drop", "unload_complete"), True),
    ("eject_with_reverse_flow", "interlocks", ("phases", "eject", "entry_conditions"),
     ("drop", "cap_at_or_below_tf"), True),
    ("return_without_open_feedback", "interlocks", ("phases", "return", "conditions"),
     ("drop", "zsf_open"), True),
    ("return_ignores_closed_feedback", "interlocks", ("phases", "return", "conditions"),
     ("drop", "not zsf_closed"), True),
    ("return_without_pilot_pressure", "interlocks", ("phases", "return", "conditions"),
     ("drop", "zsf_x_bar >= 30"), True),
    ("continue_after_pilot_loss", "interlocks", ("phases", "return", "on_loss"), "ignore", True),
    ("pilot_loss_keeps_return_flow", "interlocks", ("faults", "zsf_pilot_loss", "commands", "VR"),
     "retract", True),
    ("pilot_loss_keeps_P1", "interlocks", ("faults", "zsf_pilot_loss", "commands", "P1"), "run", True),
    ("remove_open_feedback", "circuit", ("elements", "ZSO"), None, True),
    ("position_fault_ignored", "interlocks", ("zsf_sequence", "fault"), "ignore", True),
    ("remove_position_diagnostic", "interlocks", ("phases", "return", "conditions"),
     ("drop", "zsf_position_valid"), True),
    ("close_ZSF_while_moving", "interlocks", ("zsf_sequence", "close_conditions"), [], True),
    ("close_ZSF_too_early", "interlocks", ("zsf_sequence", "close_at"), "return_start", True),
    ("remove_open_damper_D00", "circuit", ("elements", "OXO"), None, True),
    ("shunt_open_damper_D00", "circuit", ("elements", "XZV", "ports", "P"), "XZS", True),
    ("wrong_open_damper_D00", "circuit", ("elements", "OXO", "diameter_mm"), 1.35, True),
    ("remove_close_orifice", "circuit", ("elements", "OXC"), None, True),
    ("oversize_close_orifice", "circuit", ("elements", "OXC", "diameter_mm"), 1.6, True),
    ("widen_close_tolerance", "circuit", ("elements", "OXC", "diameter_tolerance_mm"), 0.10, True),
    ("shunt_close_orifice", "circuit", ("elements", "CZX", "states", "check"), ["A>B", "B>A"], True),
    ("invert_X_check", "circuit", ("elements", "CZX", "states", "check"), ["B>A"], True),
    ("pressurize_X_when_deenergized", "circuit", ("elements", "XZV", "default_state"), "supply", True),
    ("control_loss_opens_MBT", "interlocks", ("faults", "zsf_pilot_loss", "commands", "MBT"), "open", True),
)


def errors(circuit, logic, params, sources, make_graph, find_route):
    elements, lines = circuit["elements"], circuit["lines"]
    phases = logic["phases"]
    errors = []

    def require(ok, message):
        if not ok:
            errors.append(message)

    def route(links, route_spec):
        start, end, through = route_spec
        return find_route(elements, links, (start, end), through)

    require(not REMOVED_ELEMENTS & elements.keys() and not REMOVED_LINES & lines.keys(),
            "MF and the dedicated Double-B pilot line must be absent")
    zsf = elements.get("ZSF", {})
    require(zsf.get("ports") == {"A": "PF", "B": "AH", "X": "XZC"}
            and zsf.get("plugged_ports") == ["P"]
            and zsf.get("default_state") == "fill"
            and zsf.get("states") == {"fill": ["A>B"], "piloted": ["A>B", "B>A"]},
            "ZSF: require passive A→B and B→A only with pilot; check A/B/X ports")
    require(elements["CYM"]["ports"].get("A") == "AH" and
            elements.get("MAI", {}).get("ports") == {"A": "MA", "B": "AH"},
            "MA: cylinder and ZSF.B must share a direct interface upstream of the cover channels")
    for tag, sensor in (("ZSO", "zsf_open"), ("ZSC", "zsf_closed"), ("ZSV", "zsf_position_valid"),
                        ("PTZF", "zsf_feed_bar"), ("PTZX", "zsf_x_bar")):
        require(elements.get(tag, {}).get("sensor") == sensor, f"missing feedback {tag}/{sensor}")
    require(elements.get("PTZX", {}).get("ports") == {"M": "XZC"},
            "sense pilot pressure at chamber X after the closing orifice")

    sequence = logic.get("zsf_sequence", {})
    opening = logic["switching_windows"].get("zsf_after_unload", {})
    closing = logic["switching_windows"].get("zsf_after_return", {})
    require(sequence.get("open_at") == "unload_complete"
            and sequence.get("opening_phases") == list(PILOT_PHASES)
            and set(PILOT_OPEN_GUARDS) <= set(sequence.get("open_conditions", []))
            and set(PILOT_OPEN_GUARDS) <= set(opening.get("conditions", []))
            and sequence.get("supply") == opening.get("commands") == PILOT_ON,
            "ZSF: both independent cap ≤3 bar, valid position, settled ram and unload completion before X")
    require(sequence.get("close_at") == "return_complete"
            and "ram_stopped" in sequence.get("close_conditions", [])
            and "ram_stopped" in closing.get("conditions", [])
            and sequence.get("vent") == closing.get("commands") == PILOT_OFF
            and sequence.get("open_feedback") == "zsf_open" and sequence.get("closed_feedback") == "zsf_closed"
            and sequence.get("fault") == "zsf_position_fault"
            and 0 < sequence.get("open_timeout_s", 0) <= .427
            and 0 < sequence.get("close_timeout_s", 0) <= 1.05,
            "ZSF: timed position proof, vent only after stopped return, latch sensor failures")
    require(sequence.get("return_live_fault") == "zsf_pilot_loss"
            and phases["return"].get("on_loss") == "zsf_pilot_loss_or_stop"
            and set(RETURN_GUARDS + ["mbt_locked"]) <= set(phases["return"].get("conditions", [])),
            "return: full open, live X pressure and valid position required throughout movement")
    require("cap_at_or_below_tf" in phases["eject"].get("entry_conditions", []),
            "eject: cap pressure must not drive oil into TF at the beginning of motion")
    require({"zsf_closed", "zsf_position_valid"} <= set(
        logic["safety_outputs"]["start_proof"].get("conditions", [])), "ZSF: inhibit start on bad position")
    for name, config in phases.items():
        enabled = name in PILOT_PHASES
        states = PILOT_ON if enabled else PILOT_OFF
        commands = logic["defaults"]["common_commands"] | config["commands"]
        require(all(commands.get(tag) == state for tag, state in states.items()),
                f"{name}: ZSF pilot enabled outside permitted phases or missing when needed")
        if name in ("gate_open", "eject"):
            links = make_graph(elements, commands, errors)
            require(not any(find_route(elements, links, pair) for pair in (
                ("P1.P", "CYM.A"), ("ALP.A", "CYM.A"), ("CYM.A", "T0.E"),
            )) and commands.get("MR", "closed") == "closed",
                    f"{name}: keep main pressure supply, decompression and main regeneration isolated")
        if name in ("closed_ports", "regen", "press", "hold"):
            guards = set(config.get("conditions", [])) | set(config.get("additional_conditions", []))
            require({"zsf_closed", "zsf_position_valid"} <= guards,
                    f"{name}: pressurization requires valid closed feedback")
    for name in ("zsf_pilot_loss", "zsf_position_fault"):
        commands = logic["faults"].get(name, {}).get("commands", {})
        require(commands.get("VR") == "center" and commands.get("P1") == "off"
                and commands.get("LR") == "closed" and commands.get("MBT") == "closed",
                f"{name}: remove return drive, isolate LP and MBT")

    engineering = sources["engineering_screen"]
    catalogue = sources["catalogs"]["zsf_2020"]
    open_links = make_graph(elements, PILOT_ON, errors)
    require(elements.get("OXO", {}).get("diameter_mm") == catalogue["pilot_nozzle_mm"]
            and route(open_links, PILOT_IN), "D00: Ø1,0 damper in the P port and forward check required")
    open_without_damper = make_graph({k: v for k, v in elements.items() if k != "OXO"}, PILOT_ON, errors)
    require(not find_route(elements, open_without_damper, (PILOT_IN[0], PILOT_IN[1])),
            "D00: pilot supply must not bypass opening damper")
    close_links = make_graph(elements, PILOT_OFF, errors)
    without_orifice = make_graph({k: v for k, v in elements.items() if k != "OXC"}, PILOT_OFF, errors)
    orifice = elements.get("OXC", {})
    diameter_mm = orifice.get("diameter_mm", 0)
    tolerance_mm = orifice.get("diameter_tolerance_mm", 0)
    unrestricted = find_route(elements, without_orifice, (PILOT_OUT[0], PILOT_OUT[1])) is not None
    calibrated = diameter_mm > 0 and not unrestricted and route(close_links, PILOT_OUT)
    close_s = (fastest_closing_s(params["cycle_model"], catalogue, engineering, diameter_mm + tolerance_mm)
               if calibrated else 0.)
    require(close_s >= 2 * engineering["r2_min_cutoff_s"],
            f"X discharge: t_close={close_s:.6f} s below 2×t_min; missing, bypassed or oversized orifice")
    require(calibrated and diameter_mm == engineering["trial_closing_orifice_mm"]
            and tolerance_mm == engineering["closing_diameter_tolerance_mm"]
            and lines.get("DZX", {}).get("p_design_bar", 1) <= engineering["normal_discharge_backpressure_bar"],
            "X discharge: calibrated 1.35 mm restriction and dedicated low-backpressure drain")
    require({(tag, port) for tag, row in elements.items() for port, net in row["ports"].items()
             if net == "XZC"} == {("ZSF", "X"), ("CZX", "B"), ("OXC", "A"), ("PTZX", "M")},
            "X chamber: only local throttle/check block and its pressure sensor may connect")
    return errors
