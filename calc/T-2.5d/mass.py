"""Reconcile the station ledger and bound the unmeasured liquid inventory."""

from math import fsum, pi, prod

from cycle import ROOT, WORK, read, read_json, write, write_json


def calculate(sources):
    base = read_json(ROOT / "calc/T-2.9h/results.json")["analysis"]["mass"]["a_std"]
    budget = read(ROOT / "design/mass_budget.a20.yaml")
    design = sources["round_2"]
    spec, cp, plate = design["mass"], design["circulation"], design["water_plate"]
    rows = {name: dict(baseline_kg=mass_kg, screen_kg=mass_kg, basis=basis)
            for name, (mass_kg, basis) in base["station_rows"].items()}
    rows["Электродвигатель"].update(screen_kg=sources["motor"]["esq"]["mass_kg"], basis="Элком IM2001 B35")
    rows["Насосы главного контура"].update(screen_kg=design["through_drive"]["base_pump_DR_kg"],
        basis="Huade A4VSO180 DR, масса базовой серии. Дельта LR2G/K01 открыта.")
    rows["Колокол, муфта"].update(screen_kg=spec["coupling_mass_screen_kg"],
        basis="Сохранена квота T-2.9h. LS456 + HRC180 и переходник подлежат увязке и взвешиванию.")
    rows["Пилот и охлаждение"].update(screen_kg=fsum((cp["pump_mass_proxy_kg"], cp["motor_kg"],
           sources["mass"]["pilot_accumulator_sample_kg"])),
        basis="17 кг GP4K112 по аналогу + 16 кг АИР80В4 + 25,5 кг NXQ-A-6.3. "
              "Тандем, его адаптер, муфта CP и блок AX открыты.")
    cooler_proxy_kg = plate["dry_mass_proxy_end_kg"] + plate["plates"] * plate["dry_mass_proxy_per_plate_kg"]
    rows["Охладитель"].update(screen_kg=cooler_proxy_kg,
                             basis="Baode DOC30/70, сухая масса по техническому аналогу HBE, не паспорт Baode.")
    rows["Фильтр основного слива"] = dict(baseline_kg=0, screen_kg=2.7,
        basis="RFA-160, каталог. Старый зачёт в смете T-2.9h не выделен, без вычитания.")
    water_fittings = design["water_fittings"]
    rows["Водяной фильтр и расходомер"] = dict(baseline_kg=0,
        screen_kg=water_fittings["strainer"]["mass_kg"] + water_fittings["flowmeter"]["mass_kg"],
        basis="5,9 кг ФСФ + 1,2 кг Питерфлоу. Остальная арматура и водяные линии открыты.")
    rows["Приоритет"] = dict(baseline_kg=0, screen_kg=spec["priority_quota_kg"],
        basis="Квота T-2.10. Один 2FRM16 весит 7,4 кг. DN25, крышка и блок потребуют массы сверх остатка квоты.")
    rows["Почечный фильтр"] = dict(baseline_kg=0, screen_kg=sources["filter"]["mass_kg"],
        basis="1,7 кг RFA-100, запас по исходному кандидату. Масса узла с элементом Ayater открыта.")
    tube = spec["kidney_new_tube"]
    OD_mm = tube["OD_mm"]
    ID_mm = OD_mm - 2 * tube["wall_mm"]
    tube_m = tube["total_length_m"]
    tube_oil_L = pi * ID_mm**2 / 4 * tube_m / 1000
    tube_steel_kg = pi * (OD_mm**2 - ID_mm**2) / 4 * tube_m / 1e6 * 7850
    rows["Новые трубы FK"] = dict(baseline_kg=0, screen_kg=tube_steel_kg,
        basis="12-мм проход в 16×2. Проектная длина 1,2 м, сталь 7850 кг/м³. Арматура открыта.")
    for row in rows.values():
        row["delta_kg"] = row["screen_kg"] - row["baseline_kg"]
    reference_kg = fsum(row["baseline_kg"] for row in rows.values())
    assert abs(reference_kg - base["station_kg"]) < 1e-8
    screen_kg = fsum(row["screen_kg"] for row in rows.values())
    limit_kg = budget["nodes"]["station"]["budget_kg"]
    oil_limit_kg = budget["nodes"]["oil"]["budget_kg"]
    oil_ref_kg = base["oil_kg"]
    oil_density_kg_L = 0.87
    oil_screen_kg = oil_ref_kg + oil_density_kg_L * tube_oil_L
    oil_remaining_L = (oil_limit_kg - oil_screen_kg) / oil_density_kg_L
    shell_bound_L = prod(plate["envelope_mm"]) / 1e6
    water_envelope_kg = shell_bound_L * 0.996
    # The shell holds both fluids. This envelope alone cannot be allocated to oil and water independently.
    legacy_hx_proxy_L = spec["old_cooler_volume_reference_L"]
    return dict(
        rows=rows, station_reference_kg=reference_kg, station_dry_screen_kg=screen_kg,
        station_kg=None, station_limit_kg=limit_kg, station_dry_delta_kg=screen_kg-reference_kg,
        mass_to_allow_for_water_and_open_items_kg=limit_kg-screen_kg,
        shell_outer_envelope_L=shell_bound_L, shell_water_only_envelope_kg=water_envelope_kg,
        station_dry_plus_water_envelope_kg=screen_kg + water_envelope_kg,
        water_shell_alternative_dry_screen_kg=screen_kg - cooler_proxy_kg + design["water"]["dry_kg"]
                                             + 21.8 - cp["pump_mass_proxy_kg"],
        cooler_with_water_kg=None, oil_kg=None, oil_limit_kg=oil_limit_kg, oil_reference_kg=oil_ref_kg,
        oil_rows_kg=base["oil_rows"], oil_after_new_straight_tubes_kg=oil_screen_kg,
        oil_new_straight_tubes_L=tube_oil_L, oil_remaining_net_volume_L=oil_remaining_L,
        oil_new_net_increment_without_cooler_L=None,
        oil_new_net_increment_eq="Vтруб_FK + Vкорп_FK + VFT/BAL/фитингов + VHXW − Vснятых_ветвей",
        oil_old_hx_proxy_L=legacy_hx_proxy_L,
        oil_new_hx_max_if_old_hx_proxy_is_in_baseline_L=legacy_hx_proxy_L + oil_remaining_L,
        oil_total_ceiling_if_no_credit_and_shell_full_of_oil_kg=oil_screen_kg + shell_bound_L * oil_density_kg_L,
        machine_dry_station_screen_kg=base["machine_kg"] - reference_kg + screen_kg
                                      + design["motor"]["starter_kg"],
        machine_at_frame_budget_dry_station_screen_kg=base["machine_at_frame_budget_kg"] - reference_kg + screen_kg
                                                      + design["motor"]["starter_kg"],
        reference_BP500_kg=base["bp500_kg"]["machine"], electrical_starter_kg=design["motor"]["starter_kg"],
        general_reserve_kg=budget["general_reserve_kg"],
        prefill_kg_ledger="12,3 кг Bell относится к главному ГЦ по D-GK-58; наполнительный сосуд 66,32 кг в станции.")


