"""Generate the block-level concepts for both standard fast bores."""

from html import escape

from prepare import HERE, write


BLOCKS = {
    "M1": (40, 90, 154, 64, ["Электродвигатель", "37 кВт S1"]),
    "P1": (232, 90, 175, 64, ["AH180, регулятор", "мощности 38 кВт"]),
    "RV": (238, 256, 150, 60, ["Защита напора", "315 бар"]),
    "D": (485, 90, 200, 64, ["Распределение ГЦ", "напор A / регенерация"]),
    "PC": (485, 167, 200, 64, ["Приоритет подъёма", "PC · подбор открыт"]),
    "VR": (485, 256, 200, 60, ["Распределитель", "быстрой полости"]),
    "AUX": (485, 418, 200, 60, ["Башмак и шибер", "дозирование"]),
    "MD": (740, 167, 162, 68, ["MD + OR8", "предразгрузка A"]),
    "MF": (740, 40, 162, 60, ["Bell SVF-100", "подпитка и слив A"]),
    "MB": (740, 389, 162, 66, ["Подпитка и слив B", "обратный + сливной"]),
    "CYM": (975, 242, 222, 130, ["Главный ГЦ 280/200", "Быстрая полость 125/70", "Ход 396 мм"]),
    "TF": (975, 40, 222, 65, ["Сосуд наполнения TF", "65 л масла, 0,6 бар"]),
    "T0": (232, 533, 228, 67, ["Атмосферный бак T0", "всас P1 и слив"]),
}

# Polyline coordinates follow the same ports as the YAML. Junction circles
# designate branches. Crossing paths without circles are independent.
LINE_ROUTES = [
    ("M1", "P1", "drive", "M194 122 H232"),
    ("T0", "P1", "tank", "M260 533 H210 V143 H232"),
    ("P1", "D", "direct", "M407 122 H485"),
    ("P1", "RV", "pressure", "M445 122 V217 H313 V256"),
    ("RV", "T0", "tank", "M313 316 V533"),
    ("P1", "PC.P", "pressure", "M445 217 H485"),
    ("PC.EF", "D", "pressure", "M565 167 V154"),
    ("PC.EF", "VR", "pressure", "M565 231 V256"),
    ("PC.EF", "AUX.gate", "pressure", "M500 231 V247 H472 V430 H485"),
    ("PC.CF", "AUX.pre", "pressure", "M685 207 H716 V434 H685"),
    ("P1", "VR", "direct", "M445 217 V286 H485"),
    ("P1", "AUX.gate", "direct", "M445 286 V447 H485"),
    ("D", "CYM.A", "pressure", "M685 113 H930 V257 H975"),
    ("CYM.B", "D", "pressure", "M975 280 H929 V137 H685"),
    ("VR", "CYM.RA", "pressure", "M685 276 H714 V317 H975"),
    ("CYM.RB", "VR", "pressure", "M975 341 H699 V300 H685"),
    ("VR", "T0", "tank", "M503 316 V507 H351 V533"),
    ("AUX", "T0", "tank", "M545 478 V516 H395 V533"),
    ("TF", "MF", "tank", "M975 70 H902"),
    ("MF", "CYM.A", "tank", "M821 100 V113"),
    ("CYM.A", "MD", "pressure", "M802 113 V167"),
    ("MD", "T0", "tank", "M827 235 V505 H422 V533"),
    ("CYM.B", "MB", "tank", "M947 280 V420 H902"),
    ("MB", "TF", "tank", "M902 443 H1212 V75 H1197"),
]
LABELS = [
    (937, 250, "A"), (951, 275, "B"), (949, 312, "RA"), (949, 338, "RB"),
    (421, 111, "P"), (691, 198, "CF"), (571, 248, "EF"), (895, 488, "слив MD в T0"), (942, 423, "B"),
]
JUNCTIONS = ((445,122), (445,217), (445,286), (802,113), (821,113), (947,280))


