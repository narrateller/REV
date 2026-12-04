"""Generate the axial section from the round 2 dimensions."""

import json
from pathlib import Path
from xml.etree import ElementTree as ET


HERE = Path(__file__).resolve().parent


def section(stack):
    svg = ET.Element('svg', xmlns='http://www.w3.org/2000/svg', viewBox='0 0 1260 632',
                     role='img', aria_label='Осевой разрез T-1.9e, положения Home и предел хода')
    ET.SubElement(svg, 'rect', width='1260', height='632', fill='#fff')
    f = stack['fixed']

    def write(x, y, label, size=14):
        ET.SubElement(svg, 'text', {'x':str(x), 'y':str(y), 'font-size':str(size),
                                    'font-family':'sans-serif', 'fill':'#182c36'}).text = label

    def solid(interval, OD, ID, y, color):
        x = 650 + .63*interval[0]
        width = .63*(interval[1]-interval[0])
        for base, height in ((y-.34*OD/2,.34*(OD-ID)/2), (y+.34*ID/2,.34*(OD-ID)/2)) if ID else ((y-.34*OD/2,.34*OD),):
            ET.SubElement(svg, 'rect', x=str(x), y=str(base), width=str(width), height=str(height),
                          fill=color, stroke='#314b56', **{'stroke-width':'.75'})

    write(36,36,'T-1.9e · круг 2 · соосный быстрый привод',22)
    write(36,62,'X = 0 на внутренней плоскости задней плиты. Оранжевые детали движутся.')
    for (pose, title), y in zip((('home','Home'),('installed_end','Предел · 396 мм')), (218,440), strict=True):
        p = stack['poses'][pose]
        write(36,y-111,title,17)
        ET.SubElement(svg,'line', x1='36',y1=str(y),x2='1170',y2=str(y),stroke='#a0a0a0',
                      **{'stroke-dasharray':'4 5'})
        solid(f['rear_plate_X_mm'],640,f['rear_plate_bore_mm'],y,'#d3d9dd')
        solid(f['front_plate_X_mm'],640,65,y,'#d3d9dd')
        solid(f['chamber_X_mm'],195,60,y,'#d3d9dd')
        solid(f['main_bottom_cover_X_mm'],f['main_cap_OD_mm'],0,y,'#a4c2cf')
        solid(f['main_bore_X_mm'],f['neck_OD_mm'],f['main_bore_mm'],y,'#a4c2cf')
        solid(f['main_gland_X_mm'],f['main_cap_OD_mm'],f['nose_guide_ID_mm'],y,'#a4c2cf')
        solid(f['neck_X_mm'],f['neck_OD_mm'],f['neck_ID_mm'],y,'#a4c2cf')
        solid(f['main_collar_X_mm'],f['main_collar_OD_mm'],f['neck_OD_mm'],y,'#9bd0af')
        solid(p['piston_X_mm'],f['main_bore_mm']-1,f['fast_bore_mm'],y,'#dfb084')
        solid([p['piston_X_mm'][1],p['fast_advance_oil_X_mm'][1]],f['main_rod_OD_mm'],f['fast_bore_mm'],y,'#dfb084')
        solid([p['fast_advance_oil_X_mm'][1],p['rod_head_X_mm']],f['main_rod_OD_mm'],0,y,'#dfb084')
        solid(p['punch_body_X_mm'],59.6,0,y,'#dfb084')
        solid(f['fast_stem_X_mm'],f['fast_stem_OD_mm'],0,y,'#596e94')
        solid(f['fast_piston_X_mm'],f['fast_bore_mm'],0,y,'#596e94')
    for x, label in [(93,'Дно ГЦ'),(307,'Фиксированный поршень'),(539,'Задняя плита'),
                     (651,'Бурт'),(810,'Камера'),(1008,'Выдача')]:
        write(x,590,label)
    ET.indent(svg)
    return ET.tostring(svg, encoding='unicode')


data = json.loads((HERE/'stack_geometry.json').read_text(encoding='utf-8'))
(HERE/'section.svg').write_text(section(data)+'\n', encoding='utf-8')
