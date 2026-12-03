"""Source-qualified input bounds for the T-2.6 G-CYCLE model."""

from math import fsum, isclose
from operator import ge, le

from ..gate_report import InputError, params_schema, validate
from .drive import linear_value
from .hydraulics import BAR_PA
from .inputs import FLOW, GRAVITY_M_S2, cylinder_from, metering_areas_m2
from .pilot import extra_shift_volume_L
from .sequence import DEFAULT_TAIL_ORDER, Prechamber, SEQUENCE_SOURCE


ENGINEERING = "calc/T-2.6/cycle/sources.yaml engineering_inputs"
STUDY = "calc/T-2.6/sources.yaml study"
REGULATOR = "calc/T-2.1/sources.yaml engineering.dfe1z_main_shaft_limit_kW"
GATE_TRIAL = "calc/T-1.7d/round2.py OPTIONS"
MOTION = "calc/T-2.6/cycle/x1_calc.py motions"
BASE_CAM = "calc/T-1.2b/shoe_load.py design_lock"
A_CAM = "calc/T-2.2f/candidates.py drive, A_90"
BASE_RETURN = "calc/T-2.6/cycle/drive.py scenario: 6000 N + excess shoe weight from T-1.2b design_lock"
A_RETURN = "calc/T-2.6/cycle/compare.py CandidateStudy.configuration: 6000 N + excess shoe weight from T-2.2f A_90"
UNLOAD_ALLOWANCE_S = .20
RELEASE_SOURCE = "T-0.4b round_2 / D-GK-30, D-OP-28: valve_switch_s + max(t_to_eject_entry_s, t_to_release_guard_s)"
T29C_INPUTS = "calc/T-2.9c/sources.yaml engineering_screen"
GUARD_SOURCE = "design/hydraulics/T-2.9c_interlocks.yaml gate_cap_pressure.true_pressure_max_bar"
EJECT_PROOF_MARGIN_BAR = .05
EJECT_SOURCE = f"T-2.9c cycle_checks.check_early_opening / {T29C_INPUTS}.decompression_proof_margin_bar"
TRANSIENT_SOURCE = "design/params.schema.yaml $defs.cycle_transient_qualification / TASK T-0.4c"
MD_MAX_L_MIN = 1100.  # D-GK-33, provisional until Rexroth confirms the MD rating.

MINIMUMS = (
    ("process.valve_switch_s", .070, f"{ENGINEERING}.valve_allowance_s (24 + 20 + 26 ms)"),
    ("process.hold_s", .30, f"{ENGINEERING}.hold_s"),
    ("process.unload_s", UNLOAD_ALLOWANCE_S, f"{ENGINEERING}.unload_s"),
    ("process.feed_s", .64, f"{STUDY}.feed_s"),
    ("process.handover_interlock_s", .02,
     "design/hydraulics/T-1.6_interlocks.yaml handover_regen_press.modeled_switch_budget_s (90 − 70 ms)"),
    ("pump.destroke_s", .110, "RE 92088, calc/T-2.1/sources.yaml catalogs.dfe1z.destroke_ms_at_100bar"),
    ("pump.onstroke_s", .105, "RE 92088, calc/T-2.1/sources.yaml catalogs.dfe1z.onstroke_ms_at_100bar"),
    ("pump.control_delay_s", .010, "calc/T-2.6/cycle/drive.py PV180Drive.control_delay_s"),
    ("pilot.valve_response_s", .050, "calc/T-1.6/sources.yaml revision.pilot.valve_response_s"),
    ("mechanics.gate_residual_N", 100_000, f"{STUDY}.residual_gate_force_N"),
    ("mechanics.gate_breakaway_N", 10_000, f"{MOTION}: gate_open"),
    ("mechanics.gate_close_N", 8_000, f"{MOTION}: gate_close"),
    ("mechanics.rapid_return_resistance_N", 40_000, f"{MOTION}: rapid return"),
    ("mechanics.main_guide_N", 8_000, f"{MOTION}: main punch guide"),
    ("mechanics.pre_guide_N", 5_000, "calc/T-2.6/cycle/drive.py scenario: shoe guide"),
    ("mechanics.die_ejection_N", 100_000, "calc/T-1.2b/shoe_load.py EJECTION_FORCE_N"),
    ("mechanics.transfer_edge_N", 12_000, "calc/T-1.2b/shoe_load.py closed_zone_B edge_drag_N"),
    ("mechanics.gate_mu", .15, "calc/T-2.6/cycle/evaluate.py configure: gate_open_residual_friction_N"),
    ("rapid_pair.float_drag_N", 8_000, f"{ENGINEERING}.prefill_auxiliary_cylinders.main_float_drag_kN"),
    ("outlet.crumbs_N", 5_000, "calc/T-2.6/cycle/evaluate.py configure: stack load"),
    ("material.scale_MPa", 56.89401598364152, "calc/T-1.1/curve.yaml models.power.scale_MPa"),
    ("material.lateral_K", .45, "calc/T-1.1/curve.yaml K.base"),
    ("material.wall_mu", .25, "calc/T-1.1/curve.yaml mu.base"),
)

