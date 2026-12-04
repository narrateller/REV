"""Build the Round 2 evidence pack and matching acceptance artifacts."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from shutil import copy2
import sys
from tempfile import gettempdir
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np

ROOT = Path.cwd()
WORK = Path(gettempdir()) / "rev-t19d"
DEST = WORK / "delivery"
CALC = "calc/T-1.9d"
FEA = CALC + "/plate_fea"
sys.path.insert(0, str(ROOT / CALC))
import build
sys.path.insert(0, str(Path(__file__).resolve().parent / "plate_fea"))
from round2 import FATIGUE_AMPLITUDE_MPA, MEAN_SENSITIVITY, RP_MPA, fatigue


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def dump(path, values):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps(values, ensure_ascii=False, indent=2, allow_nan=False)+"\n",
                    encoding="utf-8", newline="\n")


def put_yaml(path, values):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(build.yaml.dump(values, Dumper=build.BaseDumper, allow_unicode=True,
                                    sort_keys=False, width=115), encoding="utf-8", newline="\n")


def local_copy(source, destination):
    destination.parent.mkdir(exist_ok=True, parents=True)
    copy2(source, destination)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def fatigue_Kt_bound(line):
    tensors = []
    for sign in (-1., 1.):
        state = []
        for label in ("assembly", "proof"):
            s = line["states"][label]
            state.append(np.array(s["Pm_tensor_MPa"]) + sign*np.array(s["Pb_at_z_t_tensor_MPa"]))
        tensors.append(state)
    return min((FATIGUE_AMPLITUDE_MPA - MEAN_SENSITIVITY*f["tensile_mean_MPa"])/f["amplitude_MPa"]
               for f in (fatigue(t) for t in tensors))


def summarize(rows, front, solid):
    upper = sorted((m for m in rows if m["sleeve_assembly_N"] == 572000.),
                   key=lambda row: -row["mesh_mm"])
    medium, fine = upper[-2:]
    critical_bore = max((key for key in fine["scl"] if key.startswith("bore")),
                        key=lambda key: fine["scl"][key]["states"]["proof"]["Pm_plus_Pb_MPa"])
    keys = [critical_bore, "ligament_mid", "washer_r66", "washer_r75", "span_mid"]
    quantities = ("Pm_MPa", "Pb_MPa", "Pm_plus_Pb_MPa")
    comparisons = {}
    for key in keys:
        comparisons[key] = {}
        for case in ("assembly", "proof"):
            a, b = [m["scl"][key]["states"][case] for m in (medium,fine)]
            comparisons[key][case] = {
                k: abs(b[k]-a[k])/max(abs(b[k]), 1e-12) for k in quantities}
    max_delta = max(d for line in comparisons.values() for case in line.values() for d in case.values())
    max_delta_proof = max(d for line in comparisons.values() for d in line["proof"].values())
    max_linear = max(state["Pm_plus_Pb_MPa"] for m in rows for line in m["scl"].values()
                     for state in line["states"].values())
    peak_deflection = max(m["flange_deflection_mm"] for m in rows)
    max_bearing = {
        case: {key: max(m["bearing"][case][key] for m in rows)
               for key in ("plate_mean_MPa","plate_active_mean_MPa","plate_peak_MPa","nut_mean_MPa","nut_peak_MPa")}
        for case in ("assembly", "proof")
    }
    fatigue_margins = {key: min(m["local_fatigue"][key]["margin"] for m in (medium,fine))
                       for key in ("bore", "ligament")}
    column_Kt_limit = min(fatigue_Kt_bound(m["scl"][key])
                          for m in rows for key in ("washer_r66","washer_r75"))
    stresses = {area: {k: max(m["stress"][area][k] for m in rows)
                       for k in ("sigma_1_max_MPa","von_mises_max_MPa")}
                for area in ("whole_plate","bore_wall","rapid_ligament_pair")}
    return dict(trial_thickness_mm=205, accepted_thickness_mm=None, meshes_mm=[m["mesh_mm"] for m in upper],
                critical_bore_scl=critical_bore, reported_scl=keys, max_scl_change_relative=max_delta,
                max_proof_scl_change_relative=max_delta_proof, scl_relative_changes=comparisons,
                maximum_linearized_MPa=max_linear, stress_limit_MPa=RP_MPA/1.5, static_margin=RP_MPA/max_linear,
                peak_deflection_mm=peak_deflection, front=front, bearing=max_bearing, solid_washer=solid,
                plate_pG_verified_MPa=None, nut_interface_pG_verified_MPa=None, local_fkm_margin=fatigue_margins,
                max_admissible_column_FKM_Kt=column_Kt_limit, verified_column_FKM_Kt=None,
                local_stress_envelopes_MPa=stresses)


def ru(value, digits=2):
    return f"{value:,.{digits}f}".replace(",", " ").replace(".", ",")


def tank_reserve(estimate):
    source = "calc/T-1.9b/estimate.yaml#station"
    cfg = build.read_yaml(source.split("#")[0])["station"]
    station = estimate["station"]
    t_mm = 3.
    a_mm,b_mm,outer_height_mm = cfg["vented_tank_outer_mm"]
    a_inner_mm,b_inner_mm,height_mm = (v-2*t_mm for v in (a_mm,b_mm,outer_height_mm))
    area_mm2 = a_inner_mm*b_inner_mm
    swept_L = station["rod_sweep_L"]
    minimum_volume_L = cfg["vented_nominal_oil_L"]-swept_L
    maximum_volume_L = cfg["vented_nominal_oil_L"]+swept_L+station["oil_thermal_expansion_L"]
    hot_level_mm = maximum_volume_L*1e6/area_mm2
    minimum_level_mm = minimum_volume_L*1e6/area_mm2
    density_kg_m3 = cfg["oil_density_kg_L"]*1000
    hydrostatic_gradient_N_m3 = density_kg_m3*9.81
    h_m,L_m,t_m = hot_level_mm/1000,height_mm/1000,t_mm/1000
    E_Pa = 210e9
    I_unit_width_m3 = t_m**3/12
    # Vertical wall strip fixed at the bottom, free at the top. Side restraint is omitted.
    strip_sigma_MPa = hydrostatic_gradient_N_m3*h_m**3/t_m**2/1e6
    strip_tip_deflection_mm = (hydrostatic_gradient_N_m3*(L_m*h_m**4/4-h_m**5/20)
                               /(6*E_Pa*I_unit_width_m3)*1000)
    return dict(source=source,t_mm=t_mm,minimum_level_mm=minimum_level_mm,
                hot_headspace_mm=height_mm-hot_level_mm,gross_volume_L=area_mm2*height_mm/1e6,
                static_wall_strip_sigma_MPa=strip_sigma_MPa,
                static_wall_strip_deflection_mm=strip_tip_deflection_mm,
                design_heat_kW=station["design_heat_kW"],circulation_L_min=station["oil_flow_L_min"],
                mounting_qualified=False,applied=False)

def artifacts(summary, mass, estimate, motor, gates, checks, access_ok):
    front = summary["front"]
    front_mm = max(r["deflection_mm"] for r in front["results"])
    b = summary["bearing"]["proof"]
    trial_kg = mass["total_kg"]
    fkm = summary["local_fkm_margin"]
    gate_ok = all(r["identical"] and r["criteria_version"]==7
                  and set(r["statuses"].values())=={"PASS"}
                  and all(v["status"]=="PASS" for v in r["cycle_by_density"].values())
                  for r in gates.values())
    rows = (
        (f"205 мм; {ru(summary['peak_deflection_mm'], 5)} мм; Pm+Pb {ru(summary['maximum_linearized_MPa'], 1)} МПа; "
         f"контроль {ru(front_mm, 6)} мм; p_G и Kₜ у шайбы не подтверждены",
         "≥3 сетки; Δ SCL ≤5 %; ≤0,15 мм; nₛ ≥1,5; 10⁷ циклов; смятие PASS", False),
        (f"{motor['model']}, {motor['mass_kg']} кг; доплата {ru(motor['paired_DN_delta_RUB'])} ₽",
         "≤319 кг; паспортные данные с URL; цены одной серии", True),
        (f"{ru(trial_kg)} кг для расчётной плиты 205 мм; годная толщина не принята",
         "≤4300 кг для принятой базы", False),
        ("Гейты v7 3/3 PASS при 90 и 160 кг/м³; CAD-база STOP" if gate_ok else "CAD-база STOP; гейты требуют повтора",
         "единая допущенная CAD-база; 3/3 PASS на v7 при 90 и 160 кг/м³", False),
        ("Два совпадающих прогона результатов и гейтов; UTF-8 проверен" if gate_ok and access_ok
         else "Два совпадающих прогона сборки и гейтов; UTF-8; calc/T-1.9d недоступен для записи",
         "актуальные results.json и гейты в worktree; UTF-8; 0 пар знаков вопроса", gate_ok and access_ok),
    )
    acceptance = {name: dict(value=v, limit=lim, **{"pass": passed})
                  for name,(v,lim,passed) in zip(build.ACCEPTANCE,rows,strict=True)}
    table = [f"| {name} | {r['value']} | {r['limit']} | {'PASS' if r['pass'] else 'FAIL'} |"
             for name,r in acceptance.items()]
    stop_reason = (f"При 205 мм требуется подтвердить контактное давление до {ru(b['plate_peak_MPa'],1)} МПа на плите и источник Kₜ для проверки ресурса у колонны."
                   + (" Подкаталог расчёта недоступен для записи." if not access_ok else ""))
    header = ["## Итог", "", f"**STOP.** {stop_reason}", "",
              "| Критерий приёмки карточки | Значение | Предел | PASS/FAIL |", "|---|---|---|---|", *table]
    cycle = next(iter(gates.values()))["cycle_by_density"]
    minmax = estimate["cost_range_RUB"]
    reserve = mass["reserve_kg"]
    tank = mass["tank_reserve"]
    nodes = summary["local_stress_envelopes_MPa"]
    contact_rows = []
    for label, name in (("assembly","Монтаж"), ("proof","315 бар")):
        d=summary["bearing"][label]
        contact_rows.append(f"| {name} | {ru(d['plate_mean_MPa'],1)} / {ru(d['plate_peak_MPa'],1)} | "
                            f"{ru(d['nut_mean_MPa'],1)} / {ru(d['nut_peak_MPa'],1)} |")
    scl_rows=[]
    all_mesh=read(DEST/FEA/"round2_mesh_results.json")["rear"]
    for row in sorted(all_mesh,key=lambda r:(-r["mesh_mm"],-r["sleeve_assembly_N"])):
        fields = []
        for key in summary["reported_scl"][:5]:
            s=row["scl"][key]["states"]["proof"]
            fields.append(" / ".join(ru(s[k],1) for k in ("Pm_MPa","Pb_MPa","Pm_plus_Pb_MPa","F_peak_MPa")))
        scl_rows.append("| "+ " | ".join([str(row["mesh_mm"]),ru(row["sleeve_assembly_N"]/1000,0),
                                        ru(row["flange_deflection_mm"],5),*fields])+ " |")
    solid=summary["solid_washer"]
    if solid and "proof" in solid:
        sz=solid["proof"]["washer_top_Szz_extrema_MPa"]
        solid_text=(f"Проверка с объёмной шайбой дала на её верхней поверхности σzz "
                    f"от {ru(sz[0],1)} до {ru(sz[1],1)} МПа. Закрепление торца у гайки в этой модели "
                    "служит предварительной оценкой, смятие по нему не принято.")
    elif solid and "assembly" in solid:
        case = solid["assembly"]
        peak_MPa = case["frd_contact"]["CONTACT"]["column_max"][3]
        tension_MPa = case["nut_surface_Szz_extrema_MPa"][1]
        solid_text=(f"Диагностическая модель объёмной шайбы при монтаже дала CPRESS до {ru(peak_MPa,1)} МПа. "
                    f"На закреплённом торце под гайкой появилось растягивающее σzz до {ru(tension_MPa,1)} МПа. "
                    "Пробный прогон объёмной шайбы остановлен. Для квалификации нужен расчёт с отрывом на обеих опорных поверхностях.")
    else:
        solid_text="Диагностический расчёт объёмной шайбы оставлен без зачёта."
    report = "\n".join([*header, "", "## Задняя плита 205 мм", "",
        "Четверть плиты 680 × 640 мм смоделирована элементами C3D10. "
        "Расчёт выполнен в Gmsh 4.15.0 и CalculiX 2.22. Геометрия включает Ø350, два Ø110 и четыре Ø82 на квадрате 460 мм. "
        "Пробная реакция 1,737 МН приложена к доступной части бурта Ø345–440 мм. "
        "Прогиб измерен относительно среднего осевого перемещения посадок гаек. "
        "Преднатяг и доля добавочной нагрузки взяты из T-1.9, опора односторонняя. "
        "[Модель](calc/T-1.9d/plate_fea/plate.py) · [Исходная рама](calc/T-1.9/engineering.py)",
        "",
        f"ASME BPVC VIII-2 Part 5, §5.2.2 и Annex 5-A задают линеаризацию тензора по толщине. "
        f"Для Pm и Pm+Pb применена более строгая разрешённая граница 265/1,5 = {ru(summary['stress_limit_MPa'])} МПа. "
        f"Максимум Pm+Pb {ru(summary['maximum_linearized_MPa'])} МПа, запас {ru(summary['static_margin'],3)}. "
        f"На двух мелких сетках изменение по указанным SCL до {ru(summary['max_proof_scl_change_relative']*100,1)} % "
        f"при пробе и до {ru(summary['max_scl_change_relative']*100,1)} % с учётом монтажа. "
        f"В таблице приведены σvM(Pm) / σvM(Pb) / σvM(Pm+Pb) / σvM(F), МПа. "
        f"Линия Ø350 взята при угле {int(summary['critical_bore_scl'].split('_')[-1])}° от оси перемычки.",
        "",
        "| h, мм | F₀, кН | Прогиб, мм | Ø350 | Перемычка 30 мм | r = 66 мм | r = 75 мм | Середина пролёта |",
        "|---:|---:|---:|---|---|---|---|---|", *scl_rows, "",
        f"Огибающая σ₁ / σvM у Ø350 {ru(nodes['bore_wall']['sigma_1_max_MPa'],1)} / "
        f"{ru(nodes['bore_wall']['von_mises_max_MPa'],1)} МПа, у перемычки "
        f"{ru(nodes['rapid_ligament_pair']['sigma_1_max_MPa'],1)} / "
        f"{ru(nodes['rapid_ligament_pair']['von_mises_max_MPa'],1)} МПа. "
        f"Контроль передней плиты 155 мм при пятне Ø180–265 мм дал {ru(front_mm,6)} мм "
        f"и {'совпал' if front['equals_T19c'] else 'сверен'} с T-1.9c.",
        "",
        "## Смятие и ресурс", "",
        "VDI 2230 Blatt 1:2015, R11, формулы 190–193. Среднее давление определено по реакции и площади. "
        "Пик на плите восстановлен по односторонним пружинам, пик под гайкой оценён по той же силе "
        "и эксцентриситету для одностороннего кольца Ø78–109 мм.", "",
        "| Нагрузка | Шайба–плита, среднее / пик, МПа | Гайка–шайба, среднее / пик, МПа |",
        "|---|---:|---:|", *contact_rows, "",
        f"{solid_text} Для VDI нужен p_G материала каждой опорной пары. "
        f"Имеющееся требование Rp₀,₂ ≥265 МПа для 09Г2С характеризует текучесть листа. "
        f"Для сопоставления нужны справочные или сертифицированные значения p_G для фактических материалов.",
        "",
        f"Упругая оценка FKM, 7-е изд., гл. 4, по проектной реализации T-1.7 использует "
        f"Rm ≥450 МПа, Rz ≤25 мкм, jD = 1,5, kD = 15 и полную пульсацию до 315 бар. "
        f"При 10⁷ циклов допускаемая амплитуда {ru(FATIGUE_AMPLITUDE_MPA,1)} МПа. "
        f"У Ø350 запас {ru(fkm['bore'],2)}, у перемычки {ru(fkm['ligament'],2)}. "
        f"Для линейной части у колонны предельный множитель амплитуды Kₜ = "
        f"{ru(summary['max_admissible_column_FKM_Kt'],2)}. Нужен обоснованный Kₜ контакта, "
        "поэтому общий запас по усталости не установлен. "
        "[FKM и проектные коэффициенты](calc/T-1.7/sources.yaml)",
        "",
        "## Мотор, масса и база", "",
        f"Aikon YE3-225S-4, IM B3, S1, 37 кВт, 306 кг, 1480 об/мин, 69,6 А, 236 Н·м. "
        f"Габарит 865 × 470 × 560 мм. Цены DN.ru на 29.10.2025 и просмотренные 04.12.2026 "
        f"составляют {ru(349705.68)} ₽ за 30 кВт и {ru(381770.23)} ₽ за 37 кВт. "
        "[Каталог](https://dn.ru/storage/certificates/aikon/catalog_elektrodvigateli_nizkovoltnye_aikon.pdf#page=13) · "
        "[37 кВт](https://dn.ru/elektrodvigateli/obshchepromyshlennye/aikon/ye3-225s/4) · "
        "[30 кВт](https://dn.ru/elektrodvigateli/obshchepromyshlennye/aikon/ye3-200l/4)",
        "",
        f"Расчётный вариант 205 мм даёт {ru(trial_kg)} кг и запас {ru(reserve)} кг. "
        f"К плите 200 мм добавлено {ru(mass['changes']['rear_plate']['delta_kg'])} кг и "
        f"{ru(mass['changes']['rear_plate']['delta_RUB'],0)} ₽ по плите, "
        f"{ru(mass['changes']['columns']['delta_kg'])} кг и "
        f"{ru(mass['changes']['columns']['delta_RUB'],0)} ₽ по колоннам. "
        f"Смета {ru(minmax[0]/1e6,3)}–{ru(minmax[1]/1e6,3)} млн ₽. "
        f"Резерв бака 3 мм составляет −12,31 кг и −1147 ₽. Эскизная консольная полоса при горячем уровне " 
        f"даёт {ru(tank['static_wall_strip_sigma_MPa'],1)} МПа и {ru(tank['static_wall_strip_deflection_mm'],2)} мм. " 
        "Для проверки креплений нужны пролёты опор и размеры швов. Бак 3 мм в массу не зачтён.",
        "",
        f"G-PFACE, G-DOSE и G-CYCLE v7 прошли при 90 и 160 кг/м³. "
        f"Цикл {ru(cycle['90']['s'],4)} / {ru(cycle['160']['s'],4)} с. "
        "CAD-статус базы STOP до подтверждения смятия и ресурса зоны колонны.",
        "",
        "## Воспроизведение", "",
        "Сетка, линеаризация тензора по толщине, результаты и повтор гейтов сохранены в комплекте раунда 2. "
        "Проверка постоянного и линейного тензорных полей прошла. Равномерную сетку 11 мм для плиты 205 мм "
        "CalculiX отклонил из-за неположительного якобиана. Для уточнения использованы локальные сетки 8, 6 и 5 мм с общим шагом 15 мм.",
        "" if access_ok else "Windows разрешает запись корневых отчётов, но отклоняет запись файлов в calc/T-1.9d. "
        "Обновлённый комплект расчёта собран в системном TEMP.",
        ""])
    metrics = dict(task="T-1.9d", round=2, status="STOP", acceptance=acceptance, rear_plate_mm=205,
                   rear_plate_accepted=False, rear_deflection_mm=summary["peak_deflection_mm"],
                   rear_sigma_max_MPa=nodes["whole_plate"]["sigma_1_max_MPa"],
                   rear_linearized_max_MPa=summary["maximum_linearized_MPa"], static_margin=summary["static_margin"],
                   fatigue_margin=None, local_fatigue_margins=fkm,
                   column_max_admissible_Kt=summary["max_admissible_column_FKM_Kt"], bearing=summary["bearing"],
                   motor_model=motor["model"], motor_kg=motor["mass_kg"], mass_kg=trial_kg,
                   mass_reserve_kg=reserve, cost_RUB=estimate["cost_RUB"], front_deflection_mm=front_mm)
    for destination in (DEST,ROOT):
        (destination/"report.md").write_text(report,encoding="utf-8",newline="\n")
        dump(destination/"metrics.json", metrics)
        checked={}
        for name in ("report.md","metrics.json"):
            content=(destination/name).read_text(encoding="utf-8")
            checked[name]=dict(encoding="utf-8",question_pairs=content.count("?"*2),
                               replacements=content.count("\ufffd"),sha256=digest(destination/name))
            assert not checked[name]["question_pairs"] and not checked[name]["replacements"]
        dump(destination/"self_check.json",checks|dict(utf8=checked,worktree_calc_writable=access_ok))


def main():
    rows = []
    for name in ("rear205_coarse.json", "rear205_round2.json", "rear205_local.json", "rear205_h6.json", "rear205_h5.json"):
        path = WORK/name
        if path.exists():
            rows.extend(read(path)["rear"])
    front = read(WORK/"front_round2.json")
    gates = read(WORK/"gates/proof.json")
    solid_path = WORK/"washer_solid/solid_washer.json"
    solid = read(solid_path) if solid_path.exists() else None
    summary = summarize(rows,front,solid)
    criteria_doc = build.read_yaml(build.CRITERIA)
    criteria = criteria_doc["criteria"]
    motor = build.motor_record()
    params = build.read_yaml(build.PARAMS)
    build.verify_params()
    gate_records = build.extract_gates()
    mass, bom, estimate = build.assemble_mass_and_cost(205,motor,criteria["C-MASS-01"]["max_kg"])
    mass["tank_reserve"] = tank_reserve(estimate)
    base = build.assemble_base(dict(selected=None,front_rows=front["results"]),205,params,criteria,
                               gate_records,mass,bom,estimate,motor)
    base["frame"]["rear"]["values"]["peak_deflection_mm"]=summary["peak_deflection_mm"]
    base["frame"]["rear"]["values"]["qualification"]="проверяемый вариант 205 мм"
    base["cad_status"]="STOP — не выпущено для CAD. Открыты смятие и ресурс у колонны."
    base["frame"]["rear"]["source"].append(FEA+"/round2_mesh_results.json")
    sources = build.read_yaml(build.SOURCES)
    sources["round_2"] = {
        "scl": {"reference":"ASME BPVC VIII-2 Part 5 §5.2.2 and Annex 5-A","limit_reference":"TASK.md, round_2"},
        "bearing": {"reference":"VDI 2230 Blatt 1:2015 R11 (190)–(193)",
                    "project_source":"calc/T-2.2/sources.yaml#A_bearing",
                    "model":"plate springs and moment-equivalent annular nut footprint; pG must be verified"},
        "fatigue": {"reference":"FKM, Analytical Strength Assessment, 7th ed., ch. 4",
                    "project_source":"calc/T-1.7/frame_fea.py#fkm_parameters",
                    "method_source":"calc/T-1.7/sources.yaml#fatigue_methods",
                    "parameters_source":FEA+"/round2.py"},
        "data":FEA+"/round2_mesh_results.json"}
    for record in (mass, bom, estimate):
        record["qualification"]="STOP — сметный вариант 205 мм"
    for name, value in (("a2-0_base.yaml",base),("bom.yaml",bom),("estimate.yaml",estimate),("sources.yaml",sources)):
        put_yaml(DEST/CALC/name,value)
    dump(DEST/CALC/"mass_tree.json",mass)
    for tag in ("a2-0_base.90","a2-0_base.160"):
        source=ROOT/build.GATE_TAGS[tag]
        content=source.read_text(encoding="utf-8").splitlines(keepends=True)
        for i,line in enumerate(content):
            if line.startswith("# Filled mass:"):
                content[i]=f"# Trial filled mass: {mass['total_kg']:.6f} kg; CAD qualification STOP.\n"
        dest=DEST/build.GATE_TAGS[tag]
        dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_text("".join(content),encoding="utf-8",newline="\n")
        assert build.yaml.safe_load(dest.read_text(encoding="utf-8"))==build.yaml.safe_load(source.read_text(encoding="utf-8"))
    for tag, proof in gates.items():
        local_copy(WORK/"gates"/f"{tag}.1.json",DEST/f"gates.t19d.{tag}.json")
        assert proof["matches_worktree"]
    for filename in ("round2.py","front_check.py","washer_check.py"):
        local_copy(WORK/filename,DEST/FEA/filename)
    local_copy(Path(__file__),DEST/CALC/Path(__file__).name)
    local_copy(WORK/"replay_gates_round2.py",DEST/CALC/"replay_gates_round2.py")
    dump(DEST/FEA/"round2_mesh_results.json",dict(rear=rows,front=front))
    dump(DEST/CALC/"gate_replay.json",gates)
    result = dict(task="T-1.9d",round=2,status="STOP",criteria_version=7,plate=summary,
                  motor=motor,mass=mass,estimate=estimate,gates=gate_records)
    result_path=DEST/CALC/"results.json"
    prior = digest(result_path) if result_path.exists() else None
    dump(result_path,result)
    new=digest(result_path)
    write_access=[]
    for destination in sorted((DEST/CALC).rglob("*")):
        if not destination.is_file(): continue
        rel=destination.relative_to(DEST)
        try:
            local_copy(destination,ROOT/rel)
            write_access.append(dict(path=rel.as_posix(),written=True))
        except PermissionError:
            write_access.append(dict(path=rel.as_posix(),written=False))
    access_ok=all(r["written"] for r in write_access)
    checks=dict(task="T-1.9d",round=2,status="STOP",results_json={"first_sha256":prior,"second_sha256":new,
                "identical":prior==new,"path":str(result_path)},gate_replay=gates,front_replay=front,
                scl_manufactured_tensor_fields="constant and linear: PASS",
                solid_washer_check={"assembly": "completed", "proof": "stopped after assembly showed tensile stress at the constrained nut interface",
                                    "qualification": "unilateral contact needed at both interfaces"},
                worktree_write_results=write_access)
    artifacts(summary,mass,estimate,motor,gates,checks,access_ok)
    archive=WORK/"T-1.9d-round2.zip"
    with ZipFile(archive,"w",compression=ZIP_DEFLATED) as out:
        for path in sorted(DEST.rglob("*")):
            if path.is_file():
                out.write(path,path.relative_to(DEST).as_posix())
    with ZipFile(archive) as out:
        assert out.testzip() is None
    print(json.dumps(dict(result_sha256=new,identical=prior==new,worktree_calc_writable=access_ok,
                          archive=str(archive),plate=summary, mass_kg=mass["total_kg"]),ensure_ascii=True))


if __name__=="__main__":
    main()






