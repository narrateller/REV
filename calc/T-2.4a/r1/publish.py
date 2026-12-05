"""Produce the UTF-8 T-2.4a STOP handoff from the verified calculation outputs."""

from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CAD = ROOT / "cad/T-2.4a"
FEA = HERE / "fea"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_yaml(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def available_rows(path):
    return read_json(path) if path.is_file() else []


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)+"\n",
                    encoding="utf-8", newline="\n")


def pair(first, second):
    files = [path.read_bytes() for path in (first,second)]
    return dict(files=[path.relative_to(ROOT).as_posix() for path in (first,second)],
                sha256=[sha256(data).hexdigest() for data in files], byte_identical=files[0]==files[1])


def check_archives():
    checked = {}
    for filename in ("frame.FCStd", "skeleton_frame.FCStd"):
        with ZipFile(CAD/filename) as archive:
            if archive.testzip() or "Document.xml" not in archive.namelist():
                raise ValueError(f"Damaged FreeCAD archive {filename}")
        checked[filename] = "PASS"
    return checked


def front_fatigue_note(row):
    washer = min((name for name in row["lines"] if name.startswith("washer")),
                 key=lambda name:row["lines"][name]["FKM_Rm430"])
    line = row["lines"][washer]
    margin = line["FKM_Rm430"]
    if margin >= 1:
        return f"Запас FKM передней плиты под шайбой на сетке {row['mesh_mm']} мм составляет {margin:.3f}."
    return (f"На передней плите у кромки шайбы r{washer.removeprefix('washer_r')} мм FKM {margin:.3f} "
            f"при Rm 430 МПа на сетке {row['mesh_mm']} мм. Требуется снизить расчётную сумму амплитуды "
            f"и поправки на среднее напряжение минимум на {(1-margin)*100:.1f} %. При том же поле и стали "
            f"Kt ≤ {line['kt']*margin:.2f} является необходимым условием при неизменном среднем напряжении. "
            "Следует проверить реальную шайбу и специальную гайку в контактной модели. "
            "Если опора подтверждается при прежней геометрии, изменение массы составит 0 кг.")


