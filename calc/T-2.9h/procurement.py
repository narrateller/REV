"""Generate the purchased lists from catalog references and screen prices."""

from copy import deepcopy
from statistics import mean

from prepare import HERE, ROOT, load, params, write


SOURCES = load(HERE / "sources.yaml")
A10 = SOURCES["catalogue"]["huade_140"]["url"]
LC = SOURCES["catalogue"]["lc_lfa"]["url"]
HU = "https://thmhuade.com/wp-content/uploads/2020/07/LC-LFA-Pressure-function.pdf"
BELL = SOURCES["catalogue"]["bell"]["url"]
CYL = SOURCES["catalogue"]["press_cylinders"]["url"]
GIDRO = SOURCES["catalogue"]["gidrotema"]["url"]
SEALS = SOURCES["catalogue"]["seal"]["url"]


def sample(manufacturer, country, series, url, **details):
    return dict(manufacturer=manufacturer, country=country, series=series, url=url, **details)


def item(id, function, kind, minimum, target, samples=(), *, makers=None, quantity=1, **dimensions):
    row = dict(id=id, function=function, kind=kind, quantity=quantity, min_params=minimum,
               target_params=target, **dimensions)
    if makers is None:
        row.update(category="purchased", samples=list(samples))
    else:
        row.update(category="custom_order", makers=list(makers))
    return row


def motor(kW):
    frame = "225S" if kW == 37 else "200L"
    rpm = 1480 if kW == 37 else 1475
    samples = [sample("Aikon", "CN", f"YE3-{frame}-4", SOURCES["catalogue"]["motor_iec"]["url"],
                      supplier="ДН.ру", frame_IEC=frame)]
    if kW == 37:
        samples.append(sample("ESQ", "CN", "5АИ200М4", SOURCES["catalogue"]["motor_37_alt"]["url"],
                              frame_IEC="200M", params_confirmed=False))
    return item(f"M{kW}", "Мотор главного контура, 4 полюса, S1", "motor",
                {"power_kW":kW}, {"power_kW":kW,"shaft_rpm":rpm}, samples, frame_IEC=frame)


def logic(id, label, size, flow, pressure, *, quantity=1, series="DB/DBW"):
    return item(id, label, "valve_iso7368", {"pressure_bar":pressure,"flow_L_min":flow},
                {"pressure_bar":350,"flow_L_min":flow}, [
                    sample("Hengli", "CN", f"L-LC{size} + L-LFA{size} {series}", LC, size_DN=size),
                    sample("Beijing Huade","CN",f"LC{size}/LFA{size} {series}", HU, size_DN=size),
                ], quantity=quantity, size_DN=size)


