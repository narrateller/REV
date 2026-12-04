"""Check washer sensitivity around the candidate size with the unchanged v7 model."""

from copy import deepcopy
import json
from pathlib import Path
import sys

import yaml

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from ops.gates.cycle_model.decompression import pressure_decay
from ops.gates.cycle_model.decompression_hp import check_high_pressure
from ops.gates.cycle_model.decompression_lp import check_low_pressure

HERE = Path(__file__).resolve().parent


def load_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def main():
    inventory = load_json(HERE/'channels.json')
    cases = {}
    for density in (90, 160):
        suffix = '.160' if density == 160 else ''
        path = HERE.parent/f'params/params.a2-0_base{suffix}.yaml'
        cfg = yaml.safe_load(path.read_text(encoding='utf-8'))['cycle_model']
        base = load_json(ROOT/f'gates.t19e.baseline.{density}.json')['gates'][-1]['details']['decompression']
        volume = load_json(ROOT/f'gates.t19e.volume.{density}.json')['gates'][-1]['details']['decompression']
        oil = cfg['oil']
        process = cfg['process']
        nominal = cfg['decompression']
        d = next(row for row in nominal['path'] if row['kind']=='orifice')
        assert abs(volume['cap_volume_L']-base['cap_volume_L']-(inventory['cap_dead_L']-1.827318790368787))<1e-6
        binding = dict(density_kg_m3=oil['density_kg_m3'], cap_volume_m3=volume['cap_volume_L']/1e3,
                       bulk_modulus_Pa=oil['bulk_modulus_Pa'], p_start_bar=volume['p_start_bar'])
        stages = []
        for trial in (8.1,d['d_mm']-.02,d['d_mm'],d['d_mm']+.02):
            washer = deepcopy(nominal)
            next(row for row in washer['path'] if row['kind']=='orifice')['d_mm']=trial
            decay = pressure_decay(washer, **binding)
            hp, trace = check_high_pressure(washer, oil, decay)
            lp = check_low_pressure(washer['discharge'],oil,cfg['tank']['ambient_bar'],trace,
                                    process['unload_s']-process['valve_switch_s'])
            unload_s = process['valve_switch_s']+decay['t_to_eject_entry_s']
            stages.append(dict(orifice_mm=trial,unload_s=unload_s,dp_dt_bar_ms=hp['dp_dt_bar_ms'],
                               Q_peak_L_min=decay['Q_peak_L_min'],lp_pass=lp['passed'],
                               pass_all=unload_s<=process['unload_s'] and hp['flow_pass'] and hp['dp_dt_pass'] and lp['passed']))
        cases[density] = stages
    (HERE/'washer_sweep.json').write_text(json.dumps(cases,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')


if __name__=='__main__':
    main()
