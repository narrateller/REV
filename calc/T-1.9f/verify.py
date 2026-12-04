"""Repeat the budget build, compare independent gate and FEM runs, and test the handoff."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import math
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from build import BASE_PARAM_PATHS, CRITERIA, GATE_IDS, HERE, ROOT, read_json, read_yaml, sha256, write


PYTHON = os.environ.get('REV_PYTHON', sys.executable)
FREECAD = os.environ.get('REV_FREECADCMD','E:/Tools/FreeCAD-1.1/bin/freecadcmd.exe')
KINDS = ('base','washer')
DENSITIES = (90,160)


def call(args, **kw):
    result = subprocess.run([str(arg) for arg in args], cwd=ROOT, capture_output=True, check=False,
                            encoding='utf-8', errors='replace', **kw)
    if result.returncode:
        raise RuntimeError(f'{args}: {result.returncode}\n{result.stdout[-3000:]}\n{result.stderr[-3000:]}')
    return result


def run_gates(repeat):
    jobs = []
    for kind in KINDS:
        for density in DENSITIES:
            path = BASE_PARAM_PATHS[density] if kind=='base' else f'calc/T-1.9f/params/params.washer.{density}.yaml'
            suffix = '.repeat' if repeat else ''
            out = f'gates.t19f.{kind}.{density}{suffix}.json'
            jobs.append((PYTHON,'-B','ops/gates/calc_gates.py','--params',path,'--criteria',CRITERIA,'--out',out))
    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(call,jobs))


def gate_proofs():
    runs = {}
    for kind in KINDS:
        for density in DENSITIES:
            first = ROOT/f'gates.t19f.{kind}.{density}.json'
            second = ROOT/f'gates.t19f.{kind}.{density}.repeat.json'
            assert first.read_bytes()==second.read_bytes(), first.name
            data = read_json(first)
            assert data['criteria_version']==7 and data['criteria_sha256']==sha256(ROOT/CRITERIA)
            statuses = {gate['id']:gate['status'] for gate in data['gates']}
            assert set(statuses)==GATE_IDS and set(statuses.values())=={'PASS'}
            runs[f'{kind}.{density}'] = dict(files=[first.name,second.name],criteria_version=7,
                                             density_kg_m3=density, statuses=statuses, sha256=sha256(first),
                                             byte_identical=True)
    return runs


def areas_proof():
    with TemporaryDirectory(dir=HERE,prefix='verify_') as name:
        work = Path(name)
        startup = work/'no_cache.py'
        startup.write_text('import sys\nsys.dont_write_bytecode = True\n', encoding='utf-8')
        args = (FREECAD,'--user-cfg',work/'user.cfg','--system-cfg',work/'system.cfg',startup,HERE/'areas.py')
        files = [work/'areas_1.json',work/'areas_2.json']
        for path in files:
            env = dict(os.environ,REV_T19F_AREAS=str(path),PYTHONDONTWRITEBYTECODE='1')
            result = call(args,env=env)
            if 'An error occurred' in result.stdout+result.stderr:
                raise RuntimeError(result.stderr+result.stdout[-700:])
        assert files[0].read_bytes()==files[1].read_bytes()
        original = HERE/'areas.json'
        assert read_json(files[0])==read_json(original)
        original.write_bytes(files[0].read_bytes())
        return dict(version=read_json(original)['freecad_version'], runs=2, byte_identical=True,
                    bodies=len(read_json(original)['bodies']), sha256=sha256(original))


def prepare_twice():
    script = HERE/'prepare.py'
    paths = [HERE/f'params/params.washer.{d}.yaml' for d in DENSITIES]
    before = [path.read_bytes() for path in paths]
    runs = []
    for _ in range(2):
        call((PYTHON,'-B',script))
        runs.append([path.read_bytes() for path in paths])
    assert before==runs[0]==runs[1]
    return {path.name:sha256(path) for path in paths}


def fem_proof():
    files = [HERE/'plate/rear.json',HERE/'plate/rear.repeat.json']
    rows = read_json(files[0])
    assert rows==read_json(files[1]) and len(rows)==12
    contents = [path.read_bytes() for path in files]
    normalized = [value.replace(b'\r\n',b'\n') for value in contents]
    assert normalized[0]==normalized[1]
    for path, before, after in zip(files, contents, normalized, strict=True):
        if before!=after:
            path.write_bytes(after)
    assert {row['mesh_mm'] for row in rows}=={5,6,8}
    assert {row['preload_N'] for row in rows}=={448000,572000}
    assert {row['load_fraction'] for row in rows}=={.18,.35}
    assert max(abs(row['equilibrium_error_pct']) for row in rows)<.5
    return dict(result_files=[path.relative_to(ROOT).as_posix() for path in files],
                runs=2,cases_per_run=len(rows), meshing_mm=[8,6,5],
                identical_parsed_rows=True,byte_identical_after_LF_normalization=True,
                sha256=[sha256(path) for path in files],
                mesh_workers_per_run=[1,4])


def build_twice():
    paths = [HERE/f'{name}.yaml' for name in ('inventory','mass_reserves','mass_budget','estimate','margins')]
    paths += [HERE/'results.json',ROOT/'report.md',ROOT/'metrics.json']
    runs = []
    for _ in range(2):
        call((PYTHON,'-B',HERE/'build.py','--verified-repeat'))
        runs.append({path: path.read_bytes() for path in paths})
    assert runs[0]==runs[1]
    return {path.relative_to(ROOT).as_posix():sha256(path) for path in paths}


def check_handoff():
    metrics = read_json('metrics.json')
    report = (ROOT/'report.md').read_text(encoding='utf-8')
    assert report.startswith('## Итог\n')
    first = report.split('\n## Бюджет массы T-2.4',1)[0].strip().splitlines()
    assert len(first)==12
    for name,row in metrics['acceptance'].items():
        expected = f"| {name} | {row['value']} | {row['limit']} | {'PASS' if row['pass'] else 'FAIL'} |"
        assert expected in first
    for path in (ROOT/'report.md',ROOT/'metrics.json'):
        value = path.read_text(encoding='utf-8')
        assert '\ufffd' not in value and '?'*2 not in value
    data = read_json(HERE/'results.json')
    budget = data['mass_budget']
    reserve_rows = data['mass_reserves']['rows']
    assert math.isclose(sum(row['skeleton_kg'] for row in budget['nodes']), metrics['mass_record_kg'])
    assert math.isclose(sum(row['budget_kg'] for row in budget['nodes'])+budget['general_reserve_kg'],metrics['budget_total_kg'])
    assert math.isclose(-sum(row['delta_kg'] for row in reserve_rows if row['applied']),metrics['reserves_confirmed_kg'])
    assert all(row['status']=='подтверждено' for row in reserve_rows if row['applied'])
    assert math.isclose(metrics['mass_after_reserves_kg'],metrics['mass_record_kg']-metrics['reserves_confirmed_kg'])
    source_ids = read_yaml(HERE/'sources.yaml')['sources']
    for row in (data['inventory']['growth']+reserve_rows+data['margins']['options']+data['estimate']['rows']):
        assert row['sources'] and set(row['sources'])<=source_ids.keys(), row['sources']
        for source in row['sources']:
            assert source_ids[source]['locator'] and source_ids[source]['url']
    for name in ('inventory','mass_reserves','mass_budget','estimate','margins','sources'):
        assert isinstance(read_yaml(HERE/f'{name}.yaml'),dict)
    return dict(first_block_lines=len(first),matches_metrics_acceptance=True,text_encoding='utf-8',
                question_mark_pairs=0,replacement_characters=0,mass_balance_pass=True,
                applied_reserves_qualified=True,source_ids_resolve=True,yaml_parse=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rerun-gates',action='store_true',help='Run all four cases twice before comparing')
    parser.add_argument('--rerun-fem',action='store_true',help='Run both 12-case FEM suites before comparing')
    args = parser.parse_args()
    prepared = prepare_twice()
    area_runs = areas_proof()
    if args.rerun_gates:
        run_gates(repeat=False)
        run_gates(repeat=True)
    if args.rerun_fem:
        call((PYTHON,'-B',HERE/'plate/rear.py'))
        call((PYTHON,'-B',HERE/'plate/rear.py','--workers','4','--out',HERE/'plate/rear.repeat.json'))
    fem_runs = fem_proof()
    gates = gate_proofs()
    hashes = build_twice()
    checks = check_handoff()
    write('self_check.json',dict(status='PASS',python_version=sys.version.split()[0],
          build=dict(runs=2,byte_identical=True,sha256=hashes),gate_runs=gates,
          geometry=area_runs,fem=fem_runs,prepared_param_sha256=prepared,checks=checks))


if __name__ == '__main__':
    main()
