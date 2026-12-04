"""Rebuild engineering outputs twice and verify the two gate runs at each step."""

import ast
from hashlib import sha256
from math import isclose
import os
import subprocess
import sys

from publish import REL, ROOT, allowed_param_diff, load_json, proof_files, root_json
from prepare import read_yaml
from stack import area_mm2


HERE = ROOT / REL
FREECAD = os.environ.get('REV_FREECADCMD','E:/Tools/FreeCAD-1.1/bin/freecadcmd.exe')


def call(args, timeout=90):
    subprocess.run(args, cwd=ROOT, check=True, timeout=timeout, env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1'))


def hashes(paths):
    return {path.relative_to(ROOT).as_posix():sha256(path.read_bytes()).hexdigest() for path in paths}


def main():
    protected = [ROOT/'ops/criteria/design_criteria.yaml',*sorted((ROOT/'ops/gates').rglob('*.py'))]
    initial = hashes(protected)
    for path in HERE.rglob('*.py'):
        ast.parse(path.read_text(encoding='utf-8-sig'),filename=str(path))
    checked = [HERE/'results.json',HERE/'volume/cad_results.json',HERE/'volume/decompression.json',
               HERE/'volume/washer_sweep.json',HERE/'stack.yaml',HERE/'a2-0_base.yaml',HERE/'mass_tree.json',
               HERE/'mass_reserves.yaml',HERE/'estimate.yaml',HERE/'bom.yaml',HERE/'section.svg',
               ROOT/'metrics.json',ROOT/'report.md',*sorted(ROOT.glob('gates.t19e.*.json'))]
    runs = []
    for _ in range(2):
        call([sys.executable,'-B',f'{REL}/prepare.py'])
        call([sys.executable,'-B',f'{REL}/section.py'])
        call([FREECAD,'--user-cfg',str(HERE/'replay/freecad.cfg'),f'{REL}/volume/freecad_check.py'])
        call([sys.executable,'-B',f'{REL}/volume/decompression_replay.py'])
        call([sys.executable,'-B',f'{REL}/volume/washer_sweep.py'])
        call([sys.executable,'-B',f'{REL}/publish.py'])
        runs.append(hashes(checked))
    assert runs[0]==runs[1], 'Engineering results changed on replay'
    assert hashes(protected)==initial
    assert allowed_param_diff(), 'Gate inputs changed outside the three authorised settings'
    data, metrics = load_json(f'{REL}/results.json'),load_json('metrics.json')
    assert metrics==data['metrics']
    cases = proof_files(data['cycle'])
    assert len(cases)==8 and all(case['identical'] for case in cases.values())
    # The already-paired T-1.9d baseline was replayed once again with no input changes.
    baseline_fresh = {}
    for name, receipt in cases.items():
        stage, density = name.split('.')
        passes = (1,) if stage=='baseline' else (1,2)
        for run in passes:
            raw = HERE/'replay'/f'{name}.{run}.json'
            assert sha256(raw.read_bytes()).hexdigest()==receipt['sha256'][run-1], (name,run)
        if stage=='baseline':
            baseline_fresh[density] = receipt['sha256'][0]
    assert metrics['max_common_volume_mm3']<=1e-6
    assert set(data['geometry']['common_volume_mm3'])=={'home','press_end','eject','installed_end'}
    assert data['geometry']['volume']['method_delta_pct']<=2
    oil = data['volume']
    assert isclose(oil['cap_dead_L'], oil['V_comp_L']+oil['V_out_L']+oil['cylinder_dead_L'])
    assert isclose(data['mass']['total_kg'],sum(sum(group.values()) for group in data['mass']['items'].values()))
    assert data['mass']['total_kg']<=4300
    assert len([row for row in data['reserves']['rows'] if not row['requires_D']])>=8
    f = data['stack']['fixed']
    assert isclose(area_mm2(f['main_bore_mm'])-area_mm2(f['fast_stem_OD_mm']),area_mm2(f['effective_main_bore_mm']))
    assert isclose(area_mm2(f['main_bore_mm'])-area_mm2(f['main_rod_OD_mm']),
                   area_mm2(f['effective_main_bore_mm'])-area_mm2(f['effective_main_rod_mm']))
    for density in ('90','160'):
        suffix = '.160' if density=='160' else ''
        base = read_yaml(f'calc/T-1.9d/params/params.a2-0_base{suffix}.yaml')
        parent_cap_L = base['cycle_model']['oil']['cap_dead_L']
        ref = load_json(f'gates.t19e.baseline.{density}.json')['gates'][-1]['details']['decompression']['cap_volume_L']
        for stage in ('volume','orifice','setting'):
            current = load_json(f'gates.t19e.{stage}.{density}.json')['gates'][-1]['details']['decompression']
            # Demand that each report reflects the final geometry rather than a previous
            # trial with the same params pathname. Press travel can vary by time step.
            calc_vol_L = current['cap_volume_L']
            assert isclose(calc_vol_L-ref, oil['cap_dead_L']-parent_cap_L, abs_tol=.01), (density,stage,calc_vol_L)
        candidate = data['cycle']['setting']['by_density'][density]
        assert candidate['gates']['G-PFACE']==candidate['gates']['G-DOSE']=='PASS'
        if candidate['gates']['G-CYCLE']=='PASS':
            assert candidate['rms_kW']<=32 and candidate['peak_kW']<=45 and candidate['installed_kW']<=41.2
            assert candidate['motor_kW']==37
            assert candidate['hp_dp_dt_pass'] and candidate['hp_flow_pass'] and candidate['lp_pass']
    enc = {}
    for name in ('report.md','metrics.json'):
        content = (ROOT/name).read_text(encoding='utf-8')
        enc[name] = dict(encoding='utf-8', question_mark_pairs=content.count('?'*2),
                         replacement_characters=content.count('\ufffd'))
        assert enc[name]['question_mark_pairs']==enc[name]['replacement_characters']==0
    contents = (ROOT/'report.md').read_text(encoding='utf-8')
    first = contents.split('## Стек и силовой путь',1)[0].rstrip().splitlines()
    assert first[0]=='## Итог' and len(first)<=12
    for value in metrics['acceptance'].values():
        assert any(value['value'] in line and value['limit'] in line and
                   line.endswith('| PASS |' if value['pass'] else '| FAIL |') for line in first)
    immutable = ['ops','design','cad','docs','DECISIONS.md','AGENTS.md','PLAN.md','CLAUDE.md',
                 'calc/T-1.9','calc/T-1.9d','calc/T-1.9c','calc/T-2.10']
    scope = subprocess.run(['git','-c','filter.lfs.process=','-c','filter.lfs.clean=','-c','filter.lfs.required=false',
                            'diff','--name-only','HEAD','--',*immutable],cwd=ROOT,check=True,capture_output=True,text=True)
    assert not scope.stdout.strip(), scope.stdout
    other = subprocess.run(['git','ls-files','--others','--exclude-standard'],cwd=ROOT,
                            check=True,capture_output=True,text=True)
    assert all(p in {'TASK.md','report.md','metrics.json','self_check.json'} or p.startswith('calc/T-1.9e/')
               or (p.startswith('gates.t19e.') and p.endswith('.json')) for p in other.stdout.splitlines())
    root_json('self_check.json',dict(status='PASS',engineering_status=metrics['status'],criteria_version=7,
               criteria_sha256=initial['ops/criteria/design_criteria.yaml'],
               reproducibility=dict(runs=runs,byte_identical=True),freecad_version=data['geometry']['freecad_version'],
               gates=cases,baseline_fresh_match_sha256=baseline_fresh,allowed_param_diff=True,protected_inputs_unchanged=True,syntax='PASS',
               scope='PASS',utf8=enc,first_section_lines=len(first),physics=dict(
                   intersections='PASS', volume_reconciliation='PASS',mass_reconciliation='PASS',
                   actuator_area_equivalence='PASS', cycle_at_5p95=metrics['cycle_s_90'] is not None and metrics['cycle_s_90']<=5.95),
               replay_entry_points=[f'python -B {REL}/replay.py {step}' for step in data['cycle']]+[f'python -B {REL}/verify.py']))
    print('Two byte-identical builds, eight replay pairs, UTF-8, and scope verified.',flush=True)


if __name__ == '__main__':
    main()
