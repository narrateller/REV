"""Create the A110 circuit revision and a diagram of the pilot/cooling changes."""

from html import escape
from xml.etree import ElementTree as ET

from cycle import ROOT, WORK, read, write


BASE = ROOT / "calc/T-2.9h/circuit_a_std110"
NEW_NODES = {
    "PX": "Hengyuhang 1PU1F, 1,6 см³/об. Первая секция тандема K01, адаптер открыт.",
    "PXA": "Hengyuhang 1PUF, 3,2 см³/об. Вторая секция X150 с независимой разгрузкой.",
    "XV": "Нормально открытая разгрузка PX, закрывается при наличии момента.",
    "XVA": "Нормально открытая разгрузка PXA, закрывается по X150 и резерву момента.",
    "XC": "Обратный клапан PX, удерживает AX при разгрузке.",
    "XCA": "Обратный клапан PXA, удерживает AX при разгрузке.",
    "RVX": "Штатная защита стороны PX до обратного клапана.",
    "RVY": "Штатная защита стороны PXA до обратного клапана.",
    "SAX": "Предохранительный блок AX, отсечка и контролируемый разряд в T0.",
    "FX": "Напорная фильтрация пилота перед AX.",
    "AX": "Только пилотный аккумулятор, 105/120/145 бар.",
    "X150": "Пилотная магистраль исполнительных клапанов, уставки и безопасный останов по дельте.",
    "CP": "Poocca GP4K112, отдельная циркуляция. Расчёт 136,4 л/мин на HXW + FK. Холодный пуск и карта открыты.",
    "MC": "Электродвигатель CP, 1,5 кВт.",
    "CB": "Независимый холодный перепуск и ограничение давления CP в T0, настройка после подбора.",
    "BAL": "Ограничение почечного расхода до 10 л/мин, контроль независимого потока.",
    "FK": "Ayater 9020, опция 3 мкм(c). Выбрать корпус, Δp и индикатор. Альтернатива RFA/FAX после ISO 16889.",
    "FTK": "Подтверждение почечного расхода и сигнал перепада FK.",
    "SEL": "Отсечные соединения с механическим выбором режима при останове и сбросе давления.",
    "HX": "Резервная сменная ветвь Dongxu AH3818T-CA, съёмная сетка. Для 150 л/мин и 0,9 кВт вентилятора требуется новая увязка.",
    "HXW": "Основной Baode DOC30/70. 126,4 л/мин HLP46 и 72 л/мин воды при 30 °C. Δp и полости открыты.",
    "F2": "RFA-160×10L-Y на циркуляционном сливе, точку Δp подтвердить.",
    "FT": "Подтверждение протока масла через выбранный охладитель.",
    "UPP": "ОВЕН УПП1-37К-В. Разгон только при подтверждённой разгрузке P1, PX и PXA.",
    "PXT": "K01 SAE A/9T → адаптер SAE AA → тандем; производственное сопряжение открыто.",
    "PRI_CF": "Регулятор Hengli 2FRM16-160, 155,4 л/мин, минимум Δp по каталогу до 12 бар.",
    "PRI_EF": "Седло L-LC25 по ISO 7368 с крышкой по КД. Открывает остаточный поток при достаточном Δp на CF.",
    "PRI_D": "Дифференциальное управление крышкой PRI_EF, отборы P и CF. Крышка и переходные режимы подлежат проверке.",
    "WS": "Доступная вода площадки 30 °C, до 150 л/мин.",
    "WF": "Ридан ФСФ DN40, 420 мкм. Сервисный слив.",
    "WV": "Ридан EV250R G1 НЗ, 24 В; отсечка подачи воды.",
    "QW": "Питерфлоу РС25-18; подтверждение воды при запросе охлаждения.",
    "WR": "Возврат воды, дренируемая ветвь.",
}
NEW_LINES = (
    ("UPP", "M1", "electrical"), ("P1.K01", "PXT", "drive_candidate"),
    ("PXT", "PX", "drive_candidate"), ("PX", "PXA", "drive_candidate"),
    ("PRI.P", "PRI_CF.A", "pressure"), ("PRI_CF.B", "PRI.CF", "pressure"),
    ("PRI.P", "PRI_EF.A", "pressure"), ("PRI_EF.B", "PRI.EF", "pressure"),
    ("PRI.P", "PRI_D.P", "pilot_sense"), ("PRI.CF", "PRI_D.CF", "pilot_sense"),
    ("PRI_D", "PRI_EF.X", "pilot"),
    ("WS", "WF", "water"), ("WF", "WV", "water"), ("WV", "QW", "water"),
    ("QW", "HXW.W_IN", "water"), ("HXW.W_OUT", "WR", "water"),
    ("T0", "PX", "suction"), ("T0", "PXA", "suction"),
    ("PX.P", "XV", "pilot"), ("PXA.P", "XVA", "pilot"), ("XV", "T0", "tank"), ("XVA", "T0", "tank"),
    ("PX.P", "XC", "pilot"), ("PXA.P", "XCA", "pilot"), ("XC", "FX", "pilot"), ("XCA", "FX", "pilot"),
    ("FX", "X150", "pilot"), ("X150", "SAX", "pilot"), ("SAX", "AX", "pilot_bidirectional"),
    ("SAX", "T0", "tank"), ("PX.P", "RVX", "pilot"), ("RVX", "T0", "tank"),
    ("PXA.P", "RVY", "pilot"), ("RVY", "T0", "tank"),
    ("MC", "CP", "drive"), ("T0", "CP.S", "suction"), ("CP.P", "CB", "pressure"), ("CB", "T0", "tank"),
    ("CP.P", "SEL", "pressure"), ("SEL", "HX", "air_mode"), ("SEL", "HXW.OIL_IN", "water_mode"),
    ("HX", "FT", "air_mode"), ("HXW.OIL_OUT", "FT", "water_mode"), ("FT", "F2", "tank"), ("F2", "T0", "tank"),
    ("CP.P", "BAL", "pressure"), ("BAL", "FK", "pressure"), ("FK", "FTK", "tank"), ("FTK", "T0", "tank"),
)


