
"""Draw the ISO 1219 functional circuit using named cross-sheet connections."""
from collections import defaultdict
from html import escape
from math import ceil

from release import CIRCUIT, DESIGN
from round2_cycle import read_yaml

WIDTH = 1480
COLS = 3
COLUMN_WIDTH = 465
CARD_HEIGHT = 145
SYMBOLS = {
    "motor": '<circle r="17"/><text class="letter" y="5">M</text>',
    "fixed_pump": '<circle r="17"/><path d="M-6 3L6 3L0-8Z" class="solid"/>',
    "variable_pump": '<circle r="17"/><path d="M-6 3L6 3L0-8Z" class="solid"/>'
                     '<path d="M-22 22L22-22m-9 1l9-1-1 9"/>',
    "filter": '<path d="M-21 0L0-16L21 0L0 16Z"/><path d="M0-16V16" stroke-dasharray="2 3"/>',
    "cooler": '<path d="M-21 0L0-16L21 0L0 16Z M-7 4l8-16m2 5l-1-5-5 2 m2 10l8-16m2 5l-1-5-5 2"/>',
    "check_valve": '<path d="M-20 0h9l8-7m-8 7l8 7M6 0h14"/><circle cx="2" r="4"/>',
    "pilot_check": '<path d="M-20 0h9l8-7m-8 7l8 7M6 0h14M2 4v14" stroke-dasharray="0"/>'
                   '<circle cx="2" r="4"/>',
    "cylinder": '<rect x="-24" y="-13" width="44" height="26"/><path d="M-3-13v26m0-13h33M-17 13v8m28-8v8"/>',
    "accumulator": '<rect x="-11" y="-19" width="22" height="38" rx="11"/>'
                   '<path d="M-11 1h22M0 19v7"/>',
    "reservoir": '<path d="M-22-12v26h44v-26M-22 1h44M-10-17V7m18-24V7"/>',
    "pressurized_tank": '<rect x="-22" y="-15" width="44" height="30" rx="2"/>'
                        '<path d="M-22 1q11-9 22 0t22 0 M0-15v-8M0 15v8"/>',
    "gas_source": '<path d="M-9 17v-27q0-6 9-6t9 6v27z M0-16v-6h5"/>',
    "flow_sensor": '<circle r="14"/><path d="M-19 0h38m-16-5l5 5-5 5"/>',
    "pressure_sensor": '<circle r="13"/><path d="M-6 6l11-13m-4 2l4-2v5M0 13v8"/>',
    "position_sensor": '<rect x="-16" y="-10" width="32" height="20"/><path d="M-21 0h6M17 0h7M-6 6L6-6"/>',
    "controller": '<rect x="-17" y="-12" width="34" height="24"/><path d="M-25 0h8m34 0h8M-9 6L-3 1 1 4 9-6"/>',
    "orifice": '<path d="M-24 0h48m-29-8q7 8 0 16m10-16q-7 8 0 16"/>',
    "pipe": '<path d="M-24 0h48"/>',
    "boundary": '<path d="M-24 0H24M-18-8V8M18-8V8"/>',
    "temperature_sensor": '<circle r="13"/><path d="M0-9V8m-5-13h10M0 13v8"/>',
    "manual_isolation": '<path d="M-23 0h8l30-9v18L-15-9v18L15 0h8M0 0v-12m-7 0h14"/>',
    "deaerator": '<path d="M-18-11h36v22h-36zM-18 0h36"/><circle cx="-7" cy="-5" r="2"/>'
                  '<circle cx="3" cy="-7" r="1.5"/>',
    "safety_block": '<rect x="-23" y="-13" width="46" height="26" stroke-dasharray="4 3"/>'
                    '<path d="M-23 0h46M-8-5L2 5v-10L-8 5z M13 0v13"/>',
}
SYMBOLS["pilot_operated_check"] = (
    '<path d="M-20 0h9l8-7m-8 7l8 7M6 0h14M0-4v-18"/><circle cx="0" r="4"/>'
)
SYMBOLS["diagnostic"] = SYMBOLS["controller"]
VALVE_TYPES = {
    "proportional_2_2", "poppet_2_2", "directional_4_3", "directional_3_2", "spool_4_2", "pressure_relief",
    "unloader", "pressure_reducing", "level_valve", "load_hold",
}
COLORS = {
    "pressure": "#a41f38", "work": "#a05813", "tank": "#236c8e", "prefill": "#116b6c",
    "pilot": "#714399", "drain": "#586473", "suction": "#2e6472",
    "cooling": "#2d7250", "gas": "#77682b", "water": "#1a527f",
}
LEGEND = {
    "pressure": "напор", "work": "рабочая", "tank": "слив", "prefill": "наполнение", "pilot": "пилот",
    "drain": "дренаж", "suction": "всасывание", "cooling": "охлаждение", "gas": "газ", "water": "вода",
}


