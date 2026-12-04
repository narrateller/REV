"""Replay the unchanged pressure-decay model at the new washer diameter."""

from copy import deepcopy
import json
from pathlib import Path
import sys

import yaml

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))

from ops.gates.cycle_model.decompression import pressure_decay
from ops.gates.cycle_model.decompression_hp import check_high_pressure
from ops.gates.cycle_model.decompression_lp import check_low_pressure


def main():
    here = Path(__file__).resolve().parent
    stages = {}
    for density in (90,160):
        suffix = '.160' if density == 160 else ''
        path = here.parent/'params'/f'params.a2-0_base{suffix}.yaml'
        cfg = yaml.safe_load(path.read_text(encoding='utf-8'))['cycle_model']
        nominal = cfg['decompression']
        oil = cfg['oil']
        source = f'gates.t19e.volume.{density}.json'
        step_volume = json.loads((ROOT/source).read_text(encoding='utf-8'))['gates'][-1]['details']['decompression']
        common = dict(density_kg_m3=oil['density_kg_m3'],cap_volume_m3=step_volume['cap_volume_L']/1000,
                      bulk_modulus_Pa=oil['bulk_modulus_Pa'],p_start_bar=step_volume['p_start_bar'])
        without_margin = deepcopy(nominal)
        without_margin['compliance_multiplier'] = 1
        full = pressure_decay(nominal,**common)
        unity = pressure_decay(without_margin,**common)
        hp,trace = check_high_pressure(nominal,oil,full)
        process = cfg['process']
        lp = check_low_pressure(nominal['discharge'],oil,cfg['tank']['ambient_bar'],trace,process['unload_s']-process['valve_switch_s'])
        stages[density] = dict(source=source,two=full,one=unity,hp=hp,lp=lp,
                               physical_min_unload_s=process['valve_switch_s']+full['t_to_eject_entry_s'],
                               unload_budget_s=process['unload_s'],
                               added_equivalent_L=full['cap_volume_L']*(nominal['compliance_multiplier']-1),
                               added_decay_ms=(full['t_to_eject_entry_s']-unity['t_to_eject_entry_s'])*1000)
    (here/'decompression.json').write_text(json.dumps(stages,indent=2,ensure_ascii=False)+'\n',encoding='utf-8',newline='\n')


if __name__ == '__main__':
    main()