MAXIMUMS = (
    ("oil.bulk_modulus_Pa", 1.4e9, f"{ENGINEERING}.bulk_modulus_Pa"),
    ("mechanics.crosshead_accel_m_s2", 5, f"{ENGINEERING}.rapid_accel_m_s2"),
    ("mechanics.gate_accel_m_s2", 40, f"{GATE_TRIAL}.gate_accel_m_s2"),
    ("lp.delivery_L_min", 180, f"{GATE_TRIAL}.lp_flow_L_min"),
    ("pump.delivery_fraction", 1, "RE 92050: unity at nominal catalogue delivery"),
    ("pump.regulator_fraction", 1, "calc/T-2.6/cycle/operating_point.py OperatingPoint.regulator_fraction"),
    ("pump.rated_motor_rpm", 1480, "MEC OMT3-IE3 200L-4, calc/T-2.1/sources.yaml catalogs.motor.rated_rpm"),
    ("pump.nominal_regulator_kW", 33.5, REGULATOR),
    ("valves.zsf_max_L_min", 1600, "RE 20478, calc/T-2.6/sources.yaml round2.suction.case_2_flow_L_min"),
)

METERING_MAXIMUMS_M_S = (
    ("main_metering_L_min", .24, f"{MOTION}: main cylinder"),
    ("mc_reference_L_min", .35, f"{ENGINEERING}.rapid_return_m_s (annulus makeup reference)"),
    ("pre_metering_L_min", .65, f"{MOTION}: precompaction shoe"),
    ("gate_metering_L_min", 1., f"{GATE_TRIAL}.gate_speed_m_s"),
    ("rapid_feed_metering_L_min", .42, f"{STUDY}.rapid_approach_m_s"),
    ("rapid_out_metering_L_min", .42, f"{STUDY}.rapid_eject_m_s"),
    ("rapid_back_metering_L_min", .43, f"{STUDY}.rapid_return_m_s"),
)

LINE_LOSS_MINIMUMS_BAR = (4, 3, 4)
CATALOG_SOURCE = "RE 92050, calc/T-2.1/sources.yaml catalogs.rexroth.curve_bar_L_min_kW_kW"
CATALOG_RPM = 1500
# Pressure, full-stroke delivery, full-stroke absorbed power, zero-stroke absorbed power.
CATALOG_CURVE = (
    (0, 270, 2, 2), (50, 267, 24, 3), (100, 265, 48, 4), (150, 263, 72, 5),
    (200, 260, 96, 6), (250, 258, 121, 7), (300, 255, 145, 8), (350, 253, 170, 9),
)
CURVE_BOUNDS = (("full_flow_L_min", le), ("full_swash_kW", ge), ("zero_swash_kW", ge))

