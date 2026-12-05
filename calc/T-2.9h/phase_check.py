"""Independent distance-domain cycle and quasi-steady parallel-flow events.

G-CYCLE outputs are compared by publish.py, never read by this model. Press
travel is integrated in displacement with midpoint quadrature. Parallel
motions advance on a volume budget up to the next position or spool event.
"""

from bisect import bisect_right
from dataclasses import dataclass
import json
from math import ceil, expm1, sqrt
from statistics import mean

from prepare import BASE, HERE, area_mm2, load, params


@dataclass(frozen=True)
class Cylinder:
    cap: float  # L/mm
    rod: float
    eta: float

    @classmethod
    def from_row(cls, row):
        return cls(area_mm2(row["bore_mm"]) / 1e6, area_mm2(row["rod_mm"]) / 1e6, row["eta"])

    @property
    def annulus(self):
        return self.cap - self.rod

    def hydraulic(self, mode, force_N, drops):
        supply_bar, tank_bar, bridge_bar = drops
        area, opposing, drop = {
            "extend": (self.cap, self.annulus, tank_bar),
            "retract": (self.annulus, self.cap, tank_bar),
            "regen": (self.rod, self.annulus, bridge_bar),
        }[mode]
        return area, supply_bar + (force_N / (1e5 * self.eta) + opposing * drop) / area


def interpolate(points, x, col):
    upper = min(len(points) - 1, max(1, bisect_right(points, x, key=lambda row: row[0])))
    a, b = points[upper - 1], points[upper]
    weight = min(1, max(0, (x - a[0]) / (b[0] - a[0])))
    return a[col] + weight * (b[col] - a[col])


def invert(function, target, low, high):
    for _ in range(50):
        mid = (low + high) / 2
        if function(mid) < target:
            low = mid
        else:
            high = mid
    return (low + high) / 2