def listing(variant):
    a = variant.startswith("a")
    geo = params(variant, 90)["physical_main_cylinder"]
    if a:
        makers = (
            dict(manufacturer="Hengli", country="CN", url=CYL, params_confirmed=False, function_match=False,
                 series="Press Cylinder / Master Cylinder with booster"),
            dict(manufacturer="Zhejiang SSJ Transmission Technology", country="CN",
                 url=SOURCES["round_2"]["press_multistage"]["url"], params_confirmed=False, function_match=False,
                 series="Double Acting Multi Stage Hydraulic Cylinder for Press"),
        )
    else:
        makers = (
            dict(manufacturer="Hengli", country="CN", url=CYL, params_confirmed=True,
                 series="Press Cylinder / Mobile Workbench Cylinder"),
            dict(manufacturer="XSL Hydraulics", country="CN", url=SOURCES["round_2"]["press_b_xsl"]["url"],
                 params_confirmed=True, series="Double Acting Hydraulic Press Cylinder"),
            dict(manufacturer="ГидроТема", country="RU", url=GIDRO, params_confirmed=False,
                 function_match=False, series="Заказной ГЦ Ø201–300"),
        )
    cylinder = item("CYM", "Главный ГЦ с ходом 396 мм" + (" и встроенным быстрым ходом" if a else ""),
                    "cylinder", {"force_N":1_520_000, "proof_pressure_bar":315},
                    {"force_N":1_520_000, "stroke_mm":396, "proof_pressure_bar":315}, makers=makers, **geo)
    if a:
        cylinder["qualification"] = ("Hengli публикует прессовый ГЦ с усилителем, Zhejiang SSJ — "
                                     "телескопический многополостной прессовый ГЦ. Неподвижная быстрая ступень "
                                     "и практика в нужной геометрии не подтверждены.")
        cylinder["replacement"] = ("Hengli Mobile Workbench Cylinder или XSL Double Acting Press Cylinder 280/200 "
                                   "по ТЗ B как замена функции. Эквивалентность цикла открыта.")
    else:
        cylinder["qualification"] = ("Ход 396 мм внутри заказного ряда Hengli и XSL. "
                                     "Производитель должен подтвердить полый шток и монтажный интерфейс.")
        cylinder["rod_stock"] = dict(standard="ГОСТ 8732", OD_mm=219, wall_mm=30, operating_rod_mm=200)

    bell = item("MF", "Подача масла из TF и свободный слив из поршневой полости" if a else
                "Большой слив из поршневой полости в бак при возврате, обратная подпитка",
                "other", {"pressure_bar":315, "flow_L_min":1490 if a else 1590},
                {"pressure_bar":400,"flow_L_min":1600,"size_DN":100}, [
                    sample("Bell Fluidtechnics", "IN", "SVF-100 с кольцом на 400 бар", BELL,
                           params_confirmed=False),
                    sample("Shandong Taifeng", "CN", "STF-H100NX", SOURCES["round_2"]["taifeng_stf"]["url"],
                           rated_pressure_bar=350, rated_flow_L_min=1600, size_DN=100),
                ], size_DN=100)
    bell["qualification"] = ("Каталожный DN100, посадка изготовителя. Для замены Bell на STF проверить кривую "
                             "на сливе, массу и пилотную ветвь X ≤ 80 бар.")
    priority_sources = SOURCES["priority"]
    priority = item("PC", "Приоритет питания подъёма башмака, избыточный поток к ГЦ и шиберу", "other",
                    {"priority_L_min":155.45, "inlet_L_min":261 if a else 548, "pressure_bar":315},
                    {"priority_L_min":160, "inlet_L_min":265 if a else 550, "pressure_bar":350}, [
                        sample(row["manufacturer"], "CN", row["series"], row["url"], function_match=False)
                        for row in (priority_sources["hengli_40lb"], priority_sources["keta_lfrea"])
                    ])
    priority["qualification"] = ("Hengli 150 л/мин общего, 280 бар. Keta 240/95 л/мин, 210 бар на "
                                 "приоритетном выходе. Подтверждённой Δp(Q) для требуемой точки нет.")
    priority["replacement"] = ("Подходящий картридж РФ/ШОС не найден. Sun FRFA — ориентир 480/200 л/мин, "
                               "вход B превышает 480 л/мин. Сравнение без приоритета приведено для A.")
    priority["reserve_ge_NG25"] = True

    distributor = item("DV", "Направление напора к ГЦ, башмаку и шиберу", "valve_iso4401",
                       {"pressure_bar":315, "flow_L_min":265 if a else 550},
                       {"pressure_bar":350, "flow_L_min":265 if a else 550}, [
                           sample("Beijing Huade","CN","4WEH25 J, внешний пилот",
                                  "https://thmhuade.com/wp-content/uploads/2020/07/4WEH-101625-Directional-valves-electro-hydraulically-operated.pdf#page=14",
                                  size_NG=25),
                           sample("Taifeng","CN","4WEH25",
                                  "https://en.taifenghydraulic.com/products_details/39.html", size_NG=25,
                                  params_confirmed=False),
                       ], size_NG=25, mounting_code="4401-08-08-0-05", quantity=4)
    distributor["qualification"] = "Полный расход B относится к низкому давлению, проверить диаграмму для конкретного золотника и слива."

    pilot = item("PX", "Пилот X150, секция 1,6 см³/об, независимая разгрузка", "pump",
                 {"displacement_cm3_rev":1.6,"pressure_bar":150},
                 {"displacement_cm3_rev":1.6,"pressure_bar":160},
                 [sample("Poocca","CN","GP1K1.6",SOURCES["catalogue"]["pilot"]["url"])])
    pilot_b = item("PXA", "Пилот X150, вторая секция; PLP10 исключён из новой ведомости", "pump",
                   {"displacement_cm3_rev":3.34,"pressure_bar":150},
                   {"displacement_cm3_rev":3.34,"pressure_bar":160},
                   [sample("Poocca","CN","GP1K3.2",SOURCES["catalogue"]["pilot"]["url"],
                           function_match=False)])
    pilot_b["replacement"] = ("GP1K3.2 на 4,2% меньше унаследованного объёма; GP1K3.5 на 4,8% больше. "
                              "Оба из ряда, перед назначением проверить запас X150 и обороты. "
                              "Два насоса показаны по секциям, общий привод не подтверждён.")
    cooler = item("HX", "Отвод тепла от масла на циркуляционной ветви", "other",
                  {"heat_kW":17.02,"oil_flow_L_min":60}, {"heat_kW":20.43,"oil_flow_L_min":60},
                  [sample("ORCAER", "CN", "AH2431-CA-450L", SOURCES["catalogue"]["cooler"]["url"],
                          function_match=False)])
    pilot_b["scope"] = "Перенос в карточку станции, масса и мощность общие для A и B."
    cooler["scope"] = pilot_b["scope"]
    cooler["replacement"] = ("Крупный AH2431 либо водомасляный теплообменник. У AH1470T-CA опубликовано "
                             "12,5 кВт; для замены требуется кривая при 60 л/мин и заданном ΔT.")

    main_seal = item("PS280", "Двустороннее уплотнение поршня главного ГЦ", "seal",
                     {"bore_mm":280,"pressure_bar":315}, {"bore_mm":280,"pressure_bar":350}, [
                         sample("TYS","CN","SPGW-280",SEALS,params_confirmed=False)], bore_mm=280)
    rs_url = "https://satelit-nikis.bg/en/product/35061/hydraulic-piston-and-rod-seal-un-200x220x15-pu93-kvk-china.html"
    seal_od_mm = 220
    rod_seal = item("RS", "Манжета штока с опорным кольцом", "seal",
                    {"rod_mm":geo["rod_mm"],"pressure_bar":315}, {"rod_mm":geo["rod_mm"],"pressure_bar":320},
                    [sample("KVK","CN",f"UN {geo['rod_mm']}×{seal_od_mm}×15 PU93",rs_url,
                            params_confirmed=False)], rod_mm=geo["rod_mm"])
    relief = logic("RV", "Главный, поршневой и штоковый предохранительные клапаны", 25, 265, 315, quantity=3)
    decomp = logic("MD", "Ступень предразгрузки поршневой полости через калиброванную шайбу",40,650,315)
    regen = logic("R", "Коммутация регенерации и отдельного слива", 25, 265, 315, quantity=2 if a else 1, series="D/H")
    regen["samples"][0]["url"] = "https://www.henglihydraulics.com/upload/file/productFile/en/L-LC%3BL-LFA_Directional_EN.pdf"
    regen["samples"][1]["url"] = "https://www.huade.com.br/wp-content/themes/bombas-hidraulicas/motores-hidraulicos/catalogo/valvulas-elemento-logico/LFA-funcao-direcional.pdf"
    all_items = [cylinder, motor(37), distributor, bell, priority, regen, decomp, relief, pilot, pilot_b, cooler,
                 main_seal, rod_seal]
    if a:
        ah = item("P1", "Регулируемый насос с ограничением мощности", "pump",
                  {"displacement_cm3_rev":180,"pressure_bar":315,"shaft_limit_kW":38},
                  {"displacement_cm3_rev":180,"pressure_bar":350,"shaft_limit_kW":38}, [
                      sample("АксесГидро", "CN", "AH-A4VSO180LR2G/30R-PPB13N00", SOURCES["catalogue"]["ah180"]["url"],
                             supplier="АксесГидро",params_confirmed=False,function_match=False),
                      sample("Xi’an Victory Hydraulic", "CN", "A4VSO180LR2G/30R-PPB13N00", SOURCES["catalogue"]["victory_180"]["url"],
                             params_confirmed=False),
                  ])
        ah["qualification"] = "У АксесГидро указана торговая марка; OEM изделия и кривые на регуляторе не раскрыты."
        all_items.append(ah)
        for size in (110,125):
            all_items.append(item(f"PS{size}", f"Уплотнение поршня полости быстрого хода Ø{size}, взаимно исключающий вариант",
                                  "seal", {"bore_mm":size,"pressure_bar":315}, {"bore_mm":size,"pressure_bar":350},
                                  [sample("TYS","CN",f"SPGW-{size}", SEALS,params_confirmed=False)], bore_mm=size))
        all_items.append(item("RS70", "Уплотнение неподвижного штока быстрой полости", "seal",
                              {"rod_mm":70,"pressure_bar":315}, {"rod_mm":70,"pressure_bar":400},
                              [sample("XHH","CN","Rod U-Cup, проверить канавку Ø70",
                                      "https://www.xhhseals.com/en/rod-seals/22-rod-u-cup-seal.html",
                                      params_confirmed=False)], rod_mm=70))
    else:
        hp = item("P1", "ВД регулируемый с ограничителем суммарной мощности и проходным приводом", "pump",
                  {"displacement_cm3_rev":140,"continuous_pressure_bar":268,"peak_pressure_bar":315},
                  {"displacement_cm3_rev":140,"continuous_pressure_bar":280,"peak_pressure_bar":350},
                  [sample("Beijing Huade", "CN", "HD-A10VSO140 DFLR/31, выход K17 или KB7", A10,
                          params_confirmed=False),
                   sample("Guangdong Sheungchak", "CN", "A10VSO140 DFLR/31",
                          "https://www.hydraulicsc.com/hydraulic-pump/hydraulic-piston-pump/a10vso.html",
                          params_confirmed=False)])
        hp["qualification"] = ("280 бар длительно подтверждены. НД требует около 245 Н·м до учёта запасов. "
                               "Предел вала S Huade 1266 Н·м; проходные фланцы K17 / KB7 и муфта с PV2R4 открыты.")
        hp["replacement"] = ("HD-A10VSO140 DFLR/31 K17 либо KB7 с проверкой сопряжения и опоры PV2R4. "
                             "Для регулятора нужна подтверждённая уставка с учётом момента НД.")
        lp = item("P2", "НД пластинчатый, подвод, выталкивание и возврат", "pump",
                  {"displacement_cm3_rev":237,"pressure_bar":60},
                  {"displacement_cm3_rev":237,"pressure_bar":175}, [
                      sample("Poocca","CN","PV2R4-237-F-RAA-30",SOURCES["catalogue"]["vane_237"]["url"]),
                      sample("Ningbo Saiyi","CN","PV2R4-237",SOURCES["catalogue"]["vane_237_alt"]["url"]),
                  ])
        check = logic("CK_LP", "Отсечка обратного потока из ВД к пластинчатому насосу", 32, 351, 315, series="D/H")
        check["samples"][0]["url"] = regen["samples"][0]["url"]
        check["samples"][1]["url"] = regen["samples"][1]["url"]
        all_items.extend((hp, lp, logic("UL", "Сброс всего расхода НД в бак при отключении секции", 32, 351, 175),
                          check, motor(30)))
        all_items[-1]["qualification"] = "Альтернатива 37 кВт для отдельной строки сравнения, мощность цикла открыта."
    return dict(node=f"T-2.9h {variant}, главный контур", accessed_on=SOURCES["accessed_on"],
                replacement_priority="Функция приоритета сохранена в расчётной чувствительности, квалификация PC открыта.",
                items=all_items)


