"""Generate the closed set of input data for T-1.9e reproducibility checks."""

import json
from pathlib import Path
import sys

import yaml

from stack import area_mm2, stack


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0,str(HERE/'plate'))
sys.path.insert(0,str(HERE/'volume'))
from roark import plate_comparison
from oil import channel_geometry, volume


def read_yaml(path):
    return yaml.safe_load((ROOT/path).read_text(encoding='utf-8'))


def write_yaml(path, data):
    (HERE/path).write_text(yaml.safe_dump(data,allow_unicode=True,sort_keys=False),encoding='utf-8',newline='\n')


def write_json(path, data):
    (HERE/path).write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8',newline='\n')


def setting_trial(data, setting_kW):
    # T-1.9c/cycle.py: the combined shaft setting includes 2.6 kW for the auxiliary branches.
    pump = data['cycle_model']['pump']
    pump['main_shaft_limit_kW'] = setting_kW
    pump['pump_set'][0]['power_limit_kW'] = setting_kW
    pump['combined_shaft_limit_kW'] = setting_kW+2.6
    tolerance = (1+pump['torque_tolerance'])*pump['speed_ceiling_rpm']/pump['rated_motor_rpm']
    data['drive']['peak_kW'] = pump['combined_shaft_limit_kW']*tolerance


def prepare():
    base = read_yaml('calc/T-1.9d/a2-0_base.yaml')
    layout = read_yaml('design/layout.a20.yaml')
    stack_data = stack(layout,base)

    base_params = base['gate_params']['values']
    force_N = area_mm2(base_params['main_cylinder']['bore_mm'])*base_params['main_cylinder']['p_relief_bar']/10
    plate = plate_comparison(force_N,base)
    oil = volume(channel_geometry(stack_data,layout),stack_data,plate,base_params,layout,base)
    write_yaml('stack.yaml',stack_data)
    write_json('stack_geometry.json',stack_data)
    write_json('plate/results.json',plate)
    write_json('volume/channels.json',oil)
    (HERE/'params').mkdir(exist_ok=True)
    for suffix in ('','.160'):
        source = f'params.a2-0_base{suffix}.yaml'
        for name, d_mm in [(f'params.volume{suffix}.yaml',None),(f'params.orifice{suffix}.yaml',8.65),
                           (source,8.65)]:
            data = read_yaml(f'calc/T-1.9d/params/{source}')
            data['cycle_model']['oil']['cap_dead_L'] = oil['cap_dead_L']
            if d_mm is not None:
                next(row for row in data['cycle_model']['decompression']['path'] if row['kind']=='orifice')['d_mm'] = d_mm
            if name == source:
                setting_trial(data,38.0)
            write_yaml(f'params/{name}',data)
    return base,stack_data,plate,oil


if __name__ == '__main__':
    prepare()
