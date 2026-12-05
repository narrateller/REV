"""Publish the round-two engineering evidence in UTF-8."""

from hashlib import sha256
import json
from math import hypot
from pathlib import Path
from zipfile import ZipFile

import yaml

from screening import estimate, front_stiffness_gap, lift_screen, lightening_screen


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FEA = HERE/"fea"
CAD = ROOT/"cad/T-2.4a"


def read(path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)+"\n", encoding="utf-8", newline="\n")


def dump_yaml(path, data):
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8", newline="\n")


def cadence(rows):
    return {row["mesh_mm"]: row for row in rows}


def last(rows):
    return rows[min(rows)] if rows else None


def pair(left, right):
    paths = [left, right]
    hashes = [sha256(path.read_bytes()).hexdigest() if path.exists() else None for path in paths]
    return {"files": [p.relative_to(ROOT).as_posix() for p in paths], "sha256": hashes,
            "identical": hashes[0] is not None and hashes[0] == hashes[1]}


def marks(rows_a, rows_b):
    return {str(h): h in rows_a and h in rows_b and rows_a[h] == rows_b[h] for h in (8,6,5)}


def convergence(rows, getter):
    if not {8,6,5} <= rows.keys():
        return None
    return 100*abs(getter(rows[5])-getter(rows[6]))/abs(getter(rows[5]))


def gate_check(mass):
    result = read(ROOT/"gates.t24a.geom.json", {})
    baseline = read(ROOT/"gates.t24a.baseline.json", {})
    body = {row["id"]: row for row in result.get("gates", [])}
    previous = {row["id"]: row for row in baseline.get("gates", [])}
    statuses = {key: item["status"] for key, item in body.items()}
    clear_identical = body.get("G-CLEAR") is not None and body["G-CLEAR"] == previous.get("G-CLEAR")
    new_mass_kg = body.get("G-MASS", {}).get("value")
    mass_matches = new_mass_kg is not None and abs(new_mass_kg-mass["machine_mass_kg"]) < 1e-6
    return dict(statuses=statuses, raw=result, clear_record_identical=clear_identical,
                machine_mass_matches=mass_matches, baseline_statuses={k: v["status"] for k,v in previous.items()})


def check_text():
    paths = [ROOT / f for f in ("report.md", "metrics.json", "self_check.json")]
    paths.extend(ROOT.glob("gates.t24a.*.json"))
    paths.extend(p for folder in (CAD,HERE) for p in folder.rglob("*") if p.is_file()
                 and p.suffix in {".yaml", ".json", ".md", ".py"})
    marks_by_file, invalid = {}, []
    for path in sorted(set(paths)):
        if not path.exists():
            continue
        name = path.relative_to(ROOT).as_posix()
        try:
            string = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            invalid.append(name)
            continue
        count = string.count(chr(63)*2)
        if count:
            marks_by_file[name] = count
    return dict(encoding="UTF-8", invalid=invalid, double_question_marks=marks_by_file)


def avg_fatigue(row, grade=450):
    return min(point[f"FKM_Rm{grade}"] for point in row["lines"].values())


def fmt(value, digits=2):
    return "н/д" if value is None else f"{value:.{digits}f}".replace(".", ",")