# The two roof geometries use different cams and shoe masses. For another roof
# use the stricter limit for each quantity from the two qualified calculations.
SHOE_LIMITS = {
    15: ((.30, BASE_CAM), (15593.727049292605, BASE_CAM), (6443.106909, BASE_RETURN)),
    90: ((.15, f"{A_CAM}: 12 mm / 80 ms"), (31672.44772222222, A_CAM), (6182.73192948, A_RETURN)),
}
SHOE_FIELDS = (("valves.cam_metering_L_min", le), ("mechanics.cam_resistance_N", ge),
               ("mechanics.pre_return_resistance_N", ge))


def bound_violation(field, actual, operator, limit, source, quantity=None):
    label = f"cycle_model.{field}"
    subject = f"{label} ({quantity})" if quantity else label
    return dict(field=label, actual=actual, operator=operator, limit=limit, source=source,
                message=f"{subject}: {actual:.12g}; требуется {operator} {limit:.12g} ({source})")


def required_input(field, source):
    label = f"cycle_model.{field}"
    return dict(field=label, actual=None, operator="required", limit=None, source=source,
                message=f"{label}: требуется для reference_model")


def eject_entry_limit_bar(model):
    tank = model["tank"]
    head_m = model["valves"]["fill_pipe"]["static_head_m"]
    head_bar = model["oil"]["density_kg_m3"] * GRAVITY_M_S2 * head_m / BAR_PA
    return tank["gauge_bar"] - tank["band_bar"] + head_bar - EJECT_PROOF_MARGIN_BAR


def unload_violation(release):
    physical_s = release["physical_min_unload_s"]
    release["binding"] = "physics" if physical_s > UNLOAD_ALLOWANCE_S else "allowance"
    if release["unload_s_input"] < physical_s:
        return bound_violation("process.unload_s", release["unload_s_input"], ">=",
                               physical_s, RELEASE_SOURCE, "s")
    return None