def publish_partial(mass, joint, comparison, estimate, rows, geometry, baseline):
    statuses = {gate["id"]:gate["status"] for gate in geometry["gates"]}
    geo_match = geometry["gates"] == baseline["gates"]
    mass_repeat = pair(HERE/"mass_run1.json", HERE/"mass.json")
    groove = joint["groove_trial"]
    class_ratio = comparison["class_ratio_pct"]
    frame_kg, machine_kg = mass["frame_mass_kg"], mass["machine_mass_kg"]
    price_RUB = estimate["machine_upper_priced_scenario_RUB"]
    gates_text = ", ".join(f"{key} {statuses[key]}" for key in ("G-ENV","G-COLL","G-FEED","G-CLEAR"))
    front_rows = [row for row in rows if row["side"] == "front"]
    finest_front = min(front_rows,key=lambda row:row["mesh_mm"],default=None)
    front_mm = finest_front["contact_face_deflection_mm"] if finest_front else None
    front_fatigue = min(line["FKM_Rm430"] for line in finest_front["lines"].values()) if finest_front else None
    front_measurement = f"Передняя {front_mm:.4f} мм / FKM {front_fatigue:.3f}. " if finest_front else ""
    computed_front = (f" Передняя плита {front_mm:.4f} мм на сетке {finest_front['mesh_mm']} мм. "
                      + front_fatigue_note(finest_front)) if finest_front else ""
    rear_rows = [row for row in rows if row["side"] == "rear"]
    finest_rear = min(rear_rows,key=lambda row:row["mesh_mm"],default=None)
    computed_rear = (f" При сетке {finest_rear['mesh_mm']} мм прогиб задней плиты по бурту {finest_rear['patch_deflection_mm']:.4f} мм, "
                     f"статика {finest_rear['static_factor']:.3f}, FKM {min(line['FKM_Rm450'] for line in finest_rear['lines'].values()):.3f} "
                     f"при Rm 450 МПа и {min(line['FKM_Rm430'] for line in finest_rear['lines'].values()):.3f} при 430 МПа.") if finest_rear else ""
    series_note = ("Первый прогон 8/6/5 выполнен на обеих плитах. Контактный расчёт реверса открыт."
                   if len(rows)==6 else "Полная серия 8/6/5 и контактный расчёт реверса открыты.")
    mesh_table = "\n".join(
        f"| {'Передняя' if row['side']=='front' else 'Задняя'} | {row['mesh_mm']} | "
        f"{row['contact_face_deflection_mm' if row['side']=='front' else 'patch_deflection_mm']:.5f} | "
        f"{row['static_factor']:.3f} | {min(line['FKM_Rm430'] for line in row['lines'].values()):.3f} |"
        for row in rows)
    reference = {(row["side"],row["mesh_mm"]):row for row in rows}
    repeat_matches = {}
    for side in ("front","rear"):
        again = available_rows(FEA/f"native_{side}_run2.json")
        repeat_matches[side] = {str(row["mesh_mm"]):row==reference[side,row["mesh_mm"]]
                                for row in again if (side,row["mesh_mm"]) in reference}
    matched_count = sum(sum(tests.values()) for tests in repeat_matches.values())
    acceptance = {
        "Масса рамы и машины по контрольному CAD":
            dict(value=f"{frame_kg:.2f} / {machine_kg:.2f} кг",limit="≤ 1500 / 4450 кг",
                 **{"pass":frame_kg<=1500 and machine_kg<=4450 and statuses["G-MASS"] in ("PASS","WARN")}),
        "Облегчения и верх сметы против б/у BP500":
            dict(value=f"0 кг, {price_RUB/1e6:.3f} млн ₽ при мерном листе",limit="КЭ и ≤ 6,58 млн ₽",**{"pass":False}),
        "Сравнение с классом":
            dict(value=f"3 аналога, {class_ratio:.2f} %",limit="При >115 % требуется подтверждённое облегчение",**{"pass":False}),
        "КЭ плит и силовой путь":
            dict(value=f"{front_measurement}Статика проточки {groove['static_screen']:.3f}, FKM {groove['FKM_screen']:.3f}. Серия плит {len(rows)}/6",
                 limit="≥ 1,5, ≥ 1,0, прогиб ≤ 0,15 мм",**{"pass":False}),
        "Интерфейсы контрольного скелета":
            dict(value=gates_text,limit="PASS первых трёх, G-CLEAR как T-2.10",
                 **{"pass":geo_match and all(statuses[key]=="PASS" for key in ("G-ENV","G-COLL","G-FEED"))}),
        "Двойной прогон и UTF-8":
            dict(value=f"Масса совпала. КЭ совпало {matched_count}/6",limit="Совпадение массы и КЭ, UTF-8",**{"pass":False}),
    }
    table = "\n".join(f"| {key} | {row['value']} | {row['limit']} | {'PASS' if row['pass'] else 'FAIL'} |"
                      for key,row in acceptance.items())
    result = dict(status="STOP", frame_mass_kg=frame_kg, frame_budget_kg=1500., class_ratio_pct=class_ratio,
        machine_mass_kg=machine_kg, front_deflection_mm=front_mm, static_min=groove["static_screen"],
        fatigue_min=groove["FKM_screen"], front_plate_fatigue=front_fatigue,
        column_fatigue=min(joint["thread_fatigue_screen"],groove["FKM_screen"]),
        column_thread_fatigue=joint["thread_fatigue_screen"], column_groove_fatigue=groove["FKM_screen"],
        nut_bearing_MPa=joint["nut_bearing_MPa"], base_f1_Hz=None,
        base_beam_vertical_screen_Hz=joint["base_vertical_screen"]["beam_vertical_mode_Hz"],
        lightening_confirmed_kg=0., frame_cost_RUB=None, machine_cost_max_RUB=None,
        frame_priced_subtotal_RUB=estimate["frame_priced_subtotal_RUB"],
        machine_upper_priced_scenario_RUB=price_RUB,
        machine_upper_full_sheet_scenario_RUB=estimate["upper_full_sheet_scenario_RUB"], acceptance=acceptance)
    write_json(ROOT/"metrics.json",result)
    write_json(HERE/"results.json",dict(status="STOP", diagnostics=result, plate_rows=rows, joints=joint, gate_statuses=statuses))
    causes = (f"{front_measurement}Запас статики пробной проточки М72 {groove['static_screen']:.3f}. "
              f"До 115 % класса требуется снять {comparison['saving_to_115_pct_kg']:.2f} кг.")
    document = f"""## Итог

**STOP.** {causes}

| Критерий приёмки карточки | Значение | Предел | Итог |
|---|---|---|---|
{table}

## Контрольная модель и расчёт

Выделена рама скелета. В модели сохранены посадки, оси, 14 поз и эквивалентное основание T‑2.10. Масса машины на {(machine_kg/3050-1)*100:.1f} % выше BP500. Габарит 1956 × 1756 × 1790 мм. G‑CLEAR дал прежнее исключение в открытом окне. Деталировка креплений и швов открыта.

По двум каталогам получено 649 и 703 кг/МН для компактных H-станин со столом, против 855 у A2‑0. Третий аналог FCP‑160 участвует как ориентир для четырёх колонн. Две плиты дают {comparison['plate_mass_share_pct']:.1f} % массы рамы. Восемь срезов по T‑1.9f оценены в −35,67 кг и +2,8 тыс. ₽. При этом теряется по 120 мм ширины опоры каждой плиты. Карманы в щеках дают оценку −12,25 кг и +2,8 тыс. ₽ с дополнительной обработкой кромок. Подтверждённое облегчение составляет 0 кг.

Для резьбы M72×4 по VDI-оценке Φ = {joint['phi_axial']:.3f}, ресурс {joint['thread_fatigue_screen']:.3f}, смятие под гайкой {joint['nut_bearing_MPa']:.1f} МПа. Для пробной проточки Ø66,3 с радиусом 2 мм по DIN 76‑1:2016 расчёт по Рорку даёт Kt {groove['kt']:.2f}. При том же дне требуется радиус около {groove['minimum_radius_for_static_mm']:.1f} мм и осевая длина переходов {groove['minimum_radius_arc_length_axial_mm']:.1f} мм. Разность масс по огибающей восьми концов {groove['equivalent_delta_kg_for_eight_smooth_reliefs']:.2f} кг. Нужен профиль, совместимый с шайбой 12 мм, гайкой 50 мм и длиной 1040 мм.

Задняя плита 200 мм, Rp 265 / Rm 450 МПа. Сертификат на фактическую толщину открыт до RFQ. В расчёте плиты используется пятно пресса 1,737 МН.{computed_rear}{computed_front} {series_note} Балочная оценка двух щёк даёт 20,9 Гц против 24,67 Гц вращения. Частота собранного основания и узлы крепления четырёх рымов требуют деталировки.

| Плита | Местная сетка, мм | Прогиб, мм | Статика | FKM при Rm 430 МПа |
|---|---|---|---|---|
{mesh_table}

## Смета и решение

Верх сметы против б/у BP500 — {price_RUB/1e6:.3f} против 6,58 млн ₽ при мерном листе, {estimate['upper_full_sheet_scenario_RUB']/1e6:.3f} млн ₽ при покупке целого листа. Оценённые позиции рамы {estimate['frame_priced_subtotal_RUB']/1e3:.1f} тыс. ₽, изменение к T‑1.9f {estimate['priced_delta_RUB']/1e3:+.1f} тыс. ₽. Открыты фактические цены сертифицированного отреза, спецгаек, рымов и анкеров.

Для продолжения требуется согласовать с ГК профиль перехода М72 и расчёт удержания камеры. Применение облегчений зависит от сохранения опор и подтверждения силового пути. Источники указаны в `calc/T-2.4a/sources.yaml`.
"""
    (ROOT/"report.md").write_text(document,encoding="utf-8",newline="\n")
    diagnostics = check_text_outputs()
    write_json(ROOT/"self_check.json",dict(status="STOP", geometry_gate_report="gates.t24a.geom.json",
        baseline_gate_report="gates.t24a.baseline.json", gate_statuses=statuses, gate_records_match=geo_match,
        freecad_version=geometry["freecad_version"], criteria_version=geometry["criteria_version"],
        expected_G_CLEAR_failure="Открытое сечение окна, КД п. 19",
        mass_repeat=mass_repeat, joint_repeat=pair(FEA/"joints.json", FEA/"joints_run2.json"),
        CAD_zip_check=check_archives(), plate_rows_complete=len(rows),
        FEA_repeat_complete=False, FEA_repeat_completed_matches=repeat_matches,
        encoding="UTF-8", double_question_marks_by_file=diagnostics,
        solver_attempts=["CCX с криволинейными рёбрами: отрицательный якобиан", 
                         "CCX с предобусловливанием Холецкого: реакция 571102,9 Н при нагрузке 572000 Н"]))