def main():
    mass = read(HERE/"mass.json")
    criteria = yaml.safe_load((ROOT/"ops/criteria/design_criteria.yaml").read_text(encoding="utf-8"))["criteria"]
    comparison = yaml.safe_load((HERE/"class_compare.yaml").read_text(encoding="utf-8"))
    purchased = yaml.safe_load((HERE/"purchased.yaml").read_text(encoding="utf-8"))
    cost = estimate(mass, purchased)
    dump_yaml(HERE/"estimate.yaml", cost)
    column = read(FEA/"column_r2.json")
    rear_a = cadence(read(FEA/"rear_r2_a.json", [])+read(FEA/"rear_fine_repeat.json", []))
    rear_b = cadence(read(FEA/"rear_r2_b.json", []))
    rear = last(rear_b)
    reverse = last(cadence(read(FEA/"rear_reverse_r2.json", [])))
    local_seat = read(FEA/"seat_axisym.json", [])
    local_repeat = marks(cadence(local_seat), cadence(read(FEA/"seat_axisym_repeat.json", [])))
    ref_a = cadence(read(FEA/"front_reference_r2_a.json", []))
    ref_b = cadence(read(FEA/"front_reference_r2_b.json", []))
    reference = last(ref_a)
    contact_pairs = []
    for stem in ("front_mortar", "front_r2", "front_node", "front_fast_local", "front_fast"):
        candidate = cadence(read(FEA/f"{stem}_a.json", []))
        if stem == "front_node":
            candidate.update(cadence(read(FEA/"front_node_8_recovered.json", [])))
        contact_pairs.append((candidate, cadence(read(FEA/f"{stem}_b.json", []))))
    contact_a, contact_b = max(contact_pairs, key=lambda candidates: (len(candidates[0]), len(candidates[1])))
    front = last(contact_a)
    modal = read(FEA/"base_r2.json")
    base = last(cadence(modal["analyses"]))
    open_base = last(cadence(read(FEA/"base_without_caps.json", {"analyses": []})["analyses"]))
    fixed_seats = last(cadence(read(FEA/"base_locked_seats.json", {"analyses": []})["analyses"]))
    weld = fixed_seats.get("fatigue_screen") if fixed_seats else None
    refined_weld = last(cadence(read(FEA/"base_weld_toe_fine.json", {"analyses": []})["analyses"])) or last(
        cadence(read(FEA/"base_weld_toe.json", {"analyses": []})["analyses"]))
    weld_toe = refined_weld.get("weld_hot_spot") if refined_weld else None
    light = lightening_screen(modal, mass)
    lift = lift_screen(criteria["C-MASS-01"]["max_kg"])
    corners = read(FEA/"corner_screen.json", [])
    wide_rows = cadence(read(FEA/"front_wide_springs.json", []))
    wide_springs = last(wide_rows)
    gates = gate_check(mass)
    archive = {}
    for filename in ("frame.FCStd", "skeleton_frame.FCStd"):
        with ZipFile(CAD/filename) as fcstd:
            archive[filename] = fcstd.testzip() is None
    mass_check = pair(HERE/"mass_r2_repeat.json", HERE/"mass.json")
    rear_repeat, reference_repeat, contact_repeat = marks(rear_a,rear_b), marks(ref_a,ref_b), marks(contact_a,contact_b)
    column_repeat = pair(FEA/"column_r2.json", FEA/"column_r2_repeat.json")
    matches = sum(rear_repeat.values())+sum(contact_repeat.values())
    local_matches = sum(rear_repeat.values())+sum(local_repeat.values())
    reference_matches = sum(rear_repeat.values())+sum(reference_repeat.values())
    text = check_text()
    encoding_ok = not text["invalid"] and not text["double_question_marks"]
    class_pct = comparison["class_ratio_pct"]
    b1_Hz = base["modes_Hz"][0] if base else None
    f_min = min(column["thread_fatigue_screen"], column["transition"]["FKM_fatigue_factor"])
    rear_fkm = avg_fatigue(rear) if rear else None
    front_fkm = front["fatigue"]["450"]["margin"] if front else None
    coupled_front_mm = front.get("contact_face_deflection_mm") if front else None
    front_mm = coupled_front_mm if coupled_front_mm is not None else (
        wide_springs["contact_face_deflection_mm"] if wide_springs else None)
    front_basis = f"пространственный контакт, {front['mesh_mm']} мм" if coupled_front_mm is not None else "осевые пружины"
    static_screens = [column["thread_static_screen"], column["transition"]["FKM_static_factor"],
                      column["front_thread_engagement"]["nut_static_factor_if_certified"],
                      column["sleeve_static_screen"], lift["plate_thread_static_screen"]]
    static_screens.extend(row["static_factor"] for row in (front,rear,fixed_seats) if row is not None)
    static_min = min(static_screens)
    fatigue_min = min(front_fkm, rear_fkm, f_min) if None not in (front_fkm,rear_fkm) else None
    max_kg = criteria["C-MASS-01"]["max_kg"]
    front_limit = criteria["C-CLR-01"]["max_mm"]*criteria["C-CLR-01"]["deflection_share_max"]
    gap = (front_stiffness_gap(coupled_front_mm,front_limit,wide_springs["contact_face_deflection_mm"],mass)
           if coupled_front_mm is not None and coupled_front_mm > front_limit and wide_springs else None)
    static_limit = criteria["C-STR-01"]["min_safety_factor_yield"]
    series_complete = {8,6,5} <= contact_a.keys()
    fea_ok = (series_complete and coupled_front_mm is not None and coupled_front_mm <= front_limit
              and static_min >= static_limit and fatigue_min is not None and fatigue_min >= 1.
              and base is not None and b1_Hz >= base["frequency_limits_Hz"][1] and weld_toe is not None
              and all(toe["IIW_FAT90_screen"] >= 1.
                      and toe.get("required_FAT36_throat_mm", float("inf")) <= 4. for toe in weld_toe["toes"]))
    fkm_change = convergence(contact_a, lambda row: row["fatigue"]["450"]["margin"])
    front_disp_change = convergence(contact_a, lambda row: row.get("contact_face_deflection_mm", row["patch_deflection_mm"]))
    rear_disp_change = convergence(rear_b, lambda row: row["patch_deflection_mm"])
    wide_disp_change = convergence(wide_rows, lambda row: row["contact_face_deflection_mm"])
    fkm_reduction = (1-avg_fatigue(reference))*100 if reference else None
    necessary_amp_drop = None
    if front_fkm is not None and front_fkm < 1:
        hotspot = front["fatigue"]["450"]
        necessary_amp_drop = hotspot["amp_MPa"]+.0575*hotspot["mean_MPa"]-hotspot["allowed_usage_MPa"]

    accepted = {}

    def item(name, value, limit, passed):
        accepted[name] = {"value": value, "limit": limit, "pass": bool(passed)}

    item("Сравнение с классом", "2 четырёхколонных аналога, отношение масс рам н/д",
         "2–3 аналога или нормированные показатели. При >115 % требуется подтверждённое облегчение",
         class_pct is not None and (class_pct <= 115 or light["confirmed_kg"] > 0))
    item("Масса рамы и машины", f"{fmt(mass['frame_mass_kg'])} / {fmt(mass['machine_mass_kg'])} кг",
         f"≤ 1500 / {max_kg} кг и G-MASS PASS или WARN",
         mass["frame_mass_kg"] <= 1500 and mass["machine_mass_kg"] <= max_kg and gates["machine_mass_matches"]
         and gates["statuses"].get("G-MASS") in ("PASS","WARN"))
    item("КЭ и силовой путь", f"Передняя {fmt(front_mm,5)} мм ({front_basis}), FKM {fmt(front_fkm,3)}. Основание {fmt(b1_Hz)} Гц",
         "Сетки 8/6/5 мм, прогиб ≤ 0,15 мм, статика ≥ 1,5, FKM ≥ 1,0 и f1 ≥ 30,8 или ≤ 18,5 Гц", fea_ok)
    item("Интерфейсы скелета", ", ".join(f"{key} {gates['statuses'].get(key, 'н/д')}" for key in ("G-ENV","G-COLL","G-FEED","G-CLEAR")),
         "PASS первых трёх и G-CLEAR как в T-2.10",
         gates["clear_record_identical"] and all(gates["statuses"].get(k)=="PASS" for k in ("G-ENV","G-COLL","G-FEED")))
    procurement_defects = [row["id"] for row in purchased["items"] if row["status"]=="DEFECT"]
    item("Облегчения, смета и покупные", f"0 кг в резерве, {fmt(cost['machine_cost_max_RUB']/1e6,3)} млн ₽, позиции без образцов {len(procurement_defects)}",
         "КЭ для применённых облегчений, верх ≤ 6,58 млн ₽ и по одному подходящему изделию РФ/ШОС",
         cost["priced_reserve_RUB"] >= 0 and not procurement_defects)
    item("Двойной прогон и UTF-8", f"Масса {'совпала' if mass_check['identical'] else 'повтор открыт'}, базовая серия {reference_matches}/6, локальная {local_matches}/6, полный контакт {matches}/6",
         "Масса и 6/6 КЭ совпали, UTF-8 без двойных знаков вопроса",
         mass_check["identical"] and column_repeat["identical"] and matches==6 and encoding_ok and all(archive.values()))

    status = "DONE" if all(row["pass"] for row in accepted.values()) else "STOP"
    metrics = dict(status=status, frame_mass_kg=mass["frame_mass_kg"], frame_budget_kg=1500,
                   class_ratio_pct=class_pct, class_ratio_lower_bounds_pct=[x["A20_normalized_frame_mass_ratio_lower_bound_pct"] for x in comparison["analogues"]],
                   front_deflection_mm=front_mm, front_deflection_basis=front_basis, front_contact_deflection_mm=coupled_front_mm,
                   front_deflection_excess_mm=gap["excess_mm"] if gap else None,
                   front_reference_deflection_mm=reference["contact_face_deflection_mm"] if reference else None,
                   static_min=static_min, fatigue_min=fatigue_min, column_fatigue=f_min,
                   nut_bearing_MPa=column["nut_bearing_MPa"], base_f1_Hz=b1_Hz,
                   lightening_confirmed_kg=light["confirmed_kg"], machine_mass_kg=mass["machine_mass_kg"],
                   frame_cost_RUB=cost["frame_cost_RUB"], machine_cost_max_RUB=cost["machine_cost_max_RUB"],
                   machine_cost_full_sheet_risk_RUB=cost["risk_full_sheet_machine_upper_RUB"], acceptance=accepted)
    write(ROOT/"metrics.json", metrics)
    seat_shear_N = max(hypot(v[0],v[1]) for v in fixed_seats["foot_reaction_vectors_N"]) if fixed_seats else None
    anchor_shear_screen = 25_400/seat_shear_N if seat_shear_N else None
    write(HERE/"results.json", dict(metrics=metrics, mass=mass["rows"], class_comparison=comparison,
          plates=dict(rear=rear_b, rear_reverse=reverse, front_reference=ref_a, front_contact=contact_a, front_wide_spring_screen=wide_rows,
                      local_axisymmetric_seat=local_seat, front_stiffness_gap=gap,
                      Rm450_front=front_fkm, Rm450_rear=rear_fkm,
                      convergence_6_to_5_pct=dict(front_deflection=front_disp_change, front_FKM=fkm_change, rear_deflection=rear_disp_change)),
          columns_and_joints=column, lift=lift, base=modal, locked_seats=fixed_seats, weld_toe=weld_toe,
          locked_seats_max_horizontal_foot_N=seat_shear_N, anchor_shear_screen=anchor_shear_screen,
          lightening=light, corner_FE_screen=corners,
          price_basis="calc/T-2.4a/estimate.yaml", procurement_defects=procurement_defects))

    report = ["## Итог", "",
        f"**{status}.** Масса машины {fmt(mass['machine_mass_kg'],1)} кг. Верх сметы {fmt(cost['machine_cost_max_RUB']/1e6,3)} против 6,58 млн ₽ за б/у BP500.",
        "", "| Критерий приёмки карточки | Значение | Предел | PASS/FAIL |", "|---|---|---|---|" ]
    report.extend(f"| {name} | {row['value']} | {row['limit']} | {'PASS' if row['pass'] else 'FAIL'} |"
                  for name, row in accepted.items())
    analogues = comparison["analogues"]
    frame = comparison["A20"]
    cost_reserve_kRUB = cost["priced_reserve_RUB"]/1000
    field_status = (f"Пространственная КЭ с шайбой Ø170 × 25, гайкой и μ = 0,15 на сетке {front['mesh_mm']} мм даёт "
                    f"{fmt(coupled_front_mm,5)} мм на кромке окна и {fmt(front['patch_deflection_mm'],5)} мм в пятне нагрузки. "
                    f"Статика {fmt(front['static_factor'],3)}, FKM {fmt(front_fkm,3)} при Rm 450 и {fmt(front['fatigue']['430']['margin'],3)} при 430 МПа. "
                    f"Критическая амплитуда {fmt(front['fatigue']['450']['amp_MPa'],1)} МПа, "
                    f"отношение к амплитуде линеаризации {fmt(front['fatigue']['450'].get('local_to_linearized_amp_ratio'))}.") if contact_a else (
                    "Контактная КЭ шайбы Ø170 × 25 с фаской 2 мм, гайкой и μ = 0,15 к моменту выгрузки не дала проверенной точки. "
                    "Её ресурс и прогиб остаются открыты. Серийная сферическая пара нужного размера и нагрузки не найдена.")
    if gap:
        field_status += (f" Предел превышен на {fmt(gap['excess_mm'],5)} мм у кромки окна в плоскости камеры X = 1586 мм, Z = 650 ± 32,5 мм. "
                         f"Требуется +{fmt(gap['required_stiffness_increase_pct'],1)} % жёсткости. "
                         f"Если всё перемещение масштабируется как 1/t³, оценка составляет {fmt(gap['minimum_bending_only_thickness_screen_mm'],1)} мм и +{fmt(gap['minimum_bending_only_added_kg'],1)} кг, "
                         f"рама {fmt(gap['frame_if_added_kg'],1)} кг. При сохранении контактной добавки оценка возрастает до "
                         f"{fmt(gap['thickness_at_fixed_contact_increment_screen_mm'],1)} мм и +{fmt(gap['added_kg_at_fixed_contact_increment'],1)} кг. "
                         "Решение по толщине и стыку требуется от ГК. Пространственная серия остановлена после нарушения предела.")
    if necessary_amp_drop is not None:
        field_status += f" До FKM 1,0 при неизменном среднем напряжении нужно уменьшить амплитуду на {fmt(necessary_amp_drop,1)} МПа."
    wide_text = (f" Для чувствительности на осевых пружинах Ø170 × 25 найден прогиб "
                 f"{fmt(wide_springs['contact_face_deflection_mm'],5)} мм и FKM {fmt(avg_fatigue(wide_springs),3)} "
                 f"на сетке {wide_springs['mesh_mm']} мм. В этой оценке опора задана осевыми пружинами.") if wide_springs else ""
    if wide_disp_change is not None:
        wide_text += f" Разность прогибов на сетках 6 и 5 мм {fmt(wide_disp_change,3)} %."
    weld_text = ""
    if weld_toe:
        worst_toe = min(weld_toe["toes"], key=lambda toe: toe["IIW_FAT90_screen"])
        throat_mm = [toe["required_FAT36_throat_mm"] for toe in weld_toe["toes"] if "required_FAT36_throat_mm" in toe]
        weld_text = (f" Экстраполяция у носка на сетке {fmt(refined_weld['weld_mesh_mm'],0)} мм даёт {fmt(worst_toe['range_MPa'],1)} МПа "
                     f"и условный запас FAT90 {fmt(worst_toe['IIW_FAT90_screen'])}.")
        if throat_mm:
            weld_text += (f" При двух сплошных вертикальных швах расчётное горло по FAT36 ≥ {fmt(max(throat_mm))} мм, "
                          f"ориентир для КД a = 4 мм даёт запас {fmt(4/max(throat_mm))}.")
    elif weld:
        weld_text = (f" Оценка по объёмному полю при жёстких седлах {fmt(weld['peak_bulk_equivalent_range_MPa'],1)} МПа. "
                     f"Для консервативного FAT36 допускается {fmt(weld['allowable_range_MPa'],1)} МПа, скрининг {fmt(weld['screening_ratio'],2)}.")
    local_text = (f" Осесимметричная проверка стыка с μ = 0,15 даёт FKM {fmt(local_seat[-1]['fatigue_Rm450'],3)}. "
                  "Она охватывает местное осевое нагружение кольца.") if local_seat else ""
    reverse_text = (f" Прогиб по пятну реверса {fmt(reverse['patch_deflection_mm'],5)} мм, "
                    f"статика {fmt(reverse['static_factor'],2)} на сетке 8 мм с осевыми пружинами.") if reverse else ""
    corner_text = (f" В КЭ с осевыми пружинами на сетке 8 мм срезы дают прогиб {fmt(corners[0]['contact_face_deflection_mm'],4)} мм спереди "
                   f"и {fmt(corners[-1]['patch_deflection_mm'],4)} мм сзади. Опирание в этом расчёте проверяется через шайбы.") if len(corners)==2 else ""
    report += ["", "## Класс и масса", "",
        f"У A2-0 {fmt(frame['frame_kg_MN'],1)} кг/МН, доля плит {fmt(frame['plate_share_pct'],1)} %. "
        f"Толщины к пролёту по осям 155/460 и 200/460. У ГП4К-160 и Hidralmac PH4C 160T известны массы машины "
        f"{analogues[0]['overall_kg']} и {analogues[1]['overall_kg']} кг, диаметры колонн 95 и 160 мм. "
        f"Индекс F/(4A) составляет {fmt(frame['nominal_F_over_4A_MPa'],1)} / "
        f"{fmt(analogues[0]['nominal_F_over_4A_MPa'],1)} / {fmt(analogues[1]['nominal_F_over_4A_MPa'],1)} МПа. "
        f"Отношения {fmt(metrics['class_ratio_lower_bounds_pct'][0],1)} % и {fmt(metrics['class_ratio_lower_bounds_pct'][1],1)} % — нижние границы по полной массе аналогов. "
        "Масса отдельных станин и толщины траверс в источниках отсутствуют. "
        f"Отношение достигает 115 % при массе станины {fmt(analogues[0]['analogue_frame_kg_where_A20_reaches_115_pct'],0)} кг для ГП4К-160 "
        f"и {fmt(analogues[1]['analogue_frame_kg_where_A20_reaches_115_pct'],0)} кг для PH4C. Значение 126,57 % первого круга получено для H-станин со столом. "
        "Источники и страницы — `class_compare.yaml`.", "",
        f"В базовой оценке с осевыми пружинами и исходной шайбой предел прогиба соответствует толщине {fmt(frame['limiting_front_thickness_t_cubed_screen_mm'],1)} мм по пропорции t³. "
        "Проверка с пространственным контактом приведена в разделе «Силовой путь». Посадочные плоскости заданы по T-2.10.", "",
        "| Состав рамы | Скелет, кг | Эскиз, кг | Δ, кг |", "|---|---:|---:|---:|"]
    labels = dict(base_and_mounts="Основание и опоры", columns="Колонны", front_plate="Передняя плита",
                  rear_plate="Задняя плита", lifting_eyes="Рымы", floor_anchors="Надпольные части анкеров",
                  nuts_and_washers="Гайки и шайбы", sleeves="Втулки", wire_deposited="Квота швов")
    for key, row in mass["rows"].items():
        report.append(f"| {labels[key.split('.')[-1]]} | {fmt(row['reference_kg'])} | {fmt(row['cad_kg'])} | {fmt(row['delta_kg'])} |")
    report += ["", "## Силовой путь", "",
        f"Плиты 155 и 200 мм рассчитаны при Rp0,2 265 и Rm 450 МПа. Лист Q355D и свойства фактической толщины подлежат RFQ. "
        f"Задняя плита на 5 мм даёт {fmt(rear['patch_deflection_mm'] if rear else None,5)} мм, статику {fmt(rear['static_factor'] if rear else None,3)} "
        f"и FKM {fmt(rear_fkm,3)} / {fmt(avg_fatigue(rear,430) if rear else None,3)} при 450 / 430 МПа. "
        f"Прогиб задней на сетках 6 и 5 мм различается на {fmt(rear_disp_change,3)} %. Реверс 193 кН через опорный поясок буксы даёт среднее смятие {fmt(column['reverse_annular_bearing_MPa'])} МПа.{reverse_text}", "",
        f"Передняя плита с исходной опорой 12 мм. Прогиб {fmt(reference['contact_face_deflection_mm'] if reference else None,5)} мм, FKM "
        f"{fmt(avg_fatigue(reference) if reference else None,3)} при Rm 450 МПа, Kt 3,0 у r64. Для исходной опоры требуется уменьшить расчётную сумму напряжений на {fmt(fkm_reduction,1)} %, "
        f"что при прежнем поле требует Kt ≤ {fmt(3*avg_fatigue(reference) if reference else None)}. "
        f"{field_status}{wide_text}{local_text}", "",
        f"Колонна 40Х М72×4 со скруглением проточки r8. Φ axial {fmt(column['phi_axial_round_2'],3)}, расчётная вилка Φ_en 0,18–0,35. "
        f"Натяг 520 кН, остаток при 315 бар {fmt(column['residual_clamp_N']/1000,1)} кН при осадке 20 кН и неравномерности 15 %. "
        f"Статика корня / перехода {fmt(column['thread_static_screen'],2)} / {fmt(column['transition']['FKM_static_factor'],2)}, "
        f"ресурс {fmt(column['thread_fatigue_screen'],3)} / {fmt(column['transition']['FKM_fatigue_factor'],3)}. "
        f"Kt перехода {fmt(column['transition']['Kt'],2)}. Запасы условны до подтверждения технологии накатки, пластичности и натяга. "
        f"Из-за шайбы 25 мм зацепление передней гайки 37 мм, эффективное 29 мм, требуется Rp0,2 ≥ {fmt(column['front_thread_engagement']['required_Rp0_2_MPa'],0)} МПа. "
        f"Смятие под dw 109 мм — {fmt(column['nut_bearing_MPa'],1)} МПа. Втулки дают статику {fmt(column['sleeve_static_screen'])}, устойчивость {fmt(column['sleeve_euler_screen'],1)}, номинальный FKM {fmt(column['sleeve_fatigue_screen'])}.", "",
        f"Четыре торцевые стенки коробов добавляют {fmt(base['welded_steel_kg']-open_base['welded_steel_kg'] if base and open_base else None)} кг "
        f"и поднимают f1 с {fmt(open_base['modes_Hz'][0] if open_base else None)} до {fmt(b1_Hz)} Гц при частоте вала 24,67 Гц. "
        "Мотор 306 кг и насос 102 кг стоят на отдельном подрамнике T-2.10. Для чувствительности их перемещения связаны с задней опорой силовой рамы. "
        f"При жёстком закреплении седел с осевым раскрытием {fmt(fixed_seats['imposed_plate_opening_at_315_bar_mm'] if fixed_seats else None,3)} мм расчёт даёт "
        f"сдвиг до {fmt(seat_shear_N/1000 if seat_shear_N else None,2)} кН на пятку и статику основания {fmt(fixed_seats['static_factor'] if fixed_seats else None)}. "
        f"Паспортный запас анкера на срез в трещиноватом В25 — {fmt(anchor_shear_screen)}. Податливость пола и фактические швы подлежат КД. "
        f"Четыре рым-болта M30 на плитах. При 45° и двух несущих ветвях {fmt(lift['per_eye_N']/1000)} кН на рым против WLL {fmt(lift['single_eye_WLL_90deg_N']/1000)} кН. "
        f"Открыты центр масс подъёмной сборки и проверка строповки на собранном узле.{weld_text}", "",
        "## Облегчения и смета", "",
        f"Срезы −{fmt(light['corners']['candidate_reduction_kg'])} кг при +2,8 тыс. ₽ уменьшают опорную ширину с 640 до 520 мм. "
        f"При Ø170 кромка шайбы выходит за диагональ на {fmt(-light['corners']['washer_clearance_to_cut_mm'])} мм. "
        f"Карманы −12,25 кг при +2,8 тыс. ₽ требуют высоты {fmt(light['pockets']['required_height_mm'],1)} мм при стенке 105 мм. "
        f"Обе оценки отклонены для эскиза. Подтверждённое облегчение для общего резерва — 0 кг.{corner_text}", "",
        f"Верх сметы машины против б/у BP500 — {fmt(cost['machine_cost_max_RUB']/1e6,3)} против 6,58 млн ₽. "
        f"Расчётный запас {fmt(cost_reserve_kRUB,1)} тыс. ₽, рама {fmt(cost['frame_cost_RUB']/1000,1)} тыс. ₽, "
        f"изменение к T-1.9f +{fmt(cost['round2_delta_vs_T19f_RUB']/1000,1)} тыс. ₽. "
        f"Закупка целого листа даёт риск {fmt(cost['risk_full_sheet_machine_upper_RUB']/1e6,3)} млн ₽. "
        "Открыты цены сертифицированного мерного проката, комплект специальных гаек и закалённых шайб. Позиции без соответствующих образцов отмечены в `purchased.yaml`.", "",
        "Удержание камеры передано её карточке. Посадки рамы взяты из I01–I03. Координаты крепежа камеры и шибера открыты до КД, для фланца буксы задано 0 болтов. "
        "Винтовые обозначения М72×4 нанесены в модели рамы, объём резьбовых участков учтён по наружному диаметру. Проточки r8 построены твёрдыми телами. "
        "Для приёмки ГК нужны решение по жёсткости передней плиты, подтверждение комплектующих и согласование фактических швов и опирания."]
    (ROOT/"report.md").write_text("\n".join(report)+"\n", encoding="utf-8", newline="\n")
    write(ROOT/"self_check.json", dict(status=status, gates=gates["statuses"], baseline_gates=gates["baseline_statuses"],
          gate_model="cad/T-2.4a/skeleton_frame.FCStd", gate_output="gates.t24a.geom.json",
          baseline_gate_output="gates.t24a.baseline.json", criteria_version=gates["raw"].get("criteria_version"),
          discarded_geometry_check=dict(file="gates.t24a.thread_diagnostic.json", reason="Винтовой булев вырез возвращал объём пересечения больше объёма тела. В выданном CAD применено винтовое обозначение на огибающей резьбы."),
          freecad_version=gates["raw"].get("freecad_version"), clear_record_identical=gates["clear_record_identical"],
          machine_mass_gate_matches_CAD=gates["machine_mass_matches"], CAD_archives=archive,
          CAD_mass_repeat=mass_check, column_repeat=column_repeat,
          rear_mesh_repeat=rear_repeat, front_reference_mesh_repeat=reference_repeat, front_contact_mesh_repeat=contact_repeat,
          front_axisymmetric_mesh_repeat=local_repeat, combined_reference_matches=reference_matches, combined_local_matches=local_matches,
          front_contact_series_complete=series_complete, contact_solver_rows=len(contact_a),
          runs=dict(mesh="Gmsh fixed seed and one thread", solver="CalculiX OMP_NUM_THREADS=1", python="3.13", mode="native Windows",
                    base_modal="base_r2.py --ballast --mesh 27 20",
                    base_axial_cycle="base_r2.py --locked-seats --mesh 27 20",
                    base_weld_toe="base_r2.py --locked-seats --mesh 20 --weld-mesh 4",
                    rear_reverse="plates.py --side rear --mesh 8 --reverse",
                    corner_fe="plates.py --side front rear --mesh 8 --wide-washer --corner-cut 80",
                    axisymmetric_contact="seat_axisym.py, CAX6, NODE TO SURFACE, μ=0.15, mesh 8/6/5 mm",
                    front_3d_contact_stop="0,16314 мм у кромки окна на 8 мм при пороге 0,15 мм. Дальнейшие пространственные расчёты сняты по условию STOP карточки.",
                    front_3d_solver_status="calc/T-2.4a/fea/front_node_8_solver.sta",
                    explicit_contact_attempts=["SURFACE TO SURFACE", "MORTAR", "NODE TO SURFACE"]),
          text=check_text()))


if __name__ == "__main__":
    main()