def input_violations(params):
    cfg = params["cycle_model"]
    if "pilot" not in cfg:
        return [required_input("pilot", TRANSIENT_SOURCE)]
    definitions = params_schema()["$defs"]
    try:
        validate(cfg, definitions["cycle_transient_qualification"], definitions, "cycle_model")
    except InputError as exc:
        field, _, reason = str(exc).partition(": ")
        return [dict(field=field, reason=reason, source=TRANSIENT_SOURCE)]
    sequence = cfg.get("sequence", {})
    prefix = "cycle_model.sequence"
    try:
        validate(sequence, definitions["cycle_sequence"], definitions, prefix)
    except InputError as exc:
        field, _, reason = str(exc).partition(": ")
        return [dict(field=field, reason=reason, source=SEQUENCE_SOURCE)]
    priority = sequence.get("tail_oil_priority")
    if priority:
        order = tuple(priority["order"])
        if len(set(order)) != len(DEFAULT_TAIL_ORDER):
            return [dict(field=f"{prefix}.tail_oil_priority.order",
                         reason="tail_priority_must_be_a_permutation", source=SEQUENCE_SOURCE)]
        if order != DEFAULT_TAIL_ORDER and "hardware" not in priority:
            return [required_input("sequence.tail_oil_priority.hardware", SEQUENCE_SOURCE)]
    feed = sequence.get("feed_overlap")
    if feed and feed["enabled"]:
        try:
            Prechamber.from_params(params, feed)
        except ValueError as exc:
            return [dict(field=f"{prefix}.feed_overlap", reason=str(exc), source=SEQUENCE_SOURCE)]
    pump, mech, valves = (cfg[name] for name in ("pump", "mechanics", "valves"))
    violations = []
    pump_set = pump.get("type") == "pump_set"

    def check(field, actual, compare, limit, source, quantity=None):
        if compare(actual, limit) or isclose(actual, limit, rel_tol=1e-12):
            return
        operator = "<=" if compare is le else ">="
        violations.append(bound_violation(field, actual, operator, limit, source, quantity))

    for rules, compare in ((MINIMUMS, ge), (MAXIMUMS, le)):
        for field, limit, source in rules:
            section, key = field.split(".")
            if (section == "pump" and pump_set) or (section == "lp" and not cfg.get("lp")):
                continue
            check(field, cfg[section][key], compare, limit, source)
    check("pump.motor_rpm", pump["motor_rpm"], le, pump["rated_motor_rpm"],
          "cycle_model.pump.rated_motor_rpm (MEC OMT3-IE3)")
    if not pump_set:
        check("pump.main_shaft_limit_kW", pump["main_shaft_limit_kW"], le, pump["nominal_regulator_kW"],
              f"cycle_model.pump.nominal_regulator_kW ({REGULATOR})")

    main = cylinder_from(params["main_cylinder"], mech["main_rod_mm"])
    pre = cylinder_from(params["precompaction"]["cylinder"])
    gate = cylinder_from(params["drive"]["slide_gate_cylinder"])
    areas_m2 = metering_areas_m2(main, pre, gate, cfg["rapid_pair"])
    for key, limit, source in METERING_MAXIMUMS_M_S:
        check(f"valves.{key}", valves[key] / (FLOW * areas_m2[key]), le, limit, source, "Q/A, m/s")
    cam, cam_load, return_load = SHOE_LIMITS.get(
        mech["roof_mm"], (SHOE_LIMITS[90][0], SHOE_LIMITS[90][1], SHOE_LIMITS[15][2]))
    shoe_values = (valves["cam_metering_L_min"] / (FLOW * areas_m2["cam_metering_L_min"]),
                   mech["cam_resistance_N"], mech["pre_return_resistance_N"])
    for (field, compare), actual, (limit, source), quantity in zip(
        SHOE_FIELDS, shoe_values, (cam, cam_load, return_load), ("Q/A, m/s", None, None), strict=True
    ):
        if field == "mechanics.pre_return_resistance_N" or mech["cam_stroke_mm"] > 0.:
            check(field, actual, compare, limit, source, quantity)
    for index, limit in enumerate(LINE_LOSS_MINIMUMS_BAR):
        check(f"valves.line_loss_bar[{index}]", valves["line_loss_bar"][index], ge, limit,
              f"{ENGINEERING}.line_drop_inlet_tank_regen_bar")

    if not pump_set:
        curve = pump["curve"]
        low_bar, high_bar = CATALOG_CURVE[0][0], CATALOG_CURVE[-1][0]
        check("pump.curve[0][0]", curve[0][0], le, low_bar, CATALOG_SOURCE, "bar")
        check("pump.curve[-1][0]", curve[-1][0], ge, high_bar, CATALOG_SOURCE, "bar")
        # Both curves are piecewise linear. Checking the union of in-range knots
        # also detects optimistic peaks inserted between catalogue pressures.
        pressures_bar = sorted({row[0] for row in (*curve, *CATALOG_CURVE) if low_bar <= row[0] <= high_bar})
        rpm_ratio = CATALOG_RPM / pump["map_rpm"]
        for column, (quantity, compare) in enumerate(CURVE_BOUNDS, 1):
            series = [(row[0], row[column]) for row in curve]
            catalog = [(row[0], row[column]) for row in CATALOG_CURVE]
            for pressure_bar in pressures_bar:
                check(f"pump.curve@{pressure_bar:g}bar.{quantity}",
                      linear_value(pressure_bar, series) * rpm_ratio, compare,
                      linear_value(pressure_bar, catalog), CATALOG_SOURCE)
    decompression = cfg.get("decompression")
    if decompression is None:
        violations.append(required_input("decompression", RELEASE_SOURCE))
    else:
        check_decompression(cfg, check, violations)
    check_pilot_inputs(cfg, check, violations)
    return violations