def txt(x, y, label, css="", anchor="start"):
    return (f'<text x="{x}" y="{y}" class="{css}" text-anchor="{anchor}">'
            f'{escape(str(label))}</text>')


def valve_symbol(kind, default_state):
    if kind == "spool_4_2":
        return ('<path d="M-24-10h48v20h-48zM0-10v20M-19 6l13-12m-4 0h4v4M-19-6l13 12'
                'M7 6V-6m-3 3l3-3 3 3M18-6V6m-3-3l3 3 3-3M24 0h5l2-4 3 8 3-8 3 4h4"/>')
    if kind == "directional_4_3":
        return ('<path d="M-27-9h54v18h-54zM-9-9v18M9-9v18M-9-4h5m-5 8h5m8-8h5m-5 8h5'
                'M-23 4l10-8m-4 0h4v4M-23-4l10 8m-4 0h4v-4'
                'M13 4V-4m-3 3l3-3 3 3M21-4v8m-3-3l3 3 3-3"/>')
    if kind in {"pressure_relief", "pressure_reducing"}:
        return ('<path d="M-11-10H11v20h-22zM-7 0H7M2-4l5 4-5 4M11 0h5l2-4 3 8 3-8 3 4h4"/>'
                '<path d="M-9 10v7h-13V0h11" stroke-dasharray="3 2"/>')
    if kind == "directional_3_2":
        return ('<path d="M-22-9h44v18h-44zM0-9v18M-16 4l10-8m-4 0h4v4'
                'M6-4l10 8m-4 0h4v-4M12 9v7"/>')
    blank = '<path d="M-16 0h10m-5-3v6"/>'
    flow = '<path d="M5 0h12m-4-4l4 4-4 4"/>'
    if default_state == "open":
        blank = '<path d="M6 0h10m-5-3v6"/>'
        flow = '<path d="M-17 0h12m-4-4l4 4-4 4"/>'
    proportional = '<path d="M-25 12l50-24m-8 0h8l-3 7"/>' if kind == "proportional_2_2" else ""
    return '<path d="M-22-9h44v18h-44zM0-9v18m22-9h4l2-3 3 6 3-3h3"/>' + blank + flow + proportional


def card(x, y, unit, item, lines):
    center_x, center_y = x + 232, y + 84
    title = f'{unit} · {item["label"]}'
    description = f'{item["series"]} · {item["size"]}'
    default = item.get("default_state")
    limits = []
    if default == "open":
        limits.append("НО")
    elif default == "bleed":
        limits.append("НО сброс ГА")
    if item["Q_L_min"]:
        limits.append(f'Q {item["Q_L_min"]:g} л/мин')
    if item["p_design_bar"] is not None:
        limits.append(f'p {item["p_design_bar"]:g} бар')
    if setpoints := item.get("setpoint"):
        limits.extend(f"{val:g} {unit_name}" for key, val in setpoints.items()
                      for unit_name in [("кВт" if key.endswith("_kW") else "бар")]
                      if key in {"shaft_kW", "oil_gauge_bar", "relief_bar", "accumulator_bar",
                                 "maximum_actual_trip_bar", "max_inlet_at_design_flow_bar"})
    if len(description) > 69:
        description = description[:68].rstrip() + "…"
    out = [f'<g id="element-{unit}"><title>{escape(title)} · {escape(item.get("note", ""))}</title>',
           f'<rect x="{x}" y="{y}" width="449" height="{CARD_HEIGHT - 8}" rx="7" class="card"/>',
           txt(x + 12, y + 21, title, "element"),
           txt(x + 12, y + 40, description, "detail"),
           txt(x + 12, y + 124, "   ·   ".join(limits), "detail")]
    if item["type"] in VALVE_TYPES:
        symbol = valve_symbol(item["type"], item.get("default_state"))
    else:
        symbol = SYMBOLS[item["type"]]
    out.append(f'<g transform="translate({center_x} {center_y})" class="symbol">{symbol}</g>')
    ports = list(item["ports"].items())
    left = ceil(len(ports) / 2)
    for index, (port, line) in enumerate(ports):
        is_left = index < left
        pos = index if is_left else index - left
        dx = -1 if is_left else 1
        count = left if is_left else len(ports) - left
        step = min(15, 68 / max(1, count - 1))
        pin_y = center_y + (pos - (count - 1) / 2) * step
        label_x = center_x + dx * 119
        icon_pin_x = center_x + dx * 37
        line_pin_x = center_x + dx * 112
        color = COLORS[lines[line]["kind"]]
        dashed = ' stroke-dasharray="4 3"' if lines[line]["kind"] in {"pilot", "drain", "gas"} else ""
        out.append(f'<path d="M{icon_pin_x} {pin_y:g}H{line_pin_x}" stroke="{color}"{dashed}/>')
        out.append(f'<circle cx="{line_pin_x}" cy="{pin_y:g}" r="3" fill="white" stroke="{color}"/>')
        out.append(f'<a href="#line-{line}">')
        out.append(txt(label_x, pin_y + 4, f"{port} · {line}", "port", "end" if is_left else "start"))
        out.append("</a>")
    if "sensor" in item:
        out.append(txt(x + 437, y + 124, item["sensor"], "detail", "end"))
    out.append("</g>")
    return out


