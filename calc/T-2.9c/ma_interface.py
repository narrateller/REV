"""Size the rear-cover MA interface from the existing branch design flows."""

from math import pi, sqrt


def calculate(baseline, reference):
    mh = baseline["lines"]["MH"]
    pressure_velocity_m_s = mh["Q_L_min"] / 60_000 / (pi / 4 * (mh["DN_mm"] / 1000)**2)
    old = reference["hydraulics"]["phases"]
    phases = {
        "pre_down": (0., "Нет потока MA"),
        "prefill": (old["prefill_eject"]["Q_MA_L_min"], "TF → ZSF → полость A ГЦ"),
        "closed_ports": (old["closed_ports"]["Q_MA_L_min"], old["closed_ports"]["phase"]),
        "regen": (old["regen"]["Q_MA_L_min"], old["regen"]["phase"]),
        "press": (old["press"]["Q_MA_L_min"], old["press"]["phase"]),
        "hold": (old["hold_pressure_taps"]["Q_MA_L_min"], "Контроль давления PTA/PTB"),
        "unload": (old["unload"]["Q_MA_L_min"], old["unload"]["phase"]),
        "gate_open": (0., "Шибер от P1 через VG. ZSF.X открывается после unload"),
        "eject": (0., "TF → ZSF → полость A ГЦ. Подача P1/LP в CYR1/CYR2"),
        "return": (0., "Полость A ГЦ → ZSF → TF через прямое присоединение"),
        "pre_up": (0., "Нет потока MA"),
        "gate_close": (0., "Нет потока MA"),
        "feed": (0., "Нет потока MA"),
        "pilot_reserve": (0., "Нет потока MA"),
        "emergency_dump": (old["emergency_dump"]["Q_MA_L_min"], old["emergency_dump"]["phase"]),
        "residual_dump": (old["residual_dump"]["Q_MA_L_min"], old["residual_dump"]["phase"]),
        "rod_dump": (0., "CYM.B → MEB → TER, отдельный тракт MB"),
        "pressure_relief": (old["pressure_relief"]["Q_MA_L_min"], old["pressure_relief"]["phase"]),
    }
    phases["stop_with_residual"] = (phases["emergency_dump"][0] + phases["residual_dump"][0],
                                   "ME1/ME2 и MEB1/MEB2 открыты параллельно")
    design_flow_L_min = phases["stop_with_residual"][0]
    coincident_relief_upper_L_min = design_flow_L_min + phases["pressure_relief"][0]
    area_per_bore_mm2 = pi / 4 * 28**2
    bore_count = 8
    selected_area_mm2 = bore_count * area_per_bore_mm2
    area_mm2 = design_flow_L_min * 1e6 / 60_000 / pressure_velocity_m_s
    return {
        "flows_by_phase": {name: {"flow_L_min": flow, "path": path} for name, (flow, path) in phases.items()},
        "design_flow_L_min": design_flow_L_min,
        "simultaneous_emergency_and_315_bar_relief_upper_L_min": coincident_relief_upper_L_min,
        "pressure_velocity_m_s": pressure_velocity_m_s,
        "velocity_basis": "design/hydraulics/T-2.9b_circuit.yaml lines.MH: DN40, 265 л/мин",
        "minimum_total_area_mm2": area_mm2,
        "design_equivalent_ID_mm": sqrt(4 * area_mm2 / pi),
        "candidate_rear_axial_ports_count": bore_count,
        "candidate_rear_port_ID_mm": 28,
        "candidate_total_area_mm2": selected_area_mm2,
        "candidate_average_design_velocity_m_s": design_flow_L_min * 1e6 / 60_000 / selected_area_mm2,
        "candidate_average_coincidence_velocity_m_s":
            coincident_relief_upper_L_min * 1e6 / 60_000 / selected_area_mm2,
        "block_pressure_bar": 315,
        "block_integrated": ["MP", "MHOLD", "MRC", "MD", "OR8", "ME1", "OE1", "ME2", "OE2",
                             "MEB1", "MEB2", "RVM", "PTA", "PTB"],
        "block_connections": {
            "MH": "Подача P1 к MHOLD после MP, фланец линии MH если MP вынесен",
            "MRA": "Выход MR из MB на MRC, независимое присоединение к регенерации",
            "D1_return": "MD/OR8 → TRF → T0.RF",
            "TEA_TEB": "Два независимых слива ME1+MEB1 и ME2+MEB2 до отдельных вводов T0",
            "TEM": "RVM → отдельный диффузор T0.EM",
            "DR_pilot": "Внешние X/Y клапанов, отдельный DR, уставки сохранены",
            "ZSF_B": "Отдельная посадка и прямой выход ZSF.B в A ГЦ, через MA-блок расход ZSF не проходит",
        },
        "cover_and_block_target_L": 1.5,
        "minimum_ligament_mm": 10,
        "note": "Вход следующей задачи. Подтвердить распределение потока, герметизацию и FEA крышки Ø520 × 144. "
                "Проверить фактический cap_dead_L в T-2.3, при проектировании блока сохранить независимость сливов.",
    }