def price(masses):
    old = load(ROOT / "calc/T-1.9e/estimate.yaml")
    f = load(ROOT / "calc/T-1.9f/estimate.yaml")
    bought = {row["position"]:row["total_RUB"] for row in old["purchased"]}
    import json
    frame = json.loads((ROOT / "calc/T-2.4a/results.json").read_text(encoding="utf-8"))["metrics"]
    fx = SOURCES["price"]["fx"]["RUB_USD"]
    # Preliminary purchase difference. No credit for a smaller custom order
    # until machining and production time are quoted for the B cylinder.
    a_top = frame["machine_cost_max_RUB"]
    a_lower = f["cost_range_RUB"][0]
    vane = [300*fx, 600*fx]
    hp = 277200
    unloader = bought["lc40"]
    check_analogue = [value / 2 for value in bought["lc25"]]
    pump_difference = [hp + v + q + ck - bought["pump180"][0]
                       for v,q,ck in zip(vane,unloader,check_analogue,strict=True)]
    rates = old["rates"]
    vessel_delta_kg = (masses["b"]["station_rows"]["Сосуд наполнения"][0] + masses["b"]["station_rows"]["Атмосферный бак"][0]
                       - masses["a_std.125"]["station_rows"]["Сосуд наполнения"][0] - masses["a_std.125"]["station_rows"]["Атмосферный бак"][0])
    steel = (vessel_delta_kg * rates["steel_RUB_kg"]["thin"]
             + (masses["b"]["main_cylinder_kg"] - masses["a_std.125"]["main_cylinder_kg"])
             * rates["steel_RUB_kg"]["alloy"])
    partial_delta = [p + steel for p in pump_difference]
    return dict(known_delta_B_minus_A_RUB=partial_delta,
                machinery_upper_A_RUB=a_top, machinery_upper_B_partial_RUB=a_top+max(partial_delta),
                A_lower_RUB=a_lower, baseline_top_RUB=frame["machine_cost_max_RUB"],
                full_sheet_risk_base_RUB=frame["machine_cost_full_sheet_risk_RUB"],
                used_BP500_RUB=6_580_000, vane_market_FOB_RUB=vane, hp_analogue_RUB=hp,
                unloader_market_analogue_RUB=unloader, check_market_analogue_RUB=check_analogue, steel_delta_RUB=steel,
                known_delta_A_minus_B_mid_RUB=-mean(partial_delta),
                motor30_purchase_saving_RUB=old["drive_comparison"]["same_date_same_series_delta_RUB"],
                common_priority_quote_missing=True,
                unpriced=["картридж приоритета, сохранена исходная квота", "промежуточный привод и его опора", "доставка и пошлины НД", "смета цилиндра по заказному ТЗ",
                          "изменение счёта расточки, стендов и арматуры", "охладитель и объём первой закупки масла"])


if __name__ == "__main__":
    a = listing("a_std.125")
    a110 = listing("a_std")
    extra = deepcopy(a110["items"][0])
    extra["id"] = "CYM110"
    extra["qualification"] += " Альтернативное исполнение CYM125, не суммировать."
    a["items"][0]["id"] = "CYM125"
    a["items"].insert(1, extra)
    write(HERE / "purchased.a_std.yaml", a)
    write(HERE / "purchased.b.yaml", listing("b"))