def cooling_sheet(elements, y):
    """Draw the oil, bypass, air-option and independent water paths."""
    out = [f'<rect x="25" y="{y}" width="{WIDTH - 50}" height="365" rx="9" class="panel"/>',
           txt(45, y + 31, "Охлаждение · подача CP / возврат CF", "section")]
    top_y = y + 80
    air_y = y + 199
    water_y = y + 291
    bypass_y = y + 246

    def trace(path, kind="cooling"):
        out.append(f'<path d="{path}" fill="none" stroke="{COLORS[kind]}" stroke-width="2"/>')

    def node(tag, x, y_pos):
        item = elements[tag]
        kind = item["type"]
        symbol = (valve_symbol(kind, item.get("default_state")) if kind in VALVE_TYPES
                  else SYMBOLS[kind])
        # Symbols sit over the routes. Their ports connect at the black stubs.
        out.append(f'<a href="#element-{tag}"><g transform="translate({x} {y_pos})">'
                   f'<title>{escape(item["label"])}</title><rect x="-32" y="-22" width="64" height="44" fill="#f2f6f8"/>'
                   f'<g class="symbol">{symbol}</g></g>{txt(x, y_pos - 23, tag, "port", "middle")}</a>')

    trace(f"M70 {top_y}H1400")
    trace(f"M255 {top_y}V{air_y}H1010V{top_y}")
    trace(f"M540 {air_y}V{air_y - 52}H840V{air_y}")
    trace(f"M225 {top_y}V{bypass_y}H1210V{top_y}")
    trace(f"M639 {top_y + 19}V{top_y + 34}H1350V{water_y}H1382", "water")
    trace(f"M90 {water_y}H580V{top_y + 19}H601", "water")
    for x, y_pos in ((225, top_y), (255, top_y), (540, air_y), (840, air_y),
                     (1010, top_y), (1210, top_y)):
        out.append(f'<circle cx="{x}" cy="{y_pos}" r="3.5" fill="{COLORS["cooling"]}"/>')
    for tag, x, y_pos in (
        ("T0", 70, top_y), ("PC", 157, top_y), ("WCP", 390, top_y),
        ("GL", 620, top_y), ("WCF", 800, top_y), ("FT", 1110, top_y),
        ("CD", 1300, top_y), ("T0", 1400, top_y), ("CB", 550, bypass_y),
        ("ACP", 345, air_y), ("CAPA", 460, air_y), ("E1", 625, air_y - 52),
        ("FT1", 760, air_y - 52), ("E2", 625, air_y), ("FT2", 760, air_y),
        ("CAPB", 900, air_y), ("ACF", 973, air_y),
        ("WF", 190, water_y), ("WV", 350, water_y), ("WFT", 480, water_y),
    ):
        node(tag, x, y_pos)
    # Separate WI/WO ports on the bottom of the same heat exchanger.
    trace(f"M601 {top_y + 23}V{top_y + 12}H606", "water")
    trace(f"M639 {top_y + 23}V{top_y + 12}H634", "water")
    for x, y_pos, label in ((265, top_y - 11, "CP / TT"), (1021, top_y - 11, "CF"),
                            (1218, top_y - 11, "CT"), (72, water_y + 19, "W-IN"),
                            (1348, water_y + 19, "W-OUT")):
        out.append(txt(x, y_pos, label, "detail"))
    out.append(txt(45, y + 337,
                   "Вода: WCP/WCF открыты. Воздух: ACP/ACF и CAPA/CAPB открыты. Переключение при останове и сбросе давления.", "detail"))
    return out


