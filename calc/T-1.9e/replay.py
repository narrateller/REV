"""Execute each unchanged v7 gate twice, in independent processes."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]
REL = Path('calc/T-1.9e')
WORK = ROOT / REL / 'replay'
CRITERIA = 'ops/criteria/design_criteria.yaml'
GATES = 'G-PFACE,G-DOSE,G-CYCLE'


def params_path(stage, density):
    suffix = '.160' if density == 160 else ''
    root_params = Path('calc/T-1.9d') if stage == 'baseline' else REL
    basename = {'volume':'params.volume','baseline':'params.a2-0_base',
                'orifice':'params.orifice','setting':'params.a2-0_base'}[stage]
    return (root_params/'params'/f'{basename}{suffix}.yaml').as_posix()


def run_one(stage, density, pass_number):
    params = params_path(stage, density)
    path = WORK / f'{stage}.{density}.{pass_number}.json'
    cmd = [sys.executable,'-B','-m','ops.gates.calc_gates','--params',params,
           '--criteria',CRITERIA,'--gates',GATES,'--out',str(path)]
    result = subprocess.run(cmd,cwd=ROOT,check=False,timeout=2100)
    if result.returncode not in (0,1):
        raise RuntimeError(f'{stage}.{density}: gate exit {result.returncode}')
    return path.read_bytes()


def replay(stage):
    work = [(stage,density,run) for density in (90,160) for run in (1,2)]
    source_hashes = {density:sha256((ROOT/params_path(stage,density)).read_bytes()).hexdigest() for density in (90,160)}
    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = [executor.submit(run_one,*args) for args in work]
        for density, i in [(90,0),(160,2)]:
            b1,b2 = (future.result() for future in futures[i:i+2])
            params = params_path(stage,density)
            assert sha256((ROOT/params).read_bytes()).hexdigest()==source_hashes[density]
            report = json.loads(b1.decode('utf-8'))
            assert report['input'].replace('\\','/')==params and report['criteria_version']==7
            statuses = {row['id']:row['status'] for row in report['gates']}
            receipt = dict(params=params,params_sha256=source_hashes[density],criteria_version=7,statuses=statuses,
                           sha256=[sha256(blob).hexdigest() for blob in (b1,b2)],identical=b1==b2)
            (ROOT/f'gates.t19e.{stage}.{density}.json').write_bytes(b1)
            (WORK/f'{stage}.{density}.proof.json').write_text(json.dumps(receipt,indent=2)+'\n',encoding='utf-8')
            print(stage,density,statuses,receipt['identical'],flush=True)
            assert receipt['identical'], f'{stage}.{density}: gate replay drift'


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage',choices=['baseline','volume','orifice','setting'])
    args = parser.parse_args()
    WORK.mkdir(exist_ok=True)
    replay(args.stage)