class Drive:
    def __init__(self, base, tandem, motor_kW):
        self.base = base
        self.tandem = tandem
        self.motor_kW = motor_kW
        self.rpm = 1475 if tandem and motor_kW == 30 else base["motor_rpm"]
        self.limit_kW = base["main_shaft_limit_kW"] - (37 - motor_kW) * 38 / 37
        self.common_kW = base["coupling_loss_kW"] + 0.17
        self.vane_loaded = False
        self.pump_cfg = base["pump_set"][0]
        self.curve_a = self.pump_cfg["efficiency_maps"][0]["points"]
        self.limit_L_min = tandem["line_limit_L_min"] if tandem else base["line_limit_L_min"]

    def point(self, pressure_bar, request_L_min, loaded):
        pressure_bar = max(self.base["standby_bar"], pressure_bar) if request_L_min else self.base["standby_bar"]
        vane_L_min = vane_kW = unloaded_heat_kW = delivery = 0.
        if self.tandem:
            t = self.tandem
            vane_bar = pressure_bar + t["check_loss_bar"] if loaded else t["unload_loss_bar"]
            scale = t["vane_cm3_rev"] / 237 * self.rpm / 1500
            delivery = scale * interpolate(t["vane_curve_q_1500_bar_L_min"], vane_bar, 1)
            geometric_vane_L_min = t["vane_cm3_rev"] * self.rpm / 1000
            vane_kW = (t["vane_friction_kW"] + vane_bar * geometric_vane_L_min
                       / (600 * t["vane_unloaded_mech_eff"]))
            vane_L_min = delivery if loaded else 0.
            unloaded_heat_kW = vane_kW if not loaded else 0.
            geometric_L_min = t["hp_cm3_rev"] * self.rpm / 1000
            leak_L_min = geometric_L_min * pressure_bar / 280 * (1 - t["hp_vol_eff_at_280_bar"])
            power_at_full_kW = pressure_bar * geometric_L_min / (600 * t["hp_mech_eff"])
            idle_kW = t["hp_zero_stroke_kW"]
        else:
            geometric_L_min = self.pump_cfg["displacement_cm3_rev"] * self.rpm / 1000
            leak_L_min = geometric_L_min * (1 - interpolate(self.curve_a, pressure_bar, 1))
            power_at_full_kW = pressure_bar * geometric_L_min / (600 * interpolate(self.curve_a, pressure_bar, 2))
            idle_kW = self.pump_cfg["zero_stroke_loss_kW"]

        fixed_kW = self.common_kW + idle_kW + vane_kW
        allowed_fraction = max(0., self.limit_kW - fixed_kW) / power_at_full_kW
        demand_L_min = max(0., min(request_L_min, self.limit_L_min) - vane_L_min)
        fraction = min(1., allowed_fraction, (demand_L_min + leak_L_min) / geometric_L_min) if demand_L_min else 0.
        delivered_L_min = vane_L_min + max(0., fraction * geometric_L_min - leak_L_min)
        useful_L_min = min(request_L_min, self.limit_L_min, delivered_L_min)
        shaft_kW = fixed_kW + fraction * power_at_full_kW
        return useful_L_min, shaft_kW, fraction, unloaded_heat_kW, delivery

    def stroke_time(self, volume_L, flow_L_min, current, target):
        if flow_L_min <= 0.:
            raise RuntimeError("No useful flow in requested phase")
        if target <= current:
            elapsed_s = 60 * volume_L / flow_L_min
            final = max(target, current - elapsed_s / self.pump_cfg["destroke_s"])
            return elapsed_s, final
        # A constant valve command in a small displacement interval permits
        # an analytic integration of the swash slew and the delivered volume.
        # With the fixed section connected, only the variable share ramps.
        rated_cm3_rev = self.tandem["hp_cm3_rev"] if self.tandem else self.pump_cfg["displacement_cm3_rev"]
        rise_s = self.pump_cfg["onstroke_s"]
        q_gradient_L_s2 = rated_cm3_rev * self.rpm / (60000 * rise_s)
        start_L_s = flow_L_min / 60 - q_gradient_L_s2 * (target - current) * rise_s
        dead_s = max(0., -start_L_s / q_gradient_L_s2)
        start_L_s = max(0., start_L_s)
        ramp_s = max(0., (target-current)*rise_s - dead_s)
        ramp_L = ramp_s * (start_L_s + flow_L_min / 60) / 2
        if volume_L <= ramp_L:
            elapsed_s = dead_s + 2 * volume_L / (start_L_s + sqrt(start_L_s**2 + 2 * q_gradient_L_s2 * volume_L))
        else:
            elapsed_s = dead_s + ramp_s + (volume_L - ramp_L) * 60 / flow_L_min
        return elapsed_s, min(target, current + elapsed_s / rise_s)

    def load_vane(self, pressure_bar, request_L_min):
        if not self.tandem or not request_L_min:
            return False
        low = self.tandem["reload_bar"]
        high = self.tandem["unload_bar"]
        # The fixed section must fit the shaft limit even with the HP section
        # at zero displacement. This also covers NG237 and 30 kW.
        loaded = pressure_bar <= (high if self.vane_loaded else low)
        return loaded and self.point(pressure_bar, 0.0001, True)[1] < self.limit_kW