def render(circuit):
    elements, lines = circuit["elements"], circuit["lines"]
    sections = defaultdict(list)
    line_ports = defaultdict(list)
    for unit, item in elements.items():
        sections[item["section"]].append((unit, item))
        for port, line in item["ports"].items():
            line_ports[line].append((unit, port))

    panels = decompression_sheet(circuit, 141) + pilot_sheet(390) + cooling_sheet(elements, 695)
    y = 1075
    for key, name in circuit["sections"].items():
        members = sections[key]
        section_height = 53 + ceil(len(members) / COLS) * CARD_HEIGHT
        panels.append(f'<rect x="25" y="{y}" width="{WIDTH - 50}" height="{section_height}" rx="9" class="panel"/>')
        panels.append(txt(45, y + 31, name, "section"))
        for index, (unit, item) in enumerate(members):
            row, col = divmod(index, COLS)
            panels.extend(card(45 + col * COLUMN_WIDTH, y + 46 + row * CARD_HEIGHT, unit, item, lines))
        y += section_height + 15

    y += 14
    panels.append(txt(45, y, "Линии и подключения", "section"))
    y += 29
    for name, item in lines.items():
        tags = [f"{unit}.{port}" for unit, port in line_ports[name]]
        panels.append(f'<g id="line-{name}">')
        panels.append(f'<rect x="45" y="{y - 16}" width="1379" height="25" rx="4" fill="#edf2f5"/>')
        panels.append(txt(56, y, name, "element"))
        panels.append(txt(144, y, f'{LEGEND[item["kind"]]} · DN {item["DN_mm"]:g} · '
                                  f'{item["Q_L_min"]:g} л/мин · {item["p_design_bar"]:g} бар', "detail"))
        y_start = y
        for index in range(0, len(tags), 10):
            chunk = tags[index:index + 10]
            if index:
                y += 20
            panels.append(txt(503, y, "  ·  ".join(chunk), "detail"))
        panels.append("</g>")
        y = max(y + 31, y_start + 31)
    head = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {y + 20}" width="{WIDTH}" role="img" '
        'aria-labelledby="svg-title">',
        '<title id="svg-title">T-2.9g · Принципиальная гидросхема A</title>',
        '<style>text{font-family:Arial,sans-serif;fill:#182b39}.header{font-size:32px;font-weight:bold}'
        '.section{font-size:20px;font-weight:bold}.element{font-size:15px;font-weight:bold}'
        '.detail{font-size:12px;fill:#455669}.port{font-size:12px;font-weight:bold}'
        '.panel{fill:#f2f6f8;stroke:#cbd7de}.card{fill:#fff;stroke:#dce5ea}'
        '.symbol{fill:none;stroke:#192e3a;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round}'
        '.solid{fill:#192e3a}.letter{fill:#192e3a;stroke:none;text-anchor:middle;font-size:12px;font-weight:bold}'
        'a:hover .port{text-decoration:underline}</style>',
        f'<rect width="{WIDTH}" height="{y + 20}" fill="#fff"/>',
        txt(30, 46, "T-2.9g · Принципиальная гидросхема A", "header"),
        txt(31, 72, "ISO 1219-1/-2, упрощённые символы. Одинаковая метка линии соединяет порты. Нажмите метку для просмотра подключений.", "detail"),
    ]
    cursor = 32
    for key, label in LEGEND.items():
        dash = ' stroke-dasharray="4 3"' if key in {"pilot", "drain", "gas"} else ""
        head.extend([f'<path d="M{cursor} 105h22" stroke="{COLORS[key]}" stroke-width="2"{dash}/>',
                     txt(cursor + 28, 109, label, "detail")])
        cursor += len(label) * 8 + 54
    return "\n".join([*head, *panels, "</svg>", ""])


