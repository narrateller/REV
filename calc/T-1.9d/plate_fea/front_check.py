import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
sys.path.insert(0, str(Path.cwd()/"calc/T-1.9d/plate_fea"))
from plate import front
work = Path(sys.argv[1])
with TemporaryDirectory() as name:
    temp = Path(name)
    runs = [[front.solve(155, h, temp/f"front_{run}_{h}", (90., 132.5))
             for h in (22, 15)] for run in (1, 2)]
reference = json.loads(Path("calc/T-1.9c/plate_fea/narrow_155_mesh.json").read_text(encoding="utf-8"))
summary = dict(results=runs[0], identical=runs[0] == runs[1], equals_T19c=runs[0] == reference)
work.write_text(json.dumps(summary, indent=2, allow_nan=False)+"\n", encoding="utf-8")
print(json.dumps(summary))
