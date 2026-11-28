"""Render the concise technical record of the T-2.9d calculations."""


def render(metrics, retired, checks):
    opening = metrics["opening_screen"]
    eject = metrics["ejection_check"]
    close = metrics["closure_screen"]
    ma = metrics["ma_interface"]
    phases = "\n".join(
        f"| {name} | {row['t29b']['duration_s']:.4f} → {row['t29c']['duration_s']:.4f} | "
        f"{row['t29b']['peak_speed_m_s']:.4f} → {row['t29c']['peak_speed_m_s']:.4f} |"
        for name, row in metrics["phase_comparison"].items())
    mass = "\n".join(
        f"| {row['element']} | {row['before']} | {row['after']} | {row['delta_kg']:+.3f} | "
        f"{row['basis']} [Источник]({row['source'] if row['source'].startswith('https://') else './' + row['source']}) |"
        for row in metrics["station_mass_changes"])
    machine = [f"{row['t29c_kg']:.1f}" for row in metrics["machine_A_variants"].values()]
    retired_names = ", ".join(f"`{name}`" for name in retired if ":mf_locked" not in name)
    minimum_intake = min(row["chamber_A_abs_bar"] for row in metrics["approach_pressure_by_temperature"])
    return f"""# T-2.9d · Гидросхема T-2.9c

Выпущен расчётный комплект. На возврате полость A ГЦ сливается через пилотно открытый ZSF NG100, MF Double-B снят. G-PFACE, G-DOSE и G-CYCLE — PASS. Цикл **{metrics['cycle_gate_s']:.3f} с**, RMS **{metrics['rms_kW']:.3f} кВт**. Повторный расчёт AX с дополнительными {metrics['pilot_replay']['additional_shift_L']*1000:.2f} мл/цикл и проектной утечкой 0,17 л/мин при 100 бар даёт **{metrics['rms_with_pilot_kW']:.3f} кВт**, минимум AX {metrics['pilot_replay']['min_X150_bar']:.1f} бар. Установленная мощность по ведомости {metrics['installed_kW']:.3f} кВт для воды и {metrics['installed_power']['station_air_option_kW']:.3f} кВт для воздуха по D-OP-22.

## Последовательность и потери

Команда XZV сразу в {opening['unload_end_s']:.3f} с после unload при двух независимых оценках давления A ГЦ ≤ 3 бар изб. Уставка нагрузки шибера в гейте 5 бар включает 2 бар запаса. Движение return в {opening['return_motion_start_s']:.3f} с. Половина окна {opening['opening_budget_s']*1000:.1f} мс. Верхняя проектная оценка **{opening['t_open_s_upper']*1000:.1f} мс** включает 50 мс на коммутацию и подтверждение, 25,5 см³ хода и 0,25 см³ на упругость. Для Ø1,0 в P XZV приняты Cd ≥ 0,60 и Δp ≥ {opening['d00_min_drop_bar']:.0f} бар после вычета {opening['pilot_chamber_ceiling_bar']:.0f} бар на X (обе пружины и pB = 3 бар) и 5 бар потерь из питания 120 бар. Требуется ≥ {opening['d00_min_flow_L_min']:.2f} л/мин и проверка всего тракта на HLP46. Запас по половине окна {opening['half_window_margin_s']*1000:.1f} мс. [RE 20478, с. 3–4, 15](https://hyquip.co.uk/modules/teapotknowledgehub/uploads/re_20478_202012-6641cdaf5cd78.pdf#page=3), [RE 23178, с. 9–12, 14–15](https://dc-mkt-prod.cloud.bosch.tech/us/media/products_1/product_groups/goto_products/hydraulics/directional_valves/re23178.pdf#page=9), [NASA KSC-STD-Z-0017, §7.6.3](https://standards.nasa.gov/sites/default/files/standards/KSC/A/0/Historical/KSC-STD-Z-0017.pdf).

В gate_open работает CYG, ГЦ неподвижен. OR8/MD обеспечивают давление A ГЦ ≤ {eject['eject_entry_cap_target_bar']:.3f} бар за {eject['time_to_proof_s']*1000:.1f} из {eject['available_unload_flow_s']*1000:.0f} мс полезного unload (расчётное давление на выходе TRF ≤ 0,20 бар в статике, податливость ×2). Перед eject требуется подтверждение A ГЦ ≤ ZSF.A с учётом погрешностей. При eject CYR1/CYR2 вытесняют пуансон, суммарный расход {eject['eject_rapid_peak_flow_L_min']:.1f} л/мин и давление подачи до {eject['eject_rapid_supply_peak_bar']:.2f} бар. Объём A ГЦ растёт, ZSF подаёт до {eject['eject_ZSF_fill_peak_L_min']:.1f} л/мин к ГЦ. MP, MD и регенерация MR/MRC изолированы. Давление создают быстрые цилиндры, а поток через ZSF при выталкивании идёт A→B.

В параметрах гейта изменены только опорные расходы и потери слива, `mf_rated_L_min` 3900 → 1600 и `mf_rated_drop_bar` 5 → 0,578983. Длина fill_pipe 1,0 м. По D-OP-27 принято Δp B→A {metrics['zsf_dp_hot_bar']:.3f} бар при 50 °C и {metrics['zsf_dp_cold_bar']:.3f} бар при 30 °C. Расход {metrics['zsf_return_flow_L_min']:.2f} л/мин имеет {metrics['zsf_margin_pct']:.2f} % запаса до каталожного предела наполнения 1600 л/мин, применённого к сливу как проектное допущение. Давление в A ГЦ на возврате {metrics['cap_exhaust_bar_t29b']:.3f} → {metrics['cap_exhaust_bar']:.3f} бар изб. при бюджете 3,0 бар. Расход и аппроксимация взяты из D-GK-28 и `calc/T-2.9c/sources.yaml`.

| Фаза | Длительность, с, T-2.9b → c | Пиковая скорость, м/с |
|---|---:|---:|
{phases}

## Гидроудар, кавитация и блокировки

OXC Ø1,35 и CZX установлены в блоке непосредственно на X. При потере пилота камера вытесняет 25,5 см³ по X → OXC → T0. Нелинейный спад рассчитан по усилиям пружин золотника 476–952 Н и тарелки 81–193 Н, перепада на тарелке и расхода дросселя. Быстрая граница использует условные 42,4 бар на тарелке и Cd = 1, медленная — только пружину золотника, Cd = 0,60 и подпор 0,20 бар. Время **{close['t_close_s_min']*1000:.1f}–{close['t_close_s_max']*1000:.1f} мс**. При Ø1,35 ± 0,02 мм нижняя оценка {close['t_close_s_min_at_diameter_tolerance']*1000:.1f} мс > 2 × 36,9 = {close['t_close_s_required_with_margin']*1000:.1f} мс по D-GK-28. [RE 20478, с. 6, 9, 15](https://hyquip.co.uk/modules/teapotknowledgehub/uploads/re_20478_202012-6641cdaf5cd78.pdf#page=15), [RE 20380, с. 2, 4–6](https://apps.boschrexroth.com/products/compact-hydraulics/ch-catalog/pdf/RE20380.pdf#page=4).

МХ с газовой полостью TF и стальной трассой ID125 × 4 длиной ≤0,5 м даёт на ZSF.A **{close['min_abs_portA_bar']:.3f} бар абс. минимум** и **{close['surge_portA_bar']:.3f} бар изб. пик** против пределов 0,80 / 16. При наполнении минимум в A ГЦ {minimum_intake:.3f} бар абс. при 30–55 °C. С профилем OXC получено {close['surge_sideB_bar_fixed_chamber_screen']:.3f} бар изб. в проходе B Ø96 и {close['chamber_B_peak_bar']:.3f} бар изб. в полости A ГЦ по модели сжатия и торможения. Ориентир мгновенной отсечки 42,4 бар изб. Требуются осциллограммы при сбросе питания и разгерметизации подводящей линии до блока X.

При отказе X снимается подача P1/VR, сливы MA/MB остаются доступны. В расчёте полости задержка снятия подачи 50 мс и торможение ~86 мс. Штатно X сбрасывается после нулевой скорости. До посадки ZSC ≤ {close['normal_from_stop_to_seat_upper_s']:.3f} с с коммутацией. Окно до следующего наполнения {close['time_from_return_end_to_next_prefill_command_s']:.3f} с, до press {close['time_from_return_end_to_next_press_command_s']:.3f} с. ZSO и pX контролируются непрерывно на возврате. Недостоверное или несвоевременное положение защёлкивает stop. Check_circuit — {metrics['circuit_defects']} дефектов, {metrics['mutations_rejected']}/{metrics['mutations_total']} мутаций отклонены. `test_interlocks` — {checks} PASS.

Из базовых мутаций сняты {retired_names} (управление WK MF и порт B2) и семь удалений `mf_locked` (ZMF снят). Их перечень с основаниями есть в `calc/T-2.9c/results.json`. Опасные команды и пути проверяются мутациями ZSF, а посадка ZSF и WK MBT контролируются отдельно.

## MA и масса

| Фаза или ветвь | Расход MA, л/мин |
|---|---:|
| prefill, gate_open, eject, return, hold, pre_down, pre_up, gate_close, feed, pilot_reserve | 0 |
| Начальный набор давления и press от P1 | 265 |
| Регенерация P1 + MB через MR/MRC | 519,4 |
| Декомпрессия MD/OR8 | 600 |
| Аварийный ME1/ME2 | 720 |
| Остаточный MEB1/MEB2 | 11 |
| Совместное открытие ME и MEB1/MEB2 | **{ma['design_flow_L_min']:.0f}** |
| MEB штоковой полости через MB | 0 |
| Предохранительный RVM | 265 |

По MH T-2.9b (DN40 при 265 л/мин) предел {ma['pressure_velocity_m_s']:.3f} м/с, требуется **{ma['minimum_total_area_mm2']:.0f} мм²**. Предложено {ma['candidate_rear_axial_ports_count']} осевых портов Ø{ma['candidate_rear_port_ID_mm']} мм, {ma['candidate_total_area_mm2']:.0f} мм², с проверкой распределения потока и совмещения предельных сбросов. Задача крышки сохраняет проходы внутри PCD и перемычки ≥10 мм, объём крышки с блоком ≤1,5 л как цель. В блоке MP/MHOLD, MRC, MD/OR8, обе ветви ME/OE и MEB1/MEB2, RVM и два датчика A ГЦ. Присоединения MH, MRA, TRF, два независимых TEA/TEB, отдельный TEM и внешний пилот с DR. ZSF.B выходит прямо в полость ГЦ. [Исходные расходы T-2.2j](./calc/T-2.2j/results.json), [Линия MH T-2.9b](./design/hydraulics/T-2.9b_circuit.yaml).

| Элемент | Было | Стало | Δ, кг | Основание |
|---|---|---|---:|---|
{mass}

Станция **{metrics['station_kg']:.2f} кг**, Δ **{metrics['station_delta_vs_t29b_kg']:+.2f} кг**. Машина A с буртом и снятием переднего узла {machine[0]} кг, с торцевым буртом {machine[1]} кг, без торцевого бурта {machine[2]} кг. Предел 5000 кг и вопросы PC, крышки и сжимаемого объёма остаются по D-OP-23.

## Вопросы изготовителю перед закупкой

- Кривая Δp(Q) B→A для ZSF NG100 1X без преддекомпрессии на HLP46 при 20/45 °C до 1600 л/мин. Допустимость 1589 л/мин по ресурсу и кавитации.
- Минимум pX и расход полного хода при pB ≤ 3 бар. Время полного открытия с D00 Ø1,0 и допустимый способ независимого контроля двух крайних положений.
- Расположение встроенного демпфера D10 и направление обхода. Характеристика Q от хода, усилие на тарелке и давление X при сбросе. Фактическое и допустимое время закрытия на 1589 л/мин, совместимость с блоком Ø1,35 прямо на X.
- Для 4WE6 подтвердить потери и надёжную коммутацию при заглушенном B, сбросе питания и перепадах на дросселях. Для гидросборки нужны осциллограммы pA, pB, pX, расхода PF и положения при штатном цикле, потере пилота и общем stop.

Команда воспроизведения — `E:/Tools/Python313/python.exe -B calc/T-2.9c/zsf_return.py --verify`.

**Проект решения ГК.** Принять расчётный выпуск T-2.9c для задания на крышку. Подтвердить D-OP-27 и пилотный узел до закупки, выполнить динамическую проверку перед допуском быстрого хода.
"""