def calculate(data, tandem=None, motor_kW=37, *, bin_mm=.20, tail_step_s=.002, base_pump=None):
    external = tandem is not None
    cfg = data["independent_cycle"] if external else data["cycle_model"]
    m, val, proc, oil, tank = (cfg[x] for x in ("mechanics", "valves", "process", "oil", "tank"))
    mat = cfg["material"]
    density = proc["bulk_density_kg_m3"]
    main = Cylinder.from_row(data["main_cylinder"])
    gate = Cylinder.from_row(data["drive"]["slide_gate_cylinder"])
    pre = Cylinder.from_row(data["precompaction"]["cylinder"])
    p_main = data["main_cylinder"]
    fast = main if external else Cylinder.from_row(cfg["rapid_pair"])
    drive = Drive(base_pump or cfg["pump"], tandem, motor_kW)
    stroke_mm = p_main["stroke_mm"]
    final_mm = stroke_mm - m["main_cushion_mm"]
    fixed = data["chamber"]["approach_stroke_mm"]
    transfer_end_mm = fixed + m["roof_mm"]
    unlock_mm = transfer_end_mm + m["feed_length_mm"]
    width_mm, height_mm = data["chamber"]["section_mm"]
    section_mm2 = width_mm * height_mm
    feed_area_mm2 = width_mm * m["feed_length_mm"]
    dose_kg = data["raw"]["dose_kg"]
    bulk_bar = oil["bulk_modulus_Pa"] / 1e5
    inlet, exhaust, regen_dp = val["line_loss_bar"]
    normal = (inlet, exhaust, regen_dp)
    outlet = cfg["outlet"]

    def face_MPa(rho, a, b):
        onset = min(1, max(0, (rho - density) / (mat["rho_join_kg_m3"] - density)))
        particle = max(0., (rho - mat["rho_ref_kg_m3"]) / 1000)
        length_mm = dose_kg * 1e9 / (a * b * rho)
        wall = mat["lateral_K"] * mat["wall_mu"] * 2 * (a + b) / (a * b) * length_mm
        return mat["scale_MPa"] * particle**mat["exponent"] * onset * (2 - onset) * wall / -expm1(-wall)

    packed_density = invert(lambda rho: face_MPa(rho, width_mm, height_mm),
                            p_main["nominal_force_N"] / section_mm2, density, mat["density_max_kg_m3"])
    briquette_mm = dose_kg * 1e9 / (section_mm2 * packed_density)
    press_end_mm = unlock_mm - briquette_mm
    transfer_N = (mat["wall_mu"] * face_MPa(dose_kg * 1e9 / (feed_area_mm2 * height_mm),
                  m["feed_length_mm"], width_mm) * 2 * (width_mm + height_mm) * m["feed_length_mm"]
                  + m["transfer_edge_N"])

    def main_force(x_mm):
        if x_mm < fixed:
            return 0.
        length_mm = m["feed_length_mm"] - max(0., x_mm - transfer_end_mm)
        return max(transfer_N, section_mm2 * face_MPa(dose_kg * 1e9 / (section_mm2 * length_mm),
                                                      width_mm, height_mm))

    def pre_force(x_mm):
        length_mm = height_mm + m["shoe_travel_mm"] - x_mm
        rho = dose_kg * 1e9 / (feed_area_mm2 * length_mm)
        return m["pre_guide_N"] + feed_area_mm2 * face_MPa(rho, width_mm, m["feed_length_mm"])

    gate_residual_N = m["gate_mu"] * (m["gate_residual_N"] + proc["gate_release_cap_bar"] * main.cap * 1e5)
    gate_weight_N = 9.81 * m["gate_mass_kg"]
    wall_per_mm = 2 * mat["lateral_K"] * mat["wall_mu"] * (width_mm + height_mm) / section_mm2
    stack_entry_N = (outlet["guide_mu"] * mat["lateral_K"] * m["die_ejection_N"] / section_mm2
                     / expm1(wall_per_mm * briquette_mm) * 2 * (width_mm + height_mm) * outlet["transition_mm"])
    stack_guide_N = (outlet["crumbs_N"] + outlet["guide_mu"] * 9.81 * packed_density
                     * outlet["section_mm"][0] * outlet["section_mm"][1] * 1e-9
                     * (outlet["length_mm"] + outlet["overhang_mm"]) * (1 + outlet["side_load_to_weight"]))
    stack_start_mm = max(0., final_mm - unlock_mm - 2 * briquette_mm * mat["axial_springback"])

    def eject_force(x_mm):
        local = stack_entry_N * min(1., max(0., x_mm), max(0., briquette_mm + outlet["transition_mm"] - x_mm))
        guide = stack_guide_N * min(1., max(0., x_mm - stack_start_mm))
        return local + guide + m["die_ejection_N"] * max(0., 1 - x_mm / briquette_mm)

    def pipe_drop_bar(cavity, pipe_mm, velocity_mm_s, accel_m_s2):
        pcfg = val["fill_pipe"]
        ratio = cavity * 1e6 / area_mm2(pipe_mm)
        line_m_s = ratio * velocity_mm_s / 1000
        dp = (.5 * (pcfg["local_K"] + pcfg["darcy_factor"] * pcfg["length_m"] * 1000 / pipe_mm)
              * line_m_s**2 + pcfg["length_m"] * accel_m_s2 * ratio)
        return oil["density_kg_m3"] * dp / 1e5

    rapid_accel = m["crosshead_accel_m_s2"]
    rapid_drag = m["main_guide_N"] if external else cfg["rapid_pair"]["float_drag_N"]
    return_max_mm_s = (tandem["max_return_mm_s"] if external else
                       val["rapid_back_metering_L_min"] / (60 * fast.annulus))
    return_flow_L_min = main.cap * return_max_mm_s * 60
    return_cap_drop = (pipe_drop_bar(main.cap, val["fill_pipe"]["cap_ID_mm"], return_max_mm_s, rapid_accel)
                       + val["mf_rated_drop_bar"] * (return_flow_L_min / val["mf_rated_L_min"])**2)
    if external:
        ambient_return_bar = tandem["tank_gauge_bar"]
        return_pressure_drops = (inlet, ambient_return_bar + return_cap_drop, regen_dp)
        return_drag_N = 0.
    else:
        upper = tank["gauge_bar"] + tank["band_bar"]
        head = oil["density_kg_m3"] * 9.81 * val["fill_pipe"]["static_head_m"] / 1e5
        annulus_makeup_bar = (val["mc_drop_bar"] * (main.annulus * return_max_mm_s * 60 / val["mc_reference_L_min"])**2
                             + pipe_drop_bar(main.annulus, val["fill_pipe"]["annulus_ID_mm"], return_max_mm_s, rapid_accel))
        return_drag_N = 1e5 * ((upper + head + return_cap_drop) * main.cap
                              - (upper + head - annulus_makeup_bar) * main.annulus)
        vr_bar = val["vr_rated_drop_bar"] * (fast.cap * return_max_mm_s * 60 / val["vr_rated_L_min"])**2
        return_pressure_drops = (inlet, max(exhaust, vr_bar), regen_dp)

    stage = {}
    t_s = energy_kJ = square_kW2_s = heat_kJ = unloading_kJ = peak_kW = max_bar = 0.
    hp_delivery_L = vane_delivery_L = hp_share_L_min = vane_share_L_min = 0.
    pilot = cfg["pilot"]
    # Fixed high/low pilot sections provide a time-averaged replenishment
    # allowance from 0.014–0.087 L valve strokes and the specified leakage.
    n_pilot_L_min = sum(pilot["tandem_displacement_cm3_rev"]) * pilot["tandem_rpm"] / 1000
    pilot_rate_L_min = n_pilot_L_min * pilot["vol_efficiency"]
    pilot_pressure_bar = mean([pilot["low_bar"], pilot["high_bar"]])
    pilot_energy_per_L_kJ = pilot_pressure_bar / (10 * pilot["vol_efficiency"] * pilot["mech_efficiency"])
    pilot_shift_L = pilot["valve_shift_budget_L"] + pilot["dfe1z_shift_budget_L"]
    pilot_shift_L += val["mf_extra_pilot_shift_L"]
    if not external:
        pilot_shift_L += cfg["rapid_pair"]["regen_pilot_shift_L"]
    pilot_leak_L_min = sum(row[1] for row in pilot["leak_L_min_at_100_bar"]) * pilot_pressure_bar / 100
    pilot_leak_L_min *= pilot["hot_leak_factor"]
    pilot_duty_kW = (pilot_shift_L / 6 + pilot_leak_L_min / 60) * pilot_energy_per_L_kJ
    pilot_on_kW = min(40.6 - 38, pilot_rate_L_min / 60 * pilot_energy_per_L_kJ)
    switch_s = proc["valve_switch_s"]
    fraction = 0.

    def add(dt, power, heat, p_bar=0., unload_kW=0.):
        nonlocal t_s, energy_kJ, square_kW2_s, heat_kJ, peak_kW, max_bar, unloading_kJ
        nonlocal hp_delivery_L, vane_delivery_L
        hp_delivery_L += hp_share_L_min * dt / 60
        vane_delivery_L += vane_share_L_min * dt / 60
        pilot_kW = min(pilot_duty_kW, max(0., 40.6 - (37 - motor_kW) - power))
        energy_kJ += (power + pilot_kW) * dt
        square_kW2_s += ((power + pilot_kW)**2 + pilot_kW * max(0., pilot_on_kW - pilot_kW)) * dt
        heat_kJ += (max(0., heat - 0.15) + pilot_kW) * dt
        unloading_kJ += unload_kW * dt
        peak_kW = max(peak_kW, power + (pilot_on_kW if pilot_kW else 0.))
        max_bar = max(max_bar, p_bar)
        t_s += dt

    def pause(dt):
        nonlocal fraction, hp_share_L_min, vane_share_L_min
        if dt <= 0.:
            return
        _, initial_kW, _, unload_kW, vane_share_L_min = drive.point(0., 0., False)
        hp_share_L_min = 0.
        decay_s = min(dt, fraction * drive.pump_cfg["destroke_s"])
        ramp_kW = drive.base["standby_bar"] * drive.pump_cfg["displacement_cm3_rev"] * drive.rpm / 600000
        add(decay_s, initial_kW + .5 * fraction * ramp_kW, initial_kW + .5 * fraction * ramp_kW,
            unload_kW=unload_kW)
        add(dt - decay_s, initial_kW, initial_kW, unload_kW=unload_kW)
        fraction = max(0., fraction - dt / drive.pump_cfg["destroke_s"])
        drive.vane_loaded = False

    def sample(pressure_bar, request_L_min):
        nonlocal hp_share_L_min, vane_share_L_min
        loaded = drive.load_vane(pressure_bar, request_L_min)
        if external and loaded != drive.vane_loaded:
            _, power, _, unload_kW, vane_share_L_min = drive.point(0., 0., False)
            hp_share_L_min = 0.
            add(tandem["unloader_switch_s"], power, power, unload_kW=unload_kW)
        drive.vane_loaded = loaded
        flow, power, target, unload_kW, vane_share_L_min = drive.point(pressure_bar, request_L_min, loaded)
        hp_share_L_min = max(0., flow - (vane_share_L_min if loaded else 0.))
        # Approximate the missing flow as the area of the linear swash ramp.
        # If power or inertia already meters the branch, only the missed
        # fraction below that rate is charged here.
        return flow, power, target, unload_kW

    def motion(name, lo, hi, cylinder, mode, force, speed, drops=normal, accel=0., elastic=False,
               opening_volume_L=0., opening_bar=0.):
        nonlocal fraction
        pause(switch_s)
        start_s = t_s
        if opening_volume_L:
            segments = 32
            for index in range(segments):
                pressure = drive.base["standby_bar"] + (opening_bar - drive.base["standby_bar"]) * (index + .5) / segments
                flow, power, target, unloaded = sample(pressure, drive.limit_L_min)
                dt, fraction = drive.stroke_time(opening_volume_L / segments, flow, fraction, target)
                add(dt, power, power, p_bar=pressure, unload_kW=unloaded)
            start_s = t_s
        segments = max(1, ceil((hi - lo) / bin_mm))
        dx = (hi - lo) / segments
        peak_bar = volume_L = 0.
        for index in range(segments):
            x = lo + (index + .5) * dx
            f = force(x)
            area, pressure = cylinder.hydraulic(mode, f, drops)
            cap_speed = speed
            if accel:
                cap_speed = min(cap_speed, sqrt(2000 * accel * min(x - lo, hi - x)))
                if x - lo < speed**2 / (2000 * accel) and x - lo < hi - x:
                    mass_kg = m["gate_mass_kg"] if name.startswith("gate") else m["crosshead_mass_kg"]
                    pressure = min(300., pressure + mass_kg * accel / (1e5 * area * cylinder.eta))
            volume = area * dx
            if elastic:
                _, p_left = cylinder.hydraulic(mode, force(x - dx / 2), drops)
                _, p_right = cylinder.hydraulic(mode, force(x + dx / 2), drops)
                cavity = oil["cap_dead_L"] + main.cap * x
                if mode == "regen":
                    cavity += oil["rod_dead_L"] + main.annulus * (stroke_mm - x)
                volume += cavity * max(0., p_right - p_left) / bulk_bar
            request = cap_speed * volume / dx * 60
            flow, power, target, unloaded = sample(pressure, request)
            dt, fraction = drive.stroke_time(volume, flow, fraction, target)
            volume_L += volume
            peak_bar = max(peak_bar, pressure)
            useful = f * dx * .000001 / dt
            add(dt, power, power - useful, p_bar=pressure, unload_kW=unloaded)
        stage[name] = dict(start_s=start_s, end_s=t_s, travel_mm=hi-lo, peak_bar=peak_bar, pumped_L=volume_L)

    motion("pre_down", 0., m["shoe_travel_mm"], pre, "extend", pre_force, val["pre_metering_L_min"] / (60 * pre.cap))
    regen_switch_bar = min(116., tandem["regen_switch_bar"]) if external else val["main_regen_changeover_bar"]
    bar_regen = lambda x: main.hydraulic("regen", main_force(x) + m["main_guide_N"], normal)[1]
    regen_end = invert(bar_regen, regen_switch_bar, fixed, press_end_mm)
    main_speed = val["main_metering_L_min"] / (60 * main.cap)
    if external:
        split = 0.
        charge_L = 0.
        charge_bar = 0.
        regen_speed = tandem["max_regen_mm_s"]
    else:
        split = invert(main_force, cfg["rapid_pair"]["switch_force_N"], fixed, regen_end)
        rapid_path = val["rapid_feed_metering_L_min"] / (60 * fast.rod)
        motion("prefill", 0., split, fast, "regen", lambda x: main_force(x) + rapid_drag, rapid_path, accel=rapid_accel)
        charge_bar = bar_regen(split)
        charge_L = (oil["cap_dead_L"] + main.cap*split + oil["rod_dead_L"] + main.annulus*(stroke_mm-split))
        charge_L *= max(0., charge_bar - tank["gauge_bar"]) / bulk_bar
        regen_speed = main_speed
    motion("regen", split, regen_end, main, "regen", lambda x: main_force(x) + m["main_guide_N"], regen_speed,
           accel=rapid_accel, elastic=True, opening_volume_L=charge_L, opening_bar=charge_bar)
    motion("press", regen_end, press_end_mm, main, "extend", main_force, main_speed, accel=rapid_accel, elastic=True)
    t0 = t_s
    pause(proc["hold_s"])
    stage["hold"] = dict(start_s=t0, end_s=t_s)
    dec = cfg["decompression"]
    resistance = resistances(dec["path"], oil["density_kg_m3"])
    volume_L = oil["cap_dead_L"] + main.cap * press_end_mm
    start_bar = main.hydraulic("extend", p_main["nominal_force_N"], normal)[1]
    b = dec["discharge_backpressure_bar"]
    decompression_s = (120 * volume_L * dec["compliance_multiplier"] / bulk_bar * sqrt(resistance)
                       * (sqrt(start_bar - b) - sqrt(dec["eject_entry_bar"] - b)))
    t0 = t_s
    pause(max(proc["unload_s"], switch_s + decompression_s))
    heat_kJ += .05 * volume_L * dec["compliance_multiplier"] / bulk_bar * (start_bar - b)**2
    stage["unload"] = dict(start_s=t0, end_s=t_s, physical_min_s=switch_s + decompression_s)
    motion("gate_open", 0., m["gate_travel_mm"], gate, "retract",
           lambda x: m["gate_breakaway_N"] + gate_weight_N + gate_residual_N * max(0., 1 - x / height_mm),
           val["gate_metering_L_min"] / (60 * gate.cap), accel=m["gate_accel_m_s2"])

    eject_mm = final_mm - press_end_mm
    clear_gate_mm = final_mm - unlock_mm + m["gate_close_inset_mm"]
    priority = cfg["sequence"].get("tail_oil_priority")
    priority_bar = priority["hardware"]["pressure_drop_bar"] if priority else 0
    pre_drops = (inlet + priority_bar, exhaust, regen_dp)
    pre_area, pre_bar = pre.hydraulic("retract", m["pre_return_resistance_N"], pre_drops)
    return_area, return_bar = fast.hydraulic("retract", m["rapid_return_resistance_N"] + return_drag_N,
                                             return_pressure_drops)
    gate_area, gate_bar = gate.hydraulic("extend", m["gate_close_N"], normal)
    eject_mode = "regen" if external else "extend"
    eject_speed = tandem["max_regen_mm_s"] if external else val["rapid_out_metering_L_min"] / (60 * fast.cap)
    branches = {
        "eject": (eject_mm, eject_speed, rapid_accel),
        "return": (final_mm, return_max_mm_s, rapid_accel),
        "gate_close": (m["gate_travel_mm"], val["gate_metering_L_min"] / (60*gate.cap), m["gate_accel_m_s2"]),
        "pre_up": (m["shoe_travel_mm"], val["pre_metering_L_min"] / (60*pre.cap), 0.),
    }
    started = {"eject": t_s + switch_s}
    pos = dict.fromkeys(branches, 0.)
    speed_now = dict.fromkeys(branches, 0.)
    times = {}
    tail_inlet_peak_L_min = priority_peak_L_min = 0.
    routing = {"eject":"main", "return":"main", "gate_close":"gate", "pre_up":"pre"}
    order = priority["order"] if priority else ["main", "gate", "pre"]
    while any(pos[name] < branch[0] - 1e-8 for name, branch in branches.items()):
        if t_s - t0 > 20:
            raise RuntimeError(f"Tail did not complete: {pos}, {started}, {t_s}")
        if "return" not in started and pos["eject"] >= eject_mm - 1e-8:
            started["return"] = t_s + switch_s
        if "pre_up" not in started and pos["eject"] >= unlock_mm - press_end_mm:
            started["pre_up"] = t_s + switch_s
        if "gate_close" not in started and pos["return"] >= clear_gate_mm:
            started["gate_close"] = t_s + switch_s
        boundaries = [start - t_s for start in started.values() if start > t_s + 1e-12]
        dt = min([tail_step_s, *boundaries])
        available = []
        for name, (distance, speed_limit, accel) in branches.items():
            tail = distance - pos[name]
            if t_s < started.get(name, float("inf")) - 1e-12 or tail < 1e-8:
                continue
            if name == "eject":
                force = eject_force(pos[name]) + rapid_drag
                area, pressure = fast.hydraulic(eject_mode, force, normal)
            else:
                area, pressure, force = {
                    "return": (return_area, return_bar, m["rapid_return_resistance_N"]),
                    "gate_close": (gate_area, gate_bar, m["gate_close_N"]),
                    "pre_up": (pre_area, pre_bar, m["pre_return_resistance_N"]),
                }[name]
            if accel:
                mass_kg = m["gate_mass_kg"] if name == "gate_close" else m["crosshead_mass_kg"]
                velocity = min(speed_limit, sqrt(2000 * accel * tail), speed_now[name] + accel * dt * 1000)
                pressure += mass_kg * max(0., velocity-speed_now[name]) / (1000 * dt * 1e5 * area)
            else:
                velocity = speed_limit
            flow = min(velocity, tail / dt) * area * 60
            available.append((name, area, pressure, flow, force))
        if not available:
            pause(dt)
            continue
        header = max(row[2] for row in available)
        flow, power, fraction, unloaded = sample(header, sum(row[3] for row in available))
        work_kW = 0.
        if any(name == "pre_up" for name, *_ in available):
            tail_inlet_peak_L_min = max(tail_inlet_peak_L_min, flow)
        for name, area, pressure, demand, force in sorted(available, key=lambda row: order.index(routing[row[0]])):
            take = min(flow, demand)
            if name == "pre_up":
                priority_peak_L_min = max(priority_peak_L_min, take)
            delta = take / (area * 60) * dt
            speed_now[name] = delta / dt
            pos[name] += delta
            flow -= take
            work_kW += force * delta / dt * 1e-6
            if delta:
                if name not in stage:
                    stage[name] = dict(start_s=t_s, travel_mm=branches[name][0], peak_bar=0., pumped_L=0.)
                stage[name]["end_s"] = t_s + dt
                stage[name]["pumped_L"] += delta * area
                stage[name]["peak_bar"] = max(stage[name]["peak_bar"], pressure)
        add(dt, power, power - work_kW, p_bar=header, unload_kW=unloaded)
        fw = cfg["sequence"]["feed_overlap"]
        if "inlet" not in times and pos["pre_up"] >= fw["feed_inlet_top_z_mm"] - height_mm:
            times["inlet"] = t_s
        if "window" not in times and pos["return"] >= final_mm - fixed:
            times["window"] = t_s

    fw = cfg["sequence"]["feed_overlap"]
    hydraulic_s = t_s
    feed_L = dose_kg * 1000 / density
    prechamber_L = feed_area_mm2 * (fw["shoe_park_z_mm"] - height_mm - fw["freeboard_mm"]) / 1e6
    end_feed_s = max(times["inlet"] + proc["feed_s"],
                     times["window"] + proc["feed_s"] * max(0., 1 - prechamber_L / feed_L))
    pause(max(0., end_feed_s - hydraulic_s))
    stage["feed"] = dict(start_s=times["inlet"], end_s=end_feed_s, window_clear_s=times["window"])
    combined_limit_kW = drive.base["combined_shaft_limit_kW"] - (37 - motor_kW)
    hp_share_L_min = 0.
    _, _, _, handover_unload_kW, vane_share_L_min = drive.point(0., 0., False)
    add(proc["handover_interlock_s"], combined_limit_kW, combined_limit_kW, unload_kW=handover_unload_kW)
    tolerance = (1 + drive.base["torque_tolerance"]) * drive.base["speed_ceiling_rpm"] / drive.rpm
    return dict(cycle_s=t_s, phases=stage, hydraulic_s=hydraulic_s, rms_kW=tolerance * sqrt(square_kW2_s / t_s),
                peak_kW=tolerance * peak_kW, average_kW=tolerance * energy_kJ / t_s, heat_kW=heat_kJ / t_s,
                unload_heat_kW=unloading_kJ / t_s, max_bar=max_bar, nominal_header_bar=start_bar,
                return_cap_flow_at_speed_limit_L_min=return_flow_L_min, heat_kJ=heat_kJ, motor_kW=motor_kW,
                tail_inlet_peak_L_min=tail_inlet_peak_L_min, priority_peak_L_min=priority_peak_L_min,
                hp_delivery_L=hp_delivery_L, vane_delivery_L=vane_delivery_L,
                reservoir_turnover_mean_L_min=60 * (hp_delivery_L + vane_delivery_L) / t_s + n_pilot_L_min)


