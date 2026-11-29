"""Compare a common TRF return and a pressure-switched second branch."""

from math import floor, pi, sqrt

from decompression import Network, Path, integrate, command_time_ms, step_target_ms, trace_value
from transient import line_response, wave_speed


class Hydraulics:
    def __init__(self, base, circuit, settings, catalogue):
        self.config = base["cycle_model"]["decompression"]
        self.oil = base["cycle_model"]["oil"]
        self.ambient_bar = base["cycle_model"]["tank"]["ambient_bar"]
        self.process = base["cycle_model"]["process"]
        self.window_ms = 1000 * (self.process["unload_s"] - self.process["valve_switch_s"])
        self.catalogue = catalogue
        self.settings = settings
        self.tolerance_mm = settings["diameter_minus_mm"]
        line = circuit["lines"]["TRF"]
        self.return_g = line["Q_L_min"] / sqrt(line["p_design_bar"])
        orifice, valve, ret = self.config["path"]
        assert orifice["d_mm"] == circuit["elements"]["OR8"]["DN_mm"]
        assert valve["Q_L_min"] == circuit["elements"]["MD"]["catalog_flow_at_5bar_L_min"]
        assert ret["Q_L_min"] == line["Q_L_min"] and ret["dp_bar"] == line["p_design_bar"]

    def branch(self, diameter_mm, ng):
        orifice_g = (self.config["path"][0]["cd"] * pi * (diameter_mm / 1000)**2 / 4
                     * sqrt(2e5 / self.oil["density_kg_m3"]) * 60_000)
        valve_g = self.catalogue["rated_flow_L_min_by_ng"][ng] / sqrt(self.catalogue["reference_drop_bar"])
        return Path(orifice_g, valve_g)

    def network(self, d1_mm, ng1=32, d2_mm=None, ng2=32, tolerance_mm=0.):
        return Network(self.branch(d1_mm - tolerance_mm, ng1), self.return_g,
                       self.branch(d2_mm - tolerance_mm, ng2) if d2_mm else None)

    def return_screen(self, chamber, trace):
        """MOC on TRF with a fixed T0 boundary and project length/front sensitivity."""
        start_bar = chamber.back_bar + self.ambient_bar
        rise_ms = self.catalogue["iso_response_ms_by_ng"][32]
        end_ms = trace[-1][0]
        bore_m = self.settings["TRF_ID_mm"] / 1000
        rho = self.oil["density_kg_m3"]
        acoustic_m_s = wave_speed(rho, self.oil["bulk_modulus_Pa"], bore_m, self.settings["TRF_wall_mm"] / 1000)

        def flow_m3_s(time_s):
            elapsed_ms = time_s * 1000 - rise_ms
            opening = max(0., min(1., 1. + elapsed_ms / rise_ms, 1. + (end_ms - elapsed_ms) / rise_ms))
            q_L_min = trace_value(trace, elapsed_ms, 2) + trace_value(trace, elapsed_ms, 3)
            return -q_L_min * opening / 60_000

        rows = []
        for length_m in self.settings["TRF_lengths_m"]:
            for cells in (16, 32):
                result = line_response(length_m, bore_m, acoustic_m_s, rho, 1., flow_m3_s,
                                       (end_ms + 2 * rise_ms) / 1000, start_bar * 1e5, cells,
                                       initial_fraction=0.,
                                       friction=lambda flow: (flow * 60_000 / self.return_g)**2 * 1e5)
                rows.append(dict(length_m=length_m, cells=cells,
                                 peak_TRF_gauge_bar=result["port_max_abs_bar"] - self.ambient_bar,
                                 min_bulk_abs_bar=result["port_min_abs_bar"],
                                 T0_fixed_boundary_bar=chamber.back_bar))
        return rows

    def measure(self, chamber, network, sw=None, delay_ms=0., rise_ms=0., *, moc=True):
        times, trace = integrate(chamber, network, sw, delay_ms, rise_ms)
        if not rise_ms:
            exact = step_target_ms(chamber, network, sw, delay_ms, chamber.entry_bar)
            assert abs(times["entry"] - exact) < .0001
        q1 = max(row[2] for row in trace)
        q2 = max(row[3] for row in trace)
        total = max(primary + secondary for _, _, primary, secondary in trace)
        compliance = chamber.compliance_mL_bar
        actual_bar = trace_value(trace, command_time_ms(chamber, network, sw) + delay_ms, 1) if sw else None
        indices = []
        for index, (branch, peak) in enumerate(zip((network.primary, network.secondary), (q1, q2), strict=True)):
            # Upper screening index with zero vapour pressure and recovered static outlet pressure.
            ratios = [(self.ambient_bar + chamber.back_bar + ((a + b) / self.return_g)**2)
                      / (q / branch.orifice_L_min_sqrt_bar)**2
                      for _, _, a, b in trace if (q := (a, b)[index]) > 0] if peak else []
            indices.append(min(ratios) if ratios else None)
        row = dict(t_entry_ms=times["entry"], t_guard_ms=times["guard"],
                   physical_min_unload_s=self.process["valve_switch_s"] + times["entry"] / 1000,
                   max_dp_dt_bar_ms=total / (60 * compliance),
                   Q_first_L_min=q1, Q_second_L_min=q2, Q_TRF_L_min=total,
                   surge_TRF_quasisteady_bar=chamber.back_bar + (total / self.return_g)**2,
                   p_cap_window_end_upper_bar=max(chamber.entry_bar, trace_value(trace, self.window_ms, 1)),
                   p_cap_at_second_start_bar=actual_bar,
                   cap_energy_at_switch_J=.05 * compliance * sw**2 if sw else None,
                   cap_energy_at_second_start_J=.05 * compliance * actual_bar**2 if sw else None,
                   cap_energy_initial_J=.05 * compliance * chamber.start_bar**2,
                   released_oil_L=compliance * (chamber.start_bar - chamber.entry_bar) / 1000,
                   cap_abs_bar_at_entry=chamber.entry_bar + self.ambient_bar,
                   cavitation_indices_zero_vapour=indices)
        if moc:
            row["return_MOC"] = self.return_screen(chamber, trace)
        return row

    def optimise(self, chambers, delay_ms, peak_ceiling_L_min, ng=32):
        """Choose p_sw against immediate full opening at nominal diameter."""
        increment = self.settings["switch_setpoint_quantum_bar"]
        d1_mm = 8.49
        largest = list(chambers.values())[-1]

        def trial(d2_mm):
            nominal = self.network(d1_mm, d2_mm=d2_mm, ng2=ng)
            worst = self.network(d1_mm, d2_mm=d2_mm, ng2=ng, tolerance_mm=self.tolerance_mm)
            ceiling_bar = largest.back_bar + (peak_ceiling_L_min / nominal.conductance(1.))**2
            sw = floor(ceiling_bar / increment) * increment
            return step_target_ms(largest, worst, sw, delay_ms, largest.entry_bar), d2_mm, sw

        _, d2_mm, sw = min(trial(step / 100) for step in range(300, 1201))
        return dict(d1_mm=d1_mm, ng1=32, d2_mm=d2_mm, ng2=ng), sw
