"""MOC/DVCM in SI, adapted from calc/T-2.9f/round2_transient.py."""
from math import ceil, pi, sqrt

from diagnostics.trf_model import quadratic_flow, viscosity_m2_s

BAR = 100_000


class Pipe:
    def __init__(self, geometry, oil, temperature_C, dx_m, initial_Pa):
        length_m, bore_mm, wall_mm = geometry
        self.n = ceil(length_m / dx_m)
        self.dx = length_m / self.n
        self.bore = bore_mm / 1000
        self.area = pi * self.bore**2 / 4
        self.rho = oil["density_kg_m3"]
        self.wave = 1 / sqrt(self.rho * (1 / oil["bulk_modulus_Pa"] + self.bore / (210e9 * wall_mm / 1000)))
        self.Z = self.rho * self.wave / self.area
        self.nu = viscosity_m2_s(oil["viscosity_C_mm2_s"], temperature_C)
        self.p = [initial_Pa] * (self.n + 1)
        self.ql = [0.] * (self.n + 1)
        self.qr = [0.] * (self.n + 1)
        self.cavity = [0.] * (self.n + 1)
        self.peak = self.minimum = initial_Pa
        self.peak_ms = self.minimum_ms = 0.
        self.max_velocity_m_s = 0.
        self.collapse = None
        self.volume = 0.
        self.collapse_count = 0

    def characteristics(self, dt):
        distance = self.wave * dt
        c = distance / self.dx
        inverse = 1 - c
        laminar = 64 * self.nu / self.bore
        loss_factor = self.rho * distance / (2 * self.bore)
        plus, minus = [], []
        for i in range(self.n):
            j = i + 1
            qr = c * self.qr[i] + inverse * self.ql[j]
            ql = c * self.ql[j] + inverse * self.qr[i]
            vr, vl = qr / self.area, ql / self.area
            loss_r = loss_factor * vr * max(laminar, .035 * abs(vr))
            loss_l = loss_factor * vl * max(laminar, .035 * abs(vl))
            plus.append(c * self.p[i] + inverse * self.p[j] + self.Z * qr - loss_r)
            minus.append(c * self.p[j] + inverse * self.p[i] - self.Z * ql + loss_l)
        return plus, minus

    def record_collapse(self, pressure, count=1):
        self.collapse = max(pressure, self.collapse if self.collapse is not None else pressure)
        self.collapse_count += count

    def interior(self, plus, minus, floor, dt):
        for i in range(1, self.n):
            left, right = plus[i - 1], minus[i]
            p = (left + right) / 2
            q = (left - right) / (2 * self.Z)
            q_left, q_right = (left - floor) / self.Z, (floor - right) / self.Z
            old = self.cavity[i]
            volume = old + dt * (q_right - q_left)
            if (p < floor or old > 0) and volume > 0:
                self.p[i], self.ql[i], self.qr[i], self.cavity[i] = floor, q_left, q_right, volume
                continue
            if old > 0:
                self.record_collapse(p)
            self.p[i], self.ql[i], self.qr[i], self.cavity[i] = p, q, q, 0.

    def log(self, time_ms):
        highest, lowest = max(self.p), min(self.p)
        if highest > self.peak:
            self.peak, self.peak_ms = highest, time_ms
        if lowest < self.minimum:
            self.minimum, self.minimum_ms = lowest, time_ms
        velocity = max(max(self.ql), -min(self.ql), max(self.qr), -min(self.qr)) / self.area
        self.max_velocity_m_s = max(self.max_velocity_m_s, velocity)
        self.volume = max(self.volume, sum(self.cavity))

    def result(self, ambient):
        return dict(cells=self.n, wave_m_s=self.wave, peak_bar=(self.peak - ambient) / BAR,
                    peak_ms=self.peak_ms, min_abs_bar=self.minimum / BAR, minimum_ms=self.minimum_ms,
                    velocity_max_m_s=self.max_velocity_m_s, cavity_max_mL=self.volume * 1e6,
                    cavity_at_end_mL=sum(self.cavity) * 1e6, collapses=self.collapse_count,
                    collapse_peak_bar=None if self.collapse is None else (self.collapse - ambient) / BAR)


def restriction(up, down, Z, R):
    return quadratic_flow(up - down, Z, R) if up != down else 0.


def connect(high, low, inc_high, inc_low, R, floor, dt):
    """Solve OR8 with a DVCM node at each lip. Enumerate possible active sets."""
    old_h, old_l = high.cavity[-1], low.cavity[0]
    for vapor_h, vapor_l in ((False, False), (True, False), (False, True), (True, True)):
        z_h = 0. if vapor_h else high.Z
        z_l = 0. if vapor_l else low.Z
        q = restriction(floor if vapor_h else inc_high, floor if vapor_l else inc_low, z_h + z_l, R)
        ph = floor if vapor_h else inc_high - high.Z * q
        pl = floor if vapor_l else inc_low + low.Z * q
        qh, ql = (inc_high - ph) / high.Z, (pl - inc_low) / low.Z
        if not vapor_h:
            if ph < floor:
                continue
            q_floor = restriction(floor, floor if vapor_l else inc_low, z_l, R)
            if old_h > 0 and old_h + dt * (q_floor - (inc_high - floor) / high.Z) > 0:
                continue
        if not vapor_l:
            if pl < floor:
                continue
            q_floor = restriction(floor if vapor_h else inc_high, floor, z_h, R)
            if old_l > 0 and old_l + dt * ((floor - inc_low) / low.Z - q_floor) > 0:
                continue
        vh, vl = old_h + dt * (q - qh), old_l + dt * (ql - q)
        if (vapor_h and vh <= 0) or (vapor_l and vl <= 0):
            continue
        if old_h and not vapor_h:
            high.record_collapse(ph)
        if old_l and not vapor_l:
            low.record_collapse(pl)
        high.p[-1], high.ql[-1], high.cavity[-1] = ph, qh, vh if vapor_h else 0.
        low.p[0], low.qr[0], low.cavity[0] = pl, ql, vl if vapor_l else 0.
        return q
    raise ArithmeticError("inconsistent OR8 cavity boundary")