def check_text_outputs():
    report = ROOT/"report.md"
    text_paths = [report, ROOT/"metrics.json", *sorted(HERE.rglob("*.json")),
                  *sorted(HERE.rglob("*.yaml")), *sorted(CAD.glob("*.yaml")),
                  *sorted(ROOT.glob("gates.t24a.*.json"))]
    defects = {path.relative_to(ROOT).as_posix():path.read_text(encoding="utf-8").count(chr(63)*2)
               for path in text_paths}
    if any(defects.values()):
        raise ValueError(f"Encoding verification failed: {defects}")
    first_section = report.read_text(encoding="utf-8").split("\n## ",maxsplit=1)[0].splitlines()
    if first_section[0] != "## Итог" or len(first_section) > 12:
        raise ValueError("Report first section exceeds 12 lines or has the wrong heading")
    return defects


def select_plates(rows):
    data = {}
    for location, Rm_MPa in (("front",430), ("rear",450)):
        series = sorted((row for row in rows if row["side"] == location), key=lambda r:-r["mesh_mm"])
        if [row["mesh_mm"] for row in series] != [8,6,5]:
            raise ValueError(f"Unfinished {location} mesh series")
        finest = series[-1]
        governing = min(finest["lines"], key=lambda name:finest["lines"][name][f"FKM_Rm{Rm_MPa}"])
        displacement_key = "contact_face_deflection_mm" if location=="front" else "patch_deflection_mm"
        data[location] = dict(Rm_MPa=Rm_MPa, governing_fatigue_line=governing,
            FKM=finest["lines"][governing][f"FKM_Rm{Rm_MPa}"],
            sensitivity_Rm430=min(line["FKM_Rm430"] for line in finest["lines"].values()),
            washer_FKM=min(line[f"FKM_Rm{Rm_MPa}"] for name,line in finest["lines"].items() if name.startswith("washer")),
            column_bore_FKM=finest["lines"]["column_bore"][f"FKM_Rm{Rm_MPa}"],
            static_factor=finest["static_factor"], governing_static_line=max(finest["lines"],
                key=lambda name:finest["lines"][name]["Pm_plus_Pb_MPa"]),
            checked_deflection_mm=finest[displacement_key], displacement_key=displacement_key, finest=finest,
            convergence={key:dict(values=[row[key] for row in series],
                                 delta_6_to_5_pct=100*(series[-1][key]/series[-2][key]-1))
                         for key in ("patch_deflection_mm","contact_face_deflection_mm","static_factor")})
    return data