def check_pilot_inputs(model, check, violations):
    cfg = model["pilot"]
    consumers = cfg["consumers"]
    reserve_L = fsum((cfg["valve_shift_budget_L"], cfg["dfe1z_shift_budget_L"], extra_shift_volume_L(model)))
    # XZV is additional to the original shift budgets.
    shift_L = fsum(row["volume_L"] for row in consumers if row["name"] != "XZV")
    check("pilot.consumers.volume_L", shift_L, ge, reserve_L, "TASK T-0.4c method 1, legacy pilot.shaft_balance", "L")
    if not any(row["name"] == "XZV" and row["command"] == "gate_open" and row["volume_L"] > 0
               for row in consumers):
        violations.append(required_input("pilot.consumers.XZV", "T-2.9c / T-2.9g interlocks zsf_sequence"))
    if not any(row["name"] == "XZV" and row["leak_L_min_at_100_bar"] > 0 for row in cfg["continuous_leaks"]):
        violations.append(required_input("pilot.continuous_leaks.XZV", f"{T29C_INPUTS}.extra_pilot_leak_L_min_at_100_bar"))
    if len(set(cfg["charge_priority"])) != len(cfg["charge_priority"]):
        violations.append(dict(field="cycle_model.pilot.charge_priority",
                               reason="repeated charging group", source=TRANSIENT_SOURCE))


def check_decompression(model, check, violations):
    cfg = model["decompression"]
    check("decompression.compliance_multiplier", cfg["compliance_multiplier"], ge, 2.,
          f"{T29C_INPUTS}.decompression_compliance_multiplier")
    backpressure_bar = cfg["discharge_backpressure_bar"]
    guard_bar = cfg["release_guard_bar"]
    check("decompression.discharge_backpressure_bar", backpressure_bar, ge, .20,
          f"{T29C_INPUTS}.decompression_discharge_backpressure_bar")
    check("decompression.release_guard_bar", guard_bar, le, 3., GUARD_SOURCE)
    check("decompression.release_guard_bar", guard_bar, ge, backpressure_bar, RELEASE_SOURCE)
    entry_field = "decompression.eject_entry_bar"
    entry_bar = cfg.get("eject_entry_bar")
    if entry_bar is None:
        violations.append(required_input(entry_field, EJECT_SOURCE))
    else:
        check(entry_field, entry_bar, le, eject_entry_limit_bar(model), EJECT_SOURCE, "bar")
        if entry_bar <= backpressure_bar:
            violations.append(bound_violation(entry_field, entry_bar, ">", backpressure_bar, RELEASE_SOURCE, "bar"))
    paths = {"path": cfg["path"]}
    if "second_stage" in cfg:
        paths["second_stage.path"] = cfg["second_stage"]["path"]
    names = set()
    for field, path in paths.items():
        md_count = sum(element["name"] == "MD" for element in path)
        if md_count != 1:
            violations.append(dict(field=f"cycle_model.decompression.{field}", actual=md_count,
                                   reason="path requires exactly one element named MD", source="D-GK-33"))
        for index, element in enumerate(path):
            prefix = f"decompression.{field}[{index}]"
            if element["kind"] == "orifice":
                check(f"{prefix}.cd", element["cd"], le, .62,
                      f"{T29C_INPUTS}.decompression_orifice_cd")
            if element["length_m"] > 0 and element["ID_mm"] is None:
                violations.append(required_input(f"{prefix}.ID_mm", TRANSIENT_SOURCE))
            name = element["name"]
            if name != "MD" and name in names:
                violations.append(dict(field=f"cycle_model.{prefix}.name",
                                       reason="duplicate path element", source=TRANSIENT_SOURCE))
            names.add(name)
            if name == "MD":
                if element["component"] != "valve":
                    violations.append(dict(field=f"cycle_model.{prefix}.component",
                                           reason="MD requires a purchased valve rating", source="D-GK-33"))
                elif element["Q_max_L_min"] > MD_MAX_L_MIN:
                    violations.append(bound_violation(f"{prefix}.Q_max_L_min", element["Q_max_L_min"], "<=",
                                                      MD_MAX_L_MIN, "D-GK-33", "L/min"))
        ordered = sorted(row["flow_index"] for row in path)
        if ordered != list(range(len(path))):
            violations.append(dict(field=f"cycle_model.decompression.{field}.flow_index",
                                   reason="flow indices must be consecutive and unique", source=TRANSIENT_SOURCE))
        terminal = max(path, key=lambda row: row["flow_index"])
        check(f"decompression.{field}[{path.index(terminal)}].volume_L_after", terminal["volume_L_after"],
              le, 0., "TASK T-0.4c method 2, terminal boundary at discharge", "L")