def tank_boundary(pipe, incoming_Pa, tank_Pa, resistance, floor_Pa, dt):
    q = restriction(incoming_Pa, tank_Pa, pipe.Z, resistance)
    p = incoming_Pa - pipe.Z * q
    old = pipe.cavity[-1]
    if p < floor_Pa or old:
        q_in_floor = (incoming_Pa - floor_Pa) / pipe.Z
        q_out_floor = restriction(floor_Pa, tank_Pa, 0., resistance)
        volume = old + dt * (q_out_floor - q_in_floor)
        if volume > 0:
            pipe.p[-1], pipe.ql[-1], pipe.cavity[-1] = floor_Pa, q_in_floor, volume
            return
        if old:
            pipe.record_collapse(p)
    pipe.p[-1], pipe.ql[-1], pipe.cavity[-1] = p, q, 0.


def simulate(cfg, release, case):
    rho = cfg["oil"]["density_kg_m3"]
    ambient = cfg["tank"]["ambient_bar"] * BAR
    static = ambient + case["outlet_gauge_bar"] * BAR
    high, low = (Pipe(case[key], cfg["oil"], case["temperature_C"], case["dx_m"], static)
                 for key in ("D1", "diffuser"))
    dt = min(pipe.dx / pipe.wave for pipe in (high, low))
    floor = case["floor_abs_bar"] * BAR
    area = pi * (case["or8_mm"] / 1000)**2 / 4
    path = cfg["decompression"]["path"]
    orifice = next(element for element in path if element["kind"] == "orifice")
    md = next(element for element in path if "Q_max_L_min" in element)
    R_tank = rho * case["outlet_K"] / (2 * case["outlet_area_m2"]**2)
    R_or = rho / (2 * (orifice["cd"] * area)**2)
    R_md = md["dp_bar"] * BAR / (md["Q_L_min"] / 60_000)**2
    chamber = ambient + release["p_start_bar"] * BAR
    compliance = release["cap_volume_L"] / 1000 * cfg["decompression"]["compliance_multiplier"] / cfg["oil"]["bulk_modulus_Pa"]
    targets = {name: ambient + cfg["decompression"][key] * BAR for name, key in
               (("entry", "eject_entry_bar"), ("guard", "release_guard_bar"))}
    timing, peak, at_ms = {}, [0., 0.], [0., 0.]
    previous_qo, max_opening_rise_m3_s2 = 0., 0.
    start_close, rise, fall = (case[key] / 1000 for key in ("close_ms", "open_ms", "fall_ms"))
    stop = start_close + fall + case.get("settling_ms", 60.) / 1000
    chamber_Z = dt / (2 * compliance)
    for step in range(1, ceil(stop / dt) + 1):
        time = step * dt
        fraction = min(1., time / rise) if rise else 1.
        if time >= start_close:
            fraction *= max(0., 1 - (time - start_close) / fall) if fall else 0.
        if fraction:
            R = R_md / fraction**2 if case["profile"] == "edge_area" else (R_or + R_md) / fraction**2 - R_or
        hp, hm = high.characteristics(dt)
        lp, lm = low.characteristics(dt)
        high.interior(hp, hm, floor, dt)
        low.interior(lp, lm, floor, dt)
        inc = float(hm[0])
        qm = restriction(chamber, inc, high.Z + chamber_Z, R) if fraction else 0.
        p = inc + high.Z * qm
        right = qm
        old = high.cavity[0]
        if p < floor or old > 0:
            boundary = restriction(chamber, floor, chamber_Z, R) if fraction else 0.
            q_floor = (floor - inc) / high.Z
            volume = old + dt * (q_floor - boundary)
            high.cavity[0] = max(0., volume)
            if volume > 0:
                p, qm, right = floor, boundary, q_floor
            elif old > 0:
                high.record_collapse(p)
        high.p[0], high.qr[0] = p, right
        qo = connect(high, low, float(hp[-1]), float(lm[0]), R_or, floor, dt)
        if time <= rise and time < start_close:
            max_opening_rise_m3_s2 = max(max_opening_rise_m3_s2, (qo - previous_qo) / dt)
        previous_qo = qo
        if R_tank:
            tank_boundary(low, lp[-1], static, R_tank, floor, dt)
        else:
            low.p[-1], low.ql[-1] = static, (lp[-1] - static) / low.Z
        before = chamber
        chamber -= dt * qm / compliance
        for label, target in targets.items():
            if label not in timing and before > target >= chamber:
                timing[label] = 1000 * (time - dt * (target - chamber) / (before - chamber))
        for i, flow in enumerate((qm, qo)):
            if flow > peak[i]:
                peak[i], at_ms[i] = flow, 1000 * time
        high.log(time * 1000)
        low.log(time * 1000)
    return dict(case=case, step_us=dt * 1e6, D1=high.result(ambient), LP=low.result(ambient),
                Q_MD_peak_L_min=peak[0] * 60_000, Q_OR8_peak_L_min=peak[1] * 60_000,
                t_Q_MD_peak_ms=at_ms[0], t_Q_OR8_peak_ms=at_ms[1], targets_ms=timing,
                dp_dt_bar_ms=peak[0] / compliance / 1e8, jouwkowsky_D1_bar=high.Z * peak[0] / BAR,
                opening_hand_delta_bar=2 * rho * case['diffuser'][0] * max_opening_rise_m3_s2 / low.area / BAR)

