# T-2.9g · 20261202T231737.958628Z-1edd9de2

- status=PASS · backend=alm · model=gpt-6.2-sol · reasoning_effort=high · elapsed_s=1374.253 · tokens_used=216428 · returncode=0
- G-SCOPE PASS · 0 paths
- Изменено 0
- Новых 65 · calc/T-2.9g 17, calc/T-2.9g/diagnostics 12, calc/T-2.9g/release_checks 10, . 9, calc/T-2.9g/diagnostics/round1 9, design/hydraulics 4, calc/T-2.9g/checks 2, calc/T-2.9g/params 2

## Итог

**STOP.**

| Критерий приёмки карточки | Значение | Предел | PASS/FAIL |
|---|---|---|---|
| dp/dt, расход MD, спуск крышки | 4,120 бар/мс · 629,9 л/мин · 126,03 мс | ≤ 4,40 бар/мс · ≤ 1100 л/мин · ≤ 130 мс | PASS |
| P1, P3, перелив и опорожнение | 2,69 бар изб. · 0,02 бар абс. · схлоп. 1,95 бар изб. · 9,98 л · 2,04 с (оценка). Отметки БД и трасса до T0 не подтверждены | P1 ≤ 4,65 · P3 ≥ 0,30 или схлоп. ≤ 4,65 · без перелива · ≤ 5,5 с | FAIL |
| P2 и RMS, крышка / бюджет | 130,83 / 131,37 бар · 29,925 / 29,845 кВт | ≥ 120 бар · ≤ 30,0 кВт | PASS |
| G-PFACE, G-DOSE, G-CYCLE и бюджет | 6/6 PASS · 5,94500 / 5,97975 с · 5,89 л | PASS на обоих входах · ≤ 5,98 с · ≥ 5,5 л | PASS |
| Ведомость, схема, блокировки и мутации | +35,86 кг без кредита TRF · база 0 дефектов и 229 тестов · 3/3 мутации на диагностике | ≤ 10 кг · 0 дефектов и PASS тестов выпуска · 3/3 мутации | FAIL |
| Двойной прогон и кодировка | 6/6 файлов идентичны · UTF-8 | Идентичные results, gates, checks · 0 запрещённых символов | PASS |
Остальные строки блока в summary.json.

## Расчётные гейты (main)

- calc/T-2.9g/params/params.t29g_cover.yaml · G-PFACE PASS · G-DOSE PASS · G-CYCLE PASS · G-CYCLE value=5.945000000000744 s · rms_power_kW=29.92481704640402
- calc/T-2.9g/params/params.t29g_budget.yaml · G-PFACE PASS · G-DOSE PASS · G-CYCLE PASS · G-CYCLE value=5.979750000000806 s · rms_power_kW=29.786861430294387

## Acceptance

| Критерий | Значение | Предел | Статус |
| --- | --- | --- | --- |
| dp/dt ≤ 4,40 бар/мс (3,816 л, Ø9,52), Q MD ≤ 1100 л/мин, спуск ≤ 130 мс (3,816 л, Ø9,50) | {"dp_dt_bar_ms":4.120051323813652,"Q_MD_L_min":629.8945440549719,"eject_entry_ms":126.0303570404911} | {"dp_dt_bar_ms":4.4,"Q_MD_L_min":1100,"eject_entry_ms":130} | PASS |
| P1 ≤ 4,65 бар изб. и P3 (≥ 0,3 бар абс. или схлопывание ≤ 4,65) на участке OR8 → БД во всех сценариях; БД без перелива, слив опорожняет БД ≤ 5,5 с | {"P1_peak_gauge_bar":2.6851279455942447,"P3_min_abs_bar":0.02,"P3_collapse_peak_gauge_bar":1.9477541467417474,"DVCM_P1_P3":"PASS","BD_gross_L":9.984,"BD_freeboard_mm":79.30591917325356,"drain_screen_s":2.0367898146908128,"mounting_confirmed":false,"opening_comparison":{"cap_case":"cover","profile":"edge_area","temperature_C":55,"hand_delta_bar":0.3380725087910714,"MOC_delta_bar":0.2770455568306329,"difference_pct":22.027767800566565}} | {"P1_peak_gauge_bar":4.65,"P3_min_abs_bar":0.3,"P3_or_collapse_peak_gauge_bar":4.65,"BD_gross_L":15,"BD_freeboard_mm_min":0,"BD_clearance_mm_min":300,"drain_max_s":5.5,"opening_difference_pct_max":30} | FAIL |
| P2: X150 ≥ 120 бар на всём цикле (крышка и бюджет); RMS с пилотом ≤ 30,0 кВт | {"X150_min_bar":[130.82757577553807,131.36900274912472],"RMS_with_pilot_kW":[29.924817046404016,29.84517782354686]} | {"X150_min_bar":120,"RMS_with_pilot_kW":30.0} | PASS |
| G-PFACE, G-DOSE, G-CYCLE PASS на обоих params; цикл ≤ 5,98 с; бюджет cap_dead ≥ 5,5 л | {"cycle_s":[5.945000000000744,5.979750000000806],"cap_dead_budget_L":5.89,"cover_gates":{"G-PFACE":"PASS","G-DOSE":"PASS","G-CYCLE":"PASS"},"budget_gates":{"G-PFACE":"PASS","G-DOSE":"PASS","G-CYCLE":"PASS"}} | {"cycle_s":5.98,"cap_dead_budget_L_min":5.5,"gate_status":"PASS"} | PASS |
| ведомость построчно, прирост ≤ 10 кг; check_circuit 0 дефектов, мутации пойманы; test_interlocks зелёный; checks PASS на выпуске и FAIL на мутациях | {"added_mass_kg":35.85990014506194,"check_circuit_t29c_defects":0,"test_interlocks_t29c_passed":229,"diagnostic_mutations_rejected":3,"release_scope_tested":false} | {"added_mass_kg":10,"check_circuit_defects":0,"diagnostic_mutations_rejected":3,"release_scope_tested":true} | FAIL |
| self_check: двойной прогон даёт одинаковые results.json, gates и checks; report.md UTF-8 без «?» и U+FFFD | {"identical_json_files":6,"report_utf8":true,"forbidden_codepoints":0} | {"identical_json_files":6,"report_utf8":true,"forbidden_codepoints":0} | PASS |