def make_yaml():
    circuit = read(BASE.with_suffix(".yaml"))
    for line in circuit["lines"]:
        for end in ("source", "target"):
            node, sep, port = line[end].partition(".")
            if node == "PC":
                line[end] = "PRI" + sep + port
    circuit["nodes"].pop("PC")
    circuit["nodes"].update(M1="ESQ 5АИ200М4, 37 кВт S1, IM2001 B35. Частота под нагрузкой открыта.",
        P1="Huade HD-A4VSO180 LR2G, вариант K01, уставка модели 38 кВт.",
        PRI="Двухветвевой узел: Hengli 2FRM16 + ISO 7368 DN25 в позиции PC. CF башмаку, EF остальным.",
        **NEW_NODES)
    circuit["lines"] += [dict(source=s, target=t, kind=k) for s, t, k in NEW_LINES]
    circuit.update(scope="Функциональная гидросхема по принципам ISO 1219, ввод в работу заблокирован.",
        priority="P: 261 л/мин. CF: 155,4 л/мин. DN25 на EF. Приоритет включается после доказательства изоляции прямых трактов.",
        cooling_primary="HXW водяной", cooling_reserve="HX воздушный, сменная комплектация, в расчёт массы и мощности основы не входит",
        gate_inputs="params/params.a110.yaml и params.a110.160.yaml, диагностика.",
        interlocks_delta="interlocks_delta.yaml", purchasing_register="purchased.yaml",
        working_accumulators=0, working_pumps=1, pilot_pump_sections=2, circulation_pump_sections=1)
    circuit["phases"]["возврат"] = circuit["phases"]["возврат"].replace(" PC ", " PRI ")
    circuit["direct_paths"] = circuit["direct_paths"].replace("PC", "PRI")
    for route in circuit["lines"]:
        assert all(route[side].split(".")[0] in circuit["nodes"] for side in ("source", "target")), route
    write(WORK / "circuit.yaml", circuit)