def main():
    mass = read_json(HERE/"mass.json")
    joint = read_json(FEA/"joints.json")
    comparison = read_yaml(HERE/"class_compare.yaml")
    estimate = read_yaml(HERE/"estimate.yaml")
    sources = read_yaml(HERE/"sources.yaml")
    front_runs = (FEA/"native_run1.json", FEA/"native_front_run2.json")
    rear_runs = (FEA/"native_rear_run1.json", FEA/"native_rear_run2.json")
    rows = [row for row in available_rows(front_runs[0]) if row["side"]=="front"] + available_rows(rear_runs[0])
    geometry = read_json(ROOT/"gates.t24a.geom.json")
    baseline = read_json(ROOT/"gates.t24a.baseline.json")
    if len(rows) < 6 or any(len(available_rows(paths[1])) != 3 for paths in (front_runs,rear_runs)):
        publish_partial(mass,joint,comparison,estimate,rows,geometry,baseline)
        return
    plate_results = select_plates(rows)
    front, rear = (plate_results[side] for side in ("front","rear"))
    statuses = {row["id"]:row["status"] for row in geometry["gates"]}
    mass_gate_kg = next(row for row in geometry["gates"] if row["id"] == "G-MASS")["value"]
    if abs(mass_gate_kg-mass["machine_mass_kg"]) > 1e-7:
        raise ValueError("CAD mass and G-MASS disagree")
    geom_same = geometry["gates"] == baseline["gates"]
    geometry_pass = geom_same and all(statuses.get(key)=="PASS" for key in ("G-ENV","G-COLL","G-FEED"))
    repeat = dict(FEA_front=pair(*front_runs), FEA_rear=pair(*rear_runs),
                  joints=pair(FEA/"joints.json", FEA/"joints_run2.json"),
                  mass=pair(HERE/"mass_run1.json", HERE/"mass.json"))
    repeat_pass = all(row["byte_identical"] for row in repeat.values())
    groove = joint["groove_trial"]
    fatigue_factor = min(front["FKM"], rear["FKM"], joint["thread_fatigue_screen"], groove["FKM_screen"])
    static_factor = min(front["static_factor"], rear["static_factor"], groove["static_screen"])
    cut = comparison["lightening"]
    mass_kg, machine_kg = mass["frame_mass_kg"], mass["machine_mass_kg"]
    price_RUB, BP500_RUB = estimate["machine_upper_priced_scenario_RUB"], estimate["BP500_used_low_RUB"]
    cuts_kg = cut["confirmed_kg"]
    sleeve_kg = mass["rows"]["frame.sleeves"]["cad_kg"]
    sleeve_relief_ceiling_kg = sleeve_kg*(1-1.5/joint["sleeve_static_screen"])
    statuses_text = ", ".join(f"{key} {statuses[key]}" for key in ("G-ENV","G-COLL","G-FEED","G-CLEAR"))
    labels = ["Масса рамы и машины по контрольному CAD", "Облегчения и верх сметы против б/у BP500",
              "Сравнение с классом", "КЭ плит и силовой путь", "Интерфейсы контрольного скелета",
              "Двойной прогон и UTF-8"]
    acceptance_values = [
        (f"{mass_kg:.2f} / {machine_kg:.2f} кг, G-MASS {statuses['G-MASS']}",
         "≤ 1500 / 4450 кг", mass_kg <= 1500 and machine_kg <= 4450 and statuses["G-MASS"] in ("PASS","WARN")),
        (f"{cuts_kg:.1f} кг, {price_RUB/1e6:.3f} млн ₽ при мерном листе, полный верх открыт",
         f"≤ {BP500_RUB/1e6:.2f} млн ₽, облегчения с КЭ", False),
        (f"3 аналога, {comparison['class_ratio_pct']:.2f} %, подтверждено {cuts_kg:.1f} кг",
         "2–3 аналога, при >115 % требуется подтверждённое облегчение", False),
        (f"передняя {front['checked_deflection_mm']:.4f} мм, статика {static_factor:.3f}, ресурс {fatigue_factor:.3f}",
         "≤ 0,15 мм, ≥ 1,5, ≥ 1,0 и закрытие силового пути", False),
        (statuses_text, "PASS первых трёх, G-CLEAR как T-2.10", geometry_pass),
        ("масса и КЭ совпали, UTF-8" if repeat_pass else "масса или КЭ расходятся", "два идентичных прогона, 0 повреждений текста", repeat_pass),
    ]
    acceptance = {label:dict(value=value,limit=limit,**{"pass":passed})
                  for label,(value,limit,passed) in zip(labels,acceptance_values,strict=True)}
    metrics = dict(status="STOP", frame_mass_kg=mass_kg, frame_budget_kg=1500.,
                   class_ratio_pct=comparison["class_ratio_pct"], front_deflection_mm=front["checked_deflection_mm"],
                   static_min=static_factor, fatigue_min=fatigue_factor, front_plate_fatigue=front["FKM"],
                   column_fatigue=min(joint["thread_fatigue_screen"],groove["FKM_screen"]),
                   column_thread_fatigue=joint["thread_fatigue_screen"], column_groove_fatigue=groove["FKM_screen"],
                   nut_bearing_MPa=joint["nut_bearing_MPa"], base_f1_Hz=joint["base_vertical_screen"]["base_f1_Hz"],
                   base_beam_vertical_screen_Hz=joint["base_vertical_screen"]["beam_vertical_mode_Hz"],
                   lightening_confirmed_kg=cuts_kg, machine_mass_kg=machine_kg,
                   frame_cost_RUB=estimate["frame_cost_RUB"], machine_cost_max_RUB=estimate["machine_cost_max_RUB"],
                   frame_priced_subtotal_RUB=estimate["frame_priced_subtotal_RUB"],
                   machine_upper_priced_scenario_RUB=price_RUB,
                   machine_upper_full_sheet_scenario_RUB=estimate["upper_full_sheet_scenario_RUB"],
                   acceptance=acceptance)
    write_json(ROOT/"metrics.json",metrics)
    write_json(HERE/"results.json",dict(status="STOP", plate_results=plate_results,
               joints=joint, diagnostics=metrics, gate_statuses=statuses,
               sleeve_relief_ceiling_at_Rp265_kg=sleeve_relief_ceiling_kg))
    detail_rows = [f"| {item} | {value} | {limit} | {'PASS' if passed else 'FAIL'} |"
                   for item,(value,limit,passed) in zip(labels,acceptance_values,strict=True)]
    matrix = "\n".join(detail_rows)
    plate_lines = []
    for label,data in (("Передняя",front),("Задняя",rear)):
        conv = data["convergence"][data["displacement_key"]]
        mesh_values = " / ".join(f"{value:.4f}" for value in conv["values"])
        plate_lines.append(f"| {label} | {mesh_values} | {data['static_factor']:.3f} | {data['washer_FKM']:.3f} | {data['column_bore_FKM']:.3f} |")
    tables = "\n".join(plate_lines)
    class_sources = sources["class"]
    if front["checked_deflection_mm"] > .15:
        required_mm = 155*(front["checked_deflection_mm"]/.15)**(1/3)
        added_kg = mass["rows"]["frame.front_plate"]["cad_kg"]*(required_mm/155-1)
        front_remedy = (f"Передняя плита превышает квоту на {front['checked_deflection_mm']-.15:.4f} мм. "
                        f"По зависимости жёсткости от t³ оптимистичная оценка составляет {required_mm:.1f} мм и +{added_kg:.1f} кг. "
                        "Для такой меры потребуется решение по интерфейсу и новый КЭ расчёт.")
    else:
        front_remedy = f"Запас прогиба передней плиты до квоты составляет {.15-front['checked_deflection_mm']:.4f} мм."
    text = f"""## Итог

**STOP.** FKM передней плиты под шайбой {front['washer_FKM']:.3f} при требовании 1,0. Пробная проточка М72 даёт запас статики {groove['static_screen']:.3f} при требовании 1,5. До 115 % класса требуется снять {comparison['saving_to_115_pct_kg']:.2f} кг.

| Критерий приёмки карточки | Значение | Предел | Итог |
|---|---|---|---|
{matrix}

## Масса и технология

Масса машины {machine_kg:.2f} кг, на {(machine_kg/3050-1)*100:.1f} % выше BP500. В ведомости рамы задняя и передняя плиты 499,05 и 491,33 кг, колонны 146,68, втулки 148,04, гайки и шайбы 22,80, основание 176,42, швы 0,89 кг. Остаток бюджета рамы {1500-mass_kg:.2f} кг относится к скелету с эквивалентным основанием. `frame.FCStd` выделяет 28 тел рамы из него. `skeleton_frame.FCStd` служит для контрольных гейтов. Исполнительная деталировка крепежа и сварного основания открыта.

Станины Simplex ID20013 и Power Team SPX20013D весят по верхней оценке 1154 и 1250 кг с рабочим столом. Нормированные значения 649 и 703 кг/МН против 855 у A2‑0. FCP‑160 добавляет ориентир для четырёх колонн с опубликованной массой машины 7 т. Доля двух плит A2‑0 составляет 66,7 %. Отношения толщин к шагу колонн 0,435 и 0,337. Усилие на гладком сечении колонн соответствует номинальным 95,7 МПа. Данные аналогов по толщине и отдельным деталям ограничены. [Simplex, с. 123]({class_sources['simplex_press']['url']}), [Power Team, с. 156]({class_sources['spx_press']['url']}), [FCP‑160]({class_sources['fcp_press']['url']}).

До 115 % среднего двух компактных станин требуется снять {comparison['saving_to_115_pct_kg']:.2f} кг. Восемь диагоналей 80 мм дают −{cut['cut_estimate_kg']:.2f} кг и +{cut['cut_estimate_delta_RUB']/1e3:.1f} тыс. ₽ по T‑1.9f, четыре диагонали на каждой плите в существующем раскрое. Нижние срезы отнимают {cut['lost_support_width_mm']:.0f} мм ширины опирания седла и {cut['lost_rear_support_area_mm2']:.0f} / {cut['lost_front_support_area_mm2']:.0f} мм² площадей под плитами. Влияние срезов на пятно опоры требует отдельной КЭ постановки. Карманы в щеках T‑1.9f дают ещё −12,25 кг и +2,8 тыс. ₽. Две оценки оставляют {comparison['saving_to_115_pct_kg']-cut['cut_estimate_kg']-12.246:.2f} кг до ориентира. Даже по одному сжатию при Rp 265 МПа резерв всех втулок ограничен {sleeve_relief_ceiling_kg:.1f} кг. Такой предел меняет пятно поджатия и обнуляет запас на прочие факторы. Зафиксировано 0 кг подтверждённого облегчения.

## Силовой путь

Четверти плит, C3D10, пятна Ø350–440 и Ø180–265, местные сетки 8/6/5 мм, в объёме до 22 мм. Две плоскости симметрии и односторонние пружины под опорным кольцом Ø82–128 учитывают фаску 2 мм. Линеаризация Pm+Pb по T‑1.9d. FKM при 300 бар, Rz ≤25 мкм, Kt=3 у опоры. Размерный множитель по фактическим толщинам {front['finest']['size_factor']:.3f} / {rear['finest']['size_factor']:.3f}.

| Плита | Прогиб 8/6/5, мм | Статика при 315 бар | FKM под шайбой | FKM у расточки колонны |
|---|---|---|---|---|
{tables}

{front_fatigue_note(front['finest'])}

Прогиб передней плиты взят по нагруженной плоскости, задней — по пятну бурта. Для задней плиты 200 мм принято Rp₀․₂ 265 / Rm 450 МПа, марка TBD до RFQ. При Rm 430 минимум FKM {rear['sensitivity_Rm430']:.3f}. Изменение прогиба 6→5 мм передней / задней {front['convergence'][front['displacement_key']]['delta_6_to_5_pct']:.3f} / {rear['convergence'][rear['displacement_key']]['delta_6_to_5_pct']:.3f} %. {front_remedy} При обратном ходе 193 кН среднее давление опоры буксы {joint['reverse_annular_bearing_MPa']:.2f} МПа. Модель плит включает прессование 1,737 МН. Связанный цикл с реверсом, местная прочность у крепёжных отверстий и усталость самой шайбы требуют деталировки сопряжений. КД п. 1–5 и I02/I03. [Размерный множитель FKM, с. 25–26]({sources['engineering']['size_factor']['url']}).

Колонны M72×4. Φ по осевой податливости {joint['phi_axial']:.3f}, рабочая вилка 0,18–0,35 из T‑1.9, перераспределение 1,15. Остаток зажима {joint['residual_clamp_N']/1e3:.1f} кН, VDI-оценка корня накатанной резьбы {joint['thread_fatigue_screen']:.3f}. Проточка Ø{groove['root_mm']:.1f} по шагу 4 мм даёт Kt {groove['kt']:.2f} и FKM {groove['FKM_screen']:.3f} в осесимметричной оценке. Для того же дна проточки расчётный радиус перехода ≥{groove['minimum_radius_for_static_mm']:.1f} мм по статике. Профиль и доступная длина при гайке 50 мм требуют подтверждения. Среднее смятие гайки {joint['nut_bearing_MPa']:.1f} МПа против 490. Из предварительной оценки зацепления требуется Rp гайки ≥{joint['nut_required_Rp0_2_MPa']:.0f} МПа. Втулка даёт запасы {joint['sleeve_static_screen']:.2f} по сжатию и {joint['sleeve_euler_screen']:.1f} по Эйлеру. [VDI 2230, R9]({sources['engineering']['vdi_fatigue']['url']}), [DIN 76‑1, табл. 1]({sources['engineering']['groove']['url']}).

Балочная КЭ-оценка двух типовых щёк даёт {joint['base_vertical_screen']['bending_MPa']:.1f} МПа при весе 4450 кг и {joint['base_vertical_screen']['beam_vertical_mode_Hz']:.1f} Гц для вертикального изгиба при 24,67 Гц вращения. Частота сварного основания со швами, анкерами и насосом открыта. Две нагруженные ветви при 45° дают по {joint['lifting_screen']['two_leg_tension_N']/1e3:.1f} кН. Для GN 581‑M30‑A каталог даёт WLL группы 4,5 т при несимметрии. При 4,45 т запас группы {joint['lifting_screen']['asymmetry_WLL_margin']:.3f}. Центр тяжести и местная прочность четырёх резьбовых опор требуют проверки. [GN 581, таблицы WLL]({sources['procurement']['lift']['url']}).

## Смета и решение

Верх сметы против б/у BP500 — {price_RUB/1e6:.3f} против {BP500_RUB/1e6:.2f} млн ₽ при отпуске листа в меру, запас {estimate['priced_reserve_RUB']/1e3:.1f} тыс. ₽. При закупке целого листа 200×2000×3000 мм верх сценария {estimate['upper_full_sheet_scenario_RUB']/1e6:.3f} млн ₽.

Оценённые позиции рамы {estimate['frame_priced_subtotal_RUB']/1e3:.1f} тыс. ₽, изменение к T‑1.9f {estimate['priced_delta_RUB']/1e3:+.1f} тыс. ₽. Цена задней заготовки рассчитана по 130 тыс. ₽/т. Открыты сертификат и отрез листа, фактическая цена спецгаек, рымов, анкеров и швов. [Лист 200 мм]({sources['procurement']['plate200']['url']}), [М72 по чертежу]({sources['procurement']['m72']['url']}).

Для продолжения ГК требуется подтвердить профиль перехода М72 с запасом ≥1,5 при прежнем стеке 1040 мм, геометрию удержания камеры в I03 и способ облегчения с сохранением опорных зон. Круговые переходы расчётного радиуса занимают {groove['minimum_radius_arc_length_axial_mm']:.1f} мм по оси при шайбе 12 мм и дают {groove['equivalent_delta_kg_for_eight_smooth_reliefs']:.2f} кг относительно цилиндрической огибающей восьми концов. Это оценка объёма и проверка размещения. Цена перехода открыта до согласования технологии.
"""
    report = ROOT/"report.md"
    report.write_text(text,encoding="utf-8",newline="\n")
    defects = check_text_outputs()
    write_json(ROOT/"self_check.json",dict(status="STOP",repeat=repeat, freecad_version=geometry["freecad_version"],
        criteria_version=geometry["criteria_version"], geometry_gate_report="gates.t24a.geom.json",
        baseline_gate_report="gates.t24a.baseline.json", all_gate_records_match_baseline=geom_same,
        expected_G_CLEAR_failure="Открытое сечение окна, КД п. 19", gate_statuses=statuses,
        checked_encoding="UTF-8", double_question_marks_by_file=defects, CAD_zip_check=check_archives(),
        known_solver_retry="Криволинейные элементы имели отрицательные якобианы. Итерационный CCX дал реакцию 571102,9 Н при нагрузке 572000 Н. Повторные расчёты используют прямолинейный C3D10, односторонние пружины и контроль равновесия 1e-5.",
        commands={"build":"freecadcmd cad/T-2.4a/build.py",
                  "gate_command":"freecadcmd ops/gates/geom_gates.py (REV_GATE_ARGS)",
                  "FEA":"python -B calc/T-2.4a/fea/plates.py --solver direct --side front|rear --out <JSON>",
                  "joint_screen":"python -B calc/T-2.4a/fea/joints.py",
                  "price_and_class":"python -B calc/T-2.4a/compare.py",
                  "report":"python -B calc/T-2.4a/publish.py"},
        skipped_acceptance=["полный CAD креплений и швов", "совместное КЭ основания с анкерами", "расчёт сопряжений под четырьмя рымами"]))


if __name__ == "__main__":
    main()