def diagram(fast_bore_mm):
    variant = "a_std" if fast_bore_mm == 110 else "a_std.125"
    stem = f"circuit_a_std{fast_bore_mm}"
    nodes = {
        "M1": "Мотор 37 кВт S1.",
        "P1": "AH180 LR2G, регулятор мощности 38 кВт.",
        "RV": "DB315 главной линии, отдельная защита ветвей A и B в блоке ГЦ.",
        "D": "Распределение напора, удержание, переключение B→A и B→T0.",
        "PC": "Функциональный блок приоритета. CF питает подъём башмака, EF — главную ветвь и шибер. "
              "При действии PC прямые ветви заменяются выходами PC. Картридж и коммутация открыты.",
        "VR": "Распределение полостей быстрого хода RA/RB, мост регенерации и раздельный слив.",
        "MF": "Bell SVF-100 с принудительным открытием на слив.",
        "MB": "Подпитка штоковой полости и слив в TF через управляемую ветвь.",
        "MD": "Предразгрузка поршневой полости через MD и OR8 в T0.",
        "CYM": f"Главная ступень 280/200 и встроенная ступень {fast_bore_mm}/70, ход 396 мм.",
        "TF": "Наполнительный бак объёмом 85 л с 65 л масла.",
        "T0": "Атмосферный бак, раздельный циркуляционный контур охлаждения.",
        "AUX": "Башмак и шибер, управление штатными распределителями.",
    }
    phases = {
        "подвод": "VR питает RA/RB в регенерации, MF и MB держат главные полости на тракте TF.",
        "прессование": "VR разгружает быстрые полости. D соединяет B с A для регенерации, затем B со сливом.",
        "выдержка": "Главные полости заперты, отбор P1 минимальный.",
        "декомпрессия": "Поршневая полость A через MD и OR8 связана с T0.",
        "выталкивание": "VR питает ход вперёд, главная поршневая полость подпитывается из TF.",
        "возврат": "VR питает RB, A вытесняется через MF в TF, B подпитывается через MB. "
                   "Во время подъёма башмака PC отдаёт ему приоритет.",
    }
    write(HERE / f"{stem}.yaml",
          dict(variant=variant, status="STOP", scope="Блочная схема по принципам ISO 1219, рабочая гипотеза",
               nodes=nodes, lines=[dict(source=s,target=t,kind=k) for s,t,k,_ in LINE_ROUTES],
               phases=phases, direct_paths="Только вне фазы приоритета. В фазе приоритета выходы PC заменяют прямую подачу.",
               priority="Башмак → главный ГЦ → шибер. PC показан только как функция. Расчёт с 5 бар — чувствительность.",
               source=f"design/hydraulics/T-2.9g_circuit.yaml и calc/T-2.9h/params/params.{variant}.yaml"))
    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1245" height="642" viewBox="0 0 1245 642" role="img">',
        f'<title>A_std Ø{fast_bore_mm} — принципиальная схема, эскиз STOP</title>',
        '<defs><marker id="arrow" markerWidth="7" markerHeight="7" refX="5" refY="3" orient="auto" markerUnits="strokeWidth">'
        '<path d="M0 0L6 3L0 6Z" fill="#284254"/></marker></defs>',
        '<rect width="1245" height="642" fill="#fff"/>',
        '<text x="40" y="46" font-family="sans-serif" font-size="21" font-weight="bold" fill="#132f43">'
        f'A_std Ø{fast_bore_mm} · Главный гидроконтур · STOP</text>',
    ]
    colors = {"drive":"#667887","pressure":"#a93830","direct":"#a93830","tank":"#276f9d"}
    for _, _, kind, path in LINE_ROUTES:
        dash = ' stroke-dasharray="6 4"' if kind in {"drive", "direct"} else ""
        svg.append(f'<path d="{path}" fill="none" stroke="{colors[kind]}" stroke-width="2"{dash} marker-end="url(#arrow)"/>')
    for x,y in JUNCTIONS:
        svg.append(f'<circle cx="{x}" cy="{y}" r="3.1" fill="#a93830"/>')
    for id, (x,y,w,h,labels) in BLOCKS.items():
        if id == "CYM":
            labels = [labels[0], f"Быстрая полость {fast_bore_mm}/70", labels[2]]
        svg.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="5" fill="#f3f7fa" stroke="#284254" stroke-width="1.5"/>')
        for index,label in enumerate(labels):
            yy = y + h/2 + 5 + 19*(index-(len(labels)-1)/2)
            svg.append(f'<text x="{x+w/2}" y="{yy}" text-anchor="middle" font-family="sans-serif" '
                       f'font-size="14" fill="#132f43">{escape(label)}</text>')
    for x,y,label in LABELS:
        svg.append(f'<text x="{x}" y="{y}" font-family="sans-serif" font-size="12" fill="#132f43">{escape(label)}</text>')
    for x,k,label in ((520,"pressure","напор / рабочая линия"),(750,"tank","слив / подпитка"),(953,"drive","механический привод")):
        svg.append(f'<path d="M{x} 574h32" stroke="{colors[k]}" stroke-width="2"/>')
        svg.append(f'<text x="{x+40}" y="578" font-family="sans-serif" font-size="14" fill="#132f43">{label}</text>')
    svg.append('<text x="520" y="607" font-family="sans-serif" font-size="13" fill="#132f43">'
               'Красный пунктир · прямая подача вне фазы приоритета</text>')
    svg.append('</svg>')
    (HERE / f"{stem}.svg").write_text("\n".join(svg)+"\n", encoding="utf-8")


if __name__ == "__main__":
    for fast_bore_mm in (110, 125):
        diagram(fast_bore_mm)