def auxiliary_svg():
    svg = []
    def path(d, dash=False):
        pattern = ' stroke-dasharray="6 4"' if dash else ""
        svg.append(f'<path d="{d}" fill="none" stroke="#284254" stroke-width="2"{pattern}/>')
    def label(x, y, value, size=15):
        svg.append(f'<text x="{x}" y="{y}" font-family="sans-serif" font-size="{size}" fill="#132f43">{escape(value)}</text>')
    def block(x, y, w, text):
        svg.append(f'<rect x="{x}" y="{y}" width="{w}" height="40" fill="#f3f7fa" stroke="#284254" stroke-width="1.5"/>')
        label(x+8, y+25, text)
    def pump(x, y, text):
        svg.append(f'<circle cx="{x}" cy="{y}" r="16" fill="white" stroke="#284254" stroke-width="2"/>')
        svg.append(f'<path d="M{x+13} {y} l-10 -6 v12 Z" fill="#284254"/>')
        label(x-20, y-24, text)
    def filter_(x, y, text):
        svg.append(f'<path d="M{x-21} {y} l21 -21 l21 21 l-21 21 Z" fill="white" stroke="#284254"/>')
        path(f"M{x} {y-20} v40", True)
        label(x-16, y-27, text)
    def joint(x, y):
        svg.append(f'<circle cx="{x}" cy="{y}" r="3" fill="#284254"/>')
    label(40, 684, "Пилотный контур X150  ·  120–145 бар", 23)
    path("M130 776 H178 M210 776 H270 M330 776 H414 M456 776 H642")
    path("M130 848 H178 M210 848 H270 M330 848 H380 V776 M224 776 V729 H288 M358 729 H682 V848")
    path("M246 848 V889 H288 M358 889 H682 V868 M570 776 V813 H600 M600 835 H550 M658 822 H682 V828")
    path("M169 776 V848 M194 792 V832 M105 736 H169 V776", True)
    for x, y in ((169,776), (169,848), (224,776), (246,848), (380,776), (570,776)):
        joint(x, y)
    block(40, 756, 90, "T0  всас")
    block(40, 828, 90, "T0  всас")
    label(43, 730, "Привод от P1", 13)
    pump(194, 776, "PX")
    pump(194, 848, "PXA")
    block(270, 756, 60, "XC")
    block(270, 828, 60, "XCA")
    block(288, 709, 70, "XV")
    block(288, 869, 70, "XVA")
    filter_(435, 776, "FX")
    block(497, 822, 53, "AX")
    block(600, 802, 58, "SAX")
    block(642, 756, 97, "X150")
    block(642, 828, 97, "T0  слив")
    label(770, 755, "Раздельная разгрузка XV/XVA.")
    label(770, 777, "K01 SAE A/9T · нужен адаптер SAE AA.")
    label(770, 799, "Ввод работы по дельте блокировок.")
    label(770, 821, "Защита каждой секции RVX/RVY по YAML.")

    label(40, 967, "Охлаждение и почечная фильтрация", 23)
    path("M130 1065 H178 M210 1065 H296 M400 1065 H440 M550 1065 H610 M680 1065 H714 M756 1065 H808")
    path("M251 1065 V1012 H330 M420 1012 H860 V1045 M415 1065 V1123 H440 M550 1123 H584 V1065")
    path("M273 1065 V1198 H320 M417 1198 H454 M496 1198 H560 M642 1198 H860 V1085")
    path("M194 1081 V1118", True)
    for x, y in ((251,1065),(273,1065),(415,1065),(584,1065)):
        joint(x, y)
    block(40, 1045, 90, "T0  всас")
    pump(194, 1065, "CP")
    block(151, 1118, 84, "MC 1,5")
    block(330, 992, 90, "CB")
    block(296, 1045, 104, "SEL")
    block(440, 1045, 110, "HXW  вода")
    block(440, 1103, 110, "HX  резерв")
    block(610, 1045, 70, "FT")
    filter_(735, 1065, "F2")
    block(808, 1045, 104, "T0  слив")
    block(320, 1178, 97, "BAL")
    filter_(475, 1198, "FK")
    block(560, 1178, 82, "FTK")
    label(936, 1042, "HXW: 126,4 л/мин масла · 72 л/мин воды")
    label(936, 1064, "HX: вентилятор и съёмная сетка")
    label(936, 1086, "Выбор режима только на останове")
    label(937, 1186, "10 л/мин, 3 мкм(c), β ≥ 200")
    label(937, 1207, "Сигнал загрязнения по Δp")
    label(40, 1285, "Водяная сторона HXW", 23)
    path("M154 1331 H185 M265 1331 H300 M386 1331 H420 M500 1331 H540 M661 1331 H706")
    block(40, 1311, 114, "WS 30 °C")
    block(185, 1311, 80, "WF")
    block(300, 1311, 86, "WV НЗ")
    block(420, 1311, 80, "QW")
    block(540, 1311, 121, "HXW  вода")
    block(706, 1311, 100, "WR")
    label(836, 1328, "72 л/мин из 150 доступных")
    label(836, 1351, "Сетчатый фильтр и сервисный слив")

    label(40, 1412, "Узел PRI  ·  261 л/мин на входе", 23)
    path("M128 1490 H213 M213 1460 V1522 M213 1460 H282 M469 1460 H612 M213 1522 H282 M469 1522 H612")
    path("M231 1460 V1429 H508 V1492 H488 V1522 M493 1460 V1441 H522 V1492", True)
    for x, y in ((213, 1490), (231, 1460), (493, 1460)):
        joint(x, y)
    block(40, 1470, 88, "PRI.P")
    block(282, 1440, 187, "Hengli 2FRM16")
    block(282, 1502, 187, "ISO 7368 DN25")
    label(537, 1488, "Δp CF")
    block(612, 1440, 177, "CF  ·  155,4 л/мин")
    block(612, 1502, 177, "EF  ·  остаток")
    label(821, 1467, "Δp A→B = 12 бар в расчёте")
    label(821, 1527, "Крышка и коммутация по КД")
    return "\n".join(svg)


def make_svg():
    drawing = BASE.with_suffix(".svg").read_text(encoding="utf-8")
    main = drawing[drawing.index(">") + 1:drawing.rindex("</svg>")]
    main = (main.replace("37 кВт S1", "ESQ B35 · 37 кВт")
            .replace("PC · подбор открыт", "PRI · DN25/2FRM16"))
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="1245" height="1580" viewBox="0 0 1245 1580" role="img">\n'
           '<rect width="1245" height="1580" fill="white"/>\n'
           + main + auxiliary_svg() + '\n</svg>\n')
    ET.fromstring(svg)
    (WORK / "circuit.svg").write_text(svg, encoding="utf-8")


if __name__ == "__main__":
    make_yaml()
    make_svg()
