"""Pressure decay in a stationary cap chamber with quadratic path losses."""

from math import hypot, pi, sqrt


PA_PER_BAR = 1e5
L_MIN_PER_M3_S = 60_000


def series_conductance(path, density_kg_m3):
    """Equivalent conductance in m³/(s·√Pa) for elements carrying the same flow."""
    resistances = []
    for element in path:
        if element["kind"] == "orifice":
            area_m2 = pi / 4 * (element["d_mm"] / 1000)**2
            conductance = element["cd"] * area_m2 * sqrt(2 / density_kg_m3)
        else:
            conductance = element["Q_L_min"] / L_MIN_PER_M3_S / sqrt(element["dp_bar"] * PA_PER_BAR)
        resistances.append(1 / conductance)
    return 1 / hypot(*resistances)


def rated_element_flows(path, path_name, peak_m3_s):
    """All serial elements of one branch carry its peak flow."""
    peak_L_min = peak_m3_s * L_MIN_PER_M3_S
    rows = []
    for index, element in enumerate(path):
        if element["kind"] == "rated":
            limit_L_min = element.get("Q_max_L_min")
            rows.append(dict(element=f"{path_name}[{index}]", Q_peak_L_min=peak_L_min,
                             Q_max_L_min=limit_L_min,
                             exceeds_Q_max=peak_L_min > limit_L_min if limit_L_min is not None else None))
    return rows


def pressure_decay(cfg, *, density_kg_m3, cap_volume_m3, bulk_modulus_Pa, p_start_bar):
    """Calculate the time from established flow to each pressure target."""
    compliance_m3_Pa = cap_volume_m3 / bulk_modulus_Pa * cfg["compliance_multiplier"]
    backpressure_bar = cfg["discharge_backpressure_bar"]
    conductance = series_conductance(cfg["path"], density_kg_m3)
    second = cfg.get("second_stage")

    def head_root(bar):
        return sqrt(max(0., (bar - backpressure_bar) * PA_PER_BAR))

    start_root = head_root(p_start_bar)
    switch_root = 0.
    second_conductance = 0.
    if second:
        switch_root = min(start_root, head_root(second["activate_at_bar"]))
        second_conductance = series_conductance(second["path"], density_kg_m3)
    parallel_conductance = conductance + second_conductance

    def time_to_s(target_bar):
        target_root = min(start_root, head_root(target_bar))
        first_drop = start_root - max(target_root, switch_root)
        second_drop = max(0., switch_root - target_root)
        return 2 * compliance_m3_Pa * (first_drop / conductance + second_drop / parallel_conductance)

    eject_bar = cfg["eject_entry_bar"]
    primary_peak_m3_s = conductance * start_root
    rated_flows = rated_element_flows(cfg["path"], "path", primary_peak_m3_s)
    if second:
        rated_flows.extend(rated_element_flows(second["path"], "second_stage.path",
                                               second_conductance * switch_root))
    peak_m3_s = max(primary_peak_m3_s, parallel_conductance * switch_root)
    return dict(
        cap_volume_L=cap_volume_m3 * 1000,
        compliance_mL_bar=compliance_m3_Pa * 1e11,
        conductance=conductance,
        conductance_with_second_stage=parallel_conductance if second else None,
        p_start_bar=p_start_bar,
        discharge_backpressure_bar=backpressure_bar,
        release_guard_bar=cfg["release_guard_bar"],
        eject_entry_bar=eject_bar,
        t_to_release_guard_s=time_to_s(cfg["release_guard_bar"]),
        t_to_eject_entry_s=time_to_s(eject_bar),
        Q_peak_L_min=peak_m3_s * L_MIN_PER_M3_S,
        rated_element_flows=rated_flows,
        max_dp_dt_bar_ms=peak_m3_s / compliance_m3_Pa / (1000 * PA_PER_BAR),
    )