def estimate(sources):
    old = read_json(ROOT / "calc/T-2.9h/results.json")["analysis"]["cost"]
    motor = sources["motor"]
    old_RUB, new_RUB = motor["reference"]["price_RUB"], motor["esq"]["price_RUB"]
    delta_RUB = round(new_RUB - old_RUB, 2)
    top_RUB = old["machinery_upper_A_RUB"]
    bp500_RUB = old["used_BP500_RUB"]
    starter_RUB = sources["round_2"]["motor"]["starter_RUB"]
    motor_top_RUB = round(top_RUB + delta_RUB, 2)
    subtotal_RUB = round(motor_top_RUB + starter_RUB, 2)
    return dict(
        basis="D-GK-54/58 и RFQ п. 10. УПП добавлен в электрику без зачёта старой аппаратуры.",
        reference_machine_top_RUB=top_RUB, used_BP500_RUB=bp500_RUB,
        motor_Aikon_RUB=old_RUB, motor_ESQ_B35_RUB=new_RUB, motor_delta_RUB=delta_RUB,
        motor_B3_delta_RUB=97499 - old_RUB, motor_B3_reference="T-1.9c RFQ п. 10, Росполюс",
        starter_electrical_RUB=starter_RUB, station_cost_delta_RUB=None, machine_cost_max_RUB=None,
        water_fittings_reference_prices_RUB={name: row.get("price_RUB", row.get("price_list_RUB"))
            for name, row in sources["round_2"]["water_fittings"].items() if isinstance(row, dict)},
        machine_top_after_motor_only_RUB=motor_top_RUB,
        machine_top_after_priced_changes_RUB=subtotal_RUB,
        room_to_used_BP500_after_priced_changes_RUB=round(bp500_RUB-subtotal_RUB, 2),
        unpriced=["Приоритет DN25 + 2FRM16 и крышка", "Пилотный тандем/адаптер K01 и увязка муфт",
                  "HXW, CP, водяная арматура", "Фильтрация, расходомеры, байпас и трубопроводы"])


if __name__ == "__main__":
    sources = read(WORK / "sources.yaml")
    write_json(WORK / "mass.result.json", calculate(sources))
    write(WORK / "estimate.yaml", estimate(sources))