def pilot_sheet(y):
    """Show the hydraulic branches around X and the two ZSF work ports."""
    panels = [
        f'<rect x="25" y="{y}" width="{WIDTH-50}" height="290" rx="9" class="panel"/>',
        txt(45, y + 32, "ZSF NG100 D00 · Пилот X и прямой тракт к полости ГЦ", "section"),
        '<defs><marker id="pilot-end" markerWidth="8" markerHeight="8" refX="6" refY="4" orient="auto">'
        '<path d="M0 0 8 4 0 8z" fill="#714399"/></marker></defs>',
    ]
    top = y + 118

    def line(path, color, arrow=False):
        marker = ' marker-end="url(#pilot-end)"' if arrow else ""
        return f'<path d="{path}" fill="none" stroke="{color}" stroke-width="2"{marker}/>'

    for start, end in ((87, 170), (222, 329), (385, 494), (564, 674),
                       (674, 750), (809, 885), (885, 1000)):
        panels.append(line(f"M{start} {top}H{end}", COLORS["pilot"], end in {170, 329, 494, 674, 1000}))
    panels.extend([
        line(f"M674 {top}v57h76m59 0h76v-57", COLORS["pilot"]),
        line(f"M750 {top+57}h-48", COLORS["pilot"], True),
        line(f"M530 {top+19}v65h108", COLORS["drain"]),
        line(f"M1000 {top}h81", COLORS["pilot"], True),
        line(f"M1028 {top}v79", COLORS["pilot"]),
        *(f'<circle cx="{x}" cy="{top}" r="3" fill="{COLORS["pilot"]}"/>' for x in (674, 885, 1028)),
        line(f"M924 {top+100}h80m48 0h95", COLORS["prefill"]),
        txt(65, top - 10, "X150", "port"),
        txt(531, top + 77, "T", "detail", "middle"),
        txt(649, top + 87, "DZX → T0", "port"),
        txt(944, top - 10, "XZC", "detail"),
        txt(1092, top + 5, "PTZX", "port"),
        txt(968, top + 96, "A", "detail"),
        txt(1091, top + 96, "B", "detail"),
        txt(915, top + 104, "TF/PF", "port", "end"),
        txt(1156, top + 104, "Полость A ГЦ", "port"),
        txt(1156, top + 124, "MA → торцевой блок", "detail"),
        txt(55, y + 263, "Подача XZR → Ø1,0 → XZV → CZX → X. При потере питания X → Ø1,35 → XZV → T0.", "detail"),
        txt(55, y + 280, "PTA/PTB ≤ 3 бар и конец unload разрешают подачу. ZSO разрешает возврат. ZSC разрешает набор давления.", "detail"),
    ])
    for x, ypos, tag, label, kind in (
        (196, top, "XZR", "145 бар", "pressure_reducing"),
        (357, top, "OXO", "Ø1,0 · P", "orifice"),
        (529, top, "XZV", "4WE6 D", "spool_4_2"),
        (780, top, "CZX", "Подача в X", "check_valve"),
        (780, top + 57, "OXC", "Ø1,35 · Сброс", "orifice"),
        (1028, top + 100, "ZSF", "", "pilot_operated_check"),
    ):
        symbol = SYMBOLS.get(kind) or valve_symbol(kind, "vent")
        panels.extend((f'<g transform="translate({x} {ypos})" class="symbol">{symbol}</g>',
                       txt(x, ypos - 23, tag, "port", "middle"),
                       txt(x, ypos + 31, label, "detail", "middle")))
    return panels


def decompression_sheet(circuit, y):
    elements, lines = circuit["elements"], circuit["lines"]
    return [
        f'<rect x="25" y="{y}" width="{WIDTH-50}" height="228" rx="9" class="panel"/>',
        txt(45, y + 32, "Декомпрессия · открытый БД у крышки", "section"),
        *[txt(x, y + 91, label, "port", "middle") for x, label in (
            (100, "CYM.A"), (255, "MD · NG32"), (423, f"D1 · {lines['D1']['length_m']*1000:g} мм"),
            (582, "OR8 · Ø9,50 +0,02"), (757, f"DFBD · {elements['DFBD']['length_m']*1000:g} мм"),
            (927, "БД · отбойник"), (1103, "GDBD · 54 × 1"), (1300, "T0.GD · дегазация"))],
        f'<path d="M100 {y+104}H907M947 {y+119}H1300" stroke="{COLORS["tank"]}" stroke-width="2"/>',
        f'<path d="M907 {y+101}v32h40v-32M907 {y+114}h40m-20-13v-34" class="symbol"/>',
        txt(927, y + 59, "BDBR · сапун и фильтр", "detail", "middle"),
        txt(1300, y + 143, "ввод ниже min T0", "detail", "middle"),
        txt(45, y + 171, "RV0 → TRF DN50 (265 л/мин) → T0.E", "port"),
        txt(540, y + 171, "PX → XV   ·   PXA → XVA   ·   независимые секции", "port"),
        txt(45, y + 204, "T-2.3 · дно БД выше max T0 на 300 мм и более · уклон не менее 3 % · вентиляция нисходящего конца", "detail"),
    ]


def generate(circuit=None):
    document = read_yaml(CIRCUIT) if circuit is None else circuit
    (DESIGN / "T-2.9g_circuit.svg").write_text(render(document), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    generate()