def resistances(path, density_kg_m3):
    loss = 0.
    for row in path:
        if row["kind"] == "orifice":
            equivalent_L_min = row["cd"] * area_mm2(row["d_mm"]) / 1e6 * sqrt(2e5 / density_kg_m3) * 60000
            loss += 1 / equivalent_L_min**2
        else:
            loss += row["dp_bar"] / row["Q_L_min"]**2
    return loss


def all_cases():
    tandem = load(HERE / "tandem.yaml")
    base_pump = load(BASE)["cycle_model"]["pump"]
    a = {name: {density: calculate(params(name, density)) for density in (90, 160)}
         for name in ("a_std", "a_std.125")}
    b = {
        power: {
            rod: {density: calculate(params("b", density, rod), tandem, power, base_pump=base_pump)
                  for density in (90, 160)}
            for rod in tandem["rod_candidates_mm"]
        }
        for power in tandem["motor_candidates_kW"]
    }
    b_control = {
        power: {
            density: calculate(params("b", density, priority=False), tandem, power, base_pump=base_pump)
            for density in (90, 160)
        }
        for power in tandem["motor_candidates_kW"]
    }
    return {"a": a, "b": b, "b_without_priority": b_control}


if __name__ == "__main__":
    print(json.dumps(all_cases(), indent=2, allow_nan=False))

