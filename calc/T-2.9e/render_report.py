"""Render the Russian stop report and metrics from the evaluated study."""

from study import HERE, ROOT, read_json, write_json


LABELS = {
    "reference": "T-2.9c, OR8 Ø8,50",
    "larger_orifice": "Один увеличенный дроссель",
    "parallel_NG32": "Две ступени, второй 2WRCE NG32",
    "MD_NG40": "MD NG40, OR8 Ø8,50",
    "MD_NG50": "MD NG50, OR8 Ø8,50",
}


def surge(data, corner="slow"):
    rows = [row for case in data["by_cap_dead"].values()
            for row in case[corner].get("return_MOC", [])]
    return max(row["peak_TRF_gauge_bar"] for row in rows), min(row["min_bulk_abs_bar"] for row in rows)


def peak(data, key):
    return max(case[corner][key] for case in data["by_cap_dead"].values() for corner in ("slow", "earliest"))


def fmt(value, digits=3):
    return "—" if value is None else f"{value:.{digits}f}"


def main():
    data = read_json(HERE / "results.json")
    checks = read_json(ROOT / "self_check.json")
    variants = data["variants"]
    selected = variants["parallel_NG32"]
    volume_labels = ("0.8", "3.816", "5.0")
    staged = selected["by_cap_dead"]
    slow = staged["5.0"]["slow"]
    early = data["early_linear_aperture_ramp_5_L"]
    old = data["gates_reference"]
    ideal = data["gates_optimistic_instant"]
    zsf = data["ZSF_reference"]["closure"]
    pilot = data["pilot_replay"]
    budget = data["volume_budget"]
    cycle_lo, cycle_hi = budget["optimistic_fixed_unload_cycle_L_bracket"]
    fill_lo, fill_hi = budget["optimistic_fill_volume_L_bracket"]
    ref_surge, _ = surge(variants["reference"])
    stage_surge, stage_min = surge(selected)
    stage_early_surge, stage_early_min = surge(selected, "earliest")
    surge_normal = max(stage_surge, stage_early_surge)
    outlet_min = min(stage_min, stage_early_min)
    check = checks["reference_circuit"]
    test_count = checks["reference_interlock_tests"]["passed"]

    rows = []
    for name, variant in variants.items():
        case_data = variant["by_cap_dead"]
        times = [case_data[label]["slow"]["t_entry_ms"] for label in volume_labels]
        result = f"{times[0]:.2f} / {times[1]:.2f} / {times[2]:.2f}"
        title = LABELS[name]
        if name == "larger_orifice":
            title += f" Ø{variant['geometry']['d1_mm']:.2f}"
        if name == "parallel_NG32":
            title += f", Ø{variant['geometry']['d1_mm']:.2f} + Ø{variant['geometry']['d2_mm']:.2f}"
        p_trf = max(surge(variant)[0], surge(variant, "earliest")[0]) if name == "parallel_NG32" else surge(variant)[0]
        rows.append(f"| {title} | {result} | {peak(variant, 'max_dp_dt_bar_ms'):.3f} | "
                    f"{peak(variant, 'Q_first_L_min'):.1f} / {peak(variant, 'Q_second_L_min'):.1f} / "
                    f"{peak(variant, 'Q_TRF_L_min'):.1f} | {p_trf:.2f} | {variant['added_catalogue_kg']:+.1f} |")
    compared_rows = "\n".join(rows)

    gate_rows = []
    for label in data["cap_dead_L"]:
        ref, instant = old[label], ideal[label]
        res = staged[label]["slow"]
        binding = "physics" if res["t_entry_ms"] > data["target_window_ms"] else "allowance"
        gate_rows.append(f"| {label} | {ref['physical_min_unload_s']:.4f} / {ref['binding']} | "
                         f"{res['physical_min_unload_s']:.4f} / {binding} | "
                         f"{instant['physical_min_unload_s']:.4f} / {instant['binding']} | "
                         f"{fmt(instant['cycle_s'])} / {fmt(instant['rms_kW'])} | "
                         f"{instant['gates']['G-CYCLE']} |")
    scan = "\n".join(gate_rows)
    nominal_lim = data["primary_limit_L_min"]
    proof = data["step_bounds_at_5_L"]
    sw = selected["p_sw_bar"]
    trial_gallery = data["added_gallery_L"]
    press_range = [case["p_start_bar"] for case in old.values()]
    p1 = pilot["base_plus_channel"]
    pc = pilot["cover_plus_channel"]
    report = f"""# T-2.9e · STOP по D-OP-28

При **5,0 л** ни один рассмотренный тракт с подтверждаемыми характеристиками не укладывается в **130 мс**. Лучший аналог до подтверждения — параллельная ступень с 2WRCE NG32. При полном открытии через 21 мс после порога она даёт **{slow['t_entry_ms']:.2f} мс**, а скрининг указывает на превышение 5 бар в TRF и нехватку пилотного давления. Выпуск схемы, SVG, блокировок, ведомости и квалификационных params приостановлен.

## Сравнение

| Тракт | До eject_entry при 0,8 / 3,816 / 5,0 л, мс | Пик, бар/мс | Q₁ / Q₂ / Q TRF, л/мин | Пик TRF, бар изб. | Δ массы COTS, кг |
|---|---:|---:|---:|---:|---:|
{compared_rows}

Время рассчитано при d − 0,02 мм. Это проверка чувствительности, поскольку IT для OR8 в исходных данных отсутствует. Пики расхода и dp/dt учитывают номинальный диаметр и для второй ступени раннее полное открытие. C = (cap_dead + A·x_press_end)·2/E, Cd = 0,62, p_b = 0,20 бар, p0 = {min(press_range):.3f}–{max(press_range):.3f} бар из прогона press. Последовательная модель T-0.4b воспроизведена независимым RK4. Для параллельной схемы TRF общий и расход в нём равен сумме ветвей. [Расчёт](calc/T-2.9e/study.py) · [Исходные данные](calc/T-2.9e/sources.yaml)

При 0,8 л предел 4,13 бар/мс ограничивает первую ступень до {nominal_lim:.2f} л/мин. Для любой одной ступени с квадратичными потерями это даёт нижнюю границу **{data['single_stage_t_entry_lower_bound_5_L_ms']:.2f} мс** при 5,0 л. Номинальные точки MD NG32/40/50 — 1100/1800/2700 л/мин при 5 бар. Гарантированный Q_max в доступных выписках не найден. TRF имеет проектную точку 1100 л/мин и 5 бар. У увеличенного дросселя пик превышает также проектные 600 л/мин для OR8 и MD.

В конце окна 130 мс при 5,0 л остаётся {slow['p_cap_window_end_upper_bar']:.3f} бар при цели 0,534 бар. При p_sw = **{sw:.1f} бар** энергия ½·C·p² составляет {slow['cap_energy_at_switch_J'] / 1000:.2f} кДж из {slow['cap_energy_initial_J'] / 1000:.2f} кДж. Через 21 мс в момент открытия остаётся {slow['p_cap_at_second_start_bar']:.1f} бар и {slow['cap_energy_at_second_start_J'] / 1000:.2f} кДж. При раннем открытии ограничен суммарный расход в общем TRF. Нижняя граница при полном открытии после задержки 21 / 24 / 34 мс, даже при идеальном подборе второй ветви без допусков и добавочного объёма, равна {proof['21']['t_entry_ms']:.2f} / {proof['24']['t_entry_ms']:.2f} / {proof['34']['t_entry_ms']:.2f} мс. При 5,0 л предел задержки для этой модели — **{data['maximum_step_delay_ms']:.2f} мс** с резервом 10 мс. Гипотетическая линейная кромка 10 + 11 мс даёт {early['t_entry_ms']:.2f} мс. Для её применения нужна характеристика открытия при фактическом давлении пилота.

Вторая ступень добавляет минимум {selected['added_catalogue_kg']:.1f} кг COTS с WK и E к станции {data['station_reference_kg']:.2f} кг. Один пробный жёсткий канал Ø20 × 80 увеличит объём A на {trial_gallery:.4f} л. Объём до закрытого седла, масса корпуса и трасса требуют компоновки. Монтажные цилиндрические огибающие NG32/40 составляют {data['catalogue_mount_bore_envelope_L']['32']:.3f}/{data['catalogue_mount_bore_envelope_L']['40']:.3f} л, по ним нельзя определить смоченный объём A. Для замены MD новая привалка потребует отдельного расчёта массы и объёма.

## Слив, кавитация и блокировки

- Статическая оценка TRF для второй ступени до {peak(selected, 'surge_TRF_quasisteady_bar'):.2f} бар изб. Модель характеристик с общим TRF ID100, длиной 0,5–2 м и условным фронтом основного MD 11 мс даёт формальный пик до **{surge_normal:.2f} бар изб.** против {ref_surge:.2f} для T-2.9c. При ранней линейной кромке на 5,0 л пик до {max(row['peak_TRF_gauge_bar'] for row in early['return_MOC']):.2f} бар. Однофазная модель даёт отрицательные минимумы, что указывает на потерю применимости упругой модели для оценки кавитации. Числа пиков служат скринингом. Подпор T0 = 0,20 бар задан как граничное условие. Без геометрии трассы, диффузора и характеристики T0 проверка всплеска в баке остаётся открытой. TRF идёт непосредственно в T0.E. F2 через TR и водяной GL через отдельную циркуляцию, прямой расход импульса через них 0. Пределы корпуса F2/масляной стороны GL 25/12 бар. Передачу пульса через T0 этот расчёт не определяет.
- Для кавитации за дросселями рассчитаны восстановленное давление и индексы, для полости A — давление до eject_entry. Давление в сжатой струе и допустимый индекс кромки в источниках отсутствуют. Повторный прогон возврата ZSF даёт {zsf['surge_portA_bar']:.3f} бар изб. на порте A при лимите 16, минимум там {zsf['min_abs_portA_bar']:.3f} бар абс. и t_close ≥ {1000 * zsf['t_close_s_min_at_diameter_tolerance']:.1f} мс при OXC Ø1,35 ± 0,02, порог {1000 * zsf['t_close_s_required_with_margin']:.1f} мс. Эти числа относятся к принятому возврату T-2.9c.
- Для NG32 replay учитывает два хода по {p1['one_stroke_mL']:.1f} мл и паспортный пик {p1['catalog_pilot_peak_L_min']} л/мин при X = 150 бар. При питании XMD2 только в unload получены RMS {p1['unload_only']['rms_kW']:.3f}/{pc['unload_only']['rms_kW']:.3f} кВт для базы/крышки с каналом и минимум X150 {pc['unload_only']['min_X150_bar']:.1f} бар на крышке при требуемых {pc['required_pilot_bar']} бар. Это нижний предел модели при исчерпанном запасе. На базе с тем же объёмом минимум без новой ступени {p1['matched_reference']['min_X150_bar']:.1f} бар. На крышке запас исчерпан уже в контрольном прогоне без второй ступени. Дополнительная работа двух ходов до {pc['valve_stroke_energy_upper_kJ']:.3f} кДж. При непрерывном питании RMS {p1['always_live']['rms_kW']:.3f}/{pc['always_live']['rms_kW']:.3f} кВт. Достичь паспортного отклика на фактическом пилоте ещё предстоит подтвердить.
- Условие для дальнейшей КД — оба канала давления ≤ p_sw только в unload, подтверждение положения, при неоткрытии продолжение через OR8 с сигналом и продлением unload. На 5,0 л резервный спуск занимает {old['5.0']['t_entry_ms']:.2f} мс по базовому гейту. Gate_open, ZSF и eject ждут своих исходных разрешений. Контроль T-2.9c дал {check['defects']} дефектов, {check['mutations_rejected']}/{check['mutations_total']} мутаций и {test_count} тестов PASS. Эти результаты относятся к действующим блокировкам.

## Гейт и бюджет T-2.3

| cap_dead, л | T-2.9c min unload, с / binding | Две ступени с задержкой, с / binding | Мгновенная ступень, с / binding | Оптимистичный цикл, с / RMS, кВт | G-CYCLE, мгновенно |
|---:|---:|---:|---:|---:|---|
{scan}

Диагностический гейт двух ступеней использует независимые эквивалентные возвраты DN100 и мгновенное открытие с порогом, скорректированным по пику расхода. С крышкой и пробным каналом он даёт {ideal['cover_plus_channel']['cycle_s']:.3f} с и {ideal['cover_plus_channel']['rms_kW']:.3f} кВт без дополнительного пилота. Замена тракта в диагностике меняет только cycle_model.decompression и cap_dead_L вверх. Корневые гейты воспроизводят T-2.9c. Меняется только cap_dead_L в случае крышки. G-PFACE и G-DOSE проходят, G-CYCLE на крышке отклоняет unload 0,20 с. Двойной прогон идентичен побайтно. [База](gates.t29e.json) · [Крышка](gates.t29e_cover.json)

Даже при мгновенной второй ступени цикл пересекает 5,95 с в диапазоне **{cycle_lo:.3f}–{cycle_hi:.3f} л**. Текущий TF 55 л даёт более жёсткую границу fill_routes_admissible **{fill_lo:.3f}–{fill_hi:.3f} л**. После крышки и пробного канала остаётся условно **{budget['optimistic_V_out_after_fill_and_trial_gallery_L']:.3f} л** бюджета T-2.3. Квалифицированного бюджета с проверенной декомпрессией до 5,0 л пока нет.

Для продолжения требуется подтвердить запрос изготовителю. Нужны гарантированные Q_max и Q(Δp, положение) B→A, нижняя и верхняя задержки и осциллограмма открытия под HLP46 30–55 °C при фактическом X150, импульсный расход и утечка пилота, предельный индекс кавитации и допустимый импульс противодавления. Нужны IT дросселей и замеры TRF/T0. Цель 5,95 с и допуск unload 0,20 с применены по карточке.
"""
    path = ROOT / "report.md"
    path.write_text(report, encoding="utf-8", newline="\n")
    saved = path.read_text(encoding="utf-8")
    assert saved == report and "?" not in saved and "\ufffd" not in saved and "декомпресс" in saved

    metrics = dict(task=data["task"], status=data["status"], chosen=None,
                   diagnostic_candidate=data["diagnostic_candidate"],
                   t_entry_ms={label: staged[label]["slow"]["t_entry_ms"] for label in volume_labels},
                   physical_min_unload_s={label: staged[label]["slow"]["physical_min_unload_s"]
                                          for label in volume_labels},
                   max_dp_dt_bar_ms=peak(selected, "max_dp_dt_bar_ms"),
                   Q_peak_by_element_L_min={"OR8": peak(selected, "Q_first_L_min"),
                                            "MD": peak(selected, "Q_first_L_min"),
                                            "OR2": peak(selected, "Q_second_L_min"),
                                            "MD2": peak(selected, "Q_second_L_min"),
                                            "TRF": peak(selected, "Q_TRF_L_min")},
                   Q_max_by_element_L_min=selected["Q_max_by_element_L_min"],
                   surge_TRF_bar=surge_normal, surge_portA_bar=zsf["surge_portA_bar"],
                   cavitation_min_abs_bar=None,
                   TRF_single_phase_screen_min_abs_bar=outlet_min,
                   cavitation_scope="Single-phase TRF screen lost validity. Vena contracta pressure unknown.",
                   cycle_s={"t29e": None, "cover": None},
                   rms_kW={"t29e": None, "cover": None},
                   optimistic_cycle_s={"t29e": ideal["base_plus_channel"]["cycle_s"],
                                       "cover": ideal["cover_plus_channel"]["cycle_s"]},
                   diagnostic_rms_with_pilot_kW={"t29e": p1["unload_only"]["rms_kW"],
                                                 "cover": pc["unload_only"]["rms_kW"]},
                   cap_dead_at_5p95_L=None, optimistic_cap_dead_at_5p95_L_bracket=[cycle_lo, cycle_hi],
                   optimistic_V_out_after_fill_and_trial_gallery_L=budget["optimistic_V_out_after_fill_and_trial_gallery_L"],
                   mass_added_kg=None, catalogue_mass_added_lower_bound_kg=selected["added_catalogue_kg"],
                   station_kg=None, reference_station_kg=data["station_reference_kg"],
                   check_circuit={"release": "not_run_STOP", "reference": check},
                   interlock_tests={"release": "not_run_STOP", "reference_passed": test_count})
    write_json(ROOT / "metrics.json", metrics)


if __name__ == "__main__":
    main()
