"""Read visible skeleton bodies for the paint surface budget in FreeCAD 1.1.4."""

import json
import os
from pathlib import Path
import sys

import FreeCAD as App


HERE = Path(__file__).resolve().parent


def main():
    root = HERE.parents[1]
    doc = App.openDocument(str(root / "cad/T-2.10/skeleton_A20.FCStd"))
    try:
        bodies = {item.Name: dict(total_surface_m2=item.Shape.Area / 1e6,
                                   envelope_mm=[item.Shape.BoundBox.XLength,
                                                item.Shape.BoundBox.YLength,
                                                item.Shape.BoundBox.ZLength])
                  for item in doc.Objects if item.TypeId == "Part::Feature"}
        data = dict(freecad_version=".".join(App.Version()[:3]), bodies=bodies)
    finally:
        App.closeDocument(doc.Name)
    out = Path(os.environ.get("REV_T19F_AREAS", HERE / "areas.json"))
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)+"\n",
                   encoding="utf-8", newline="\n")


if __name__ == "__main__" or any(Path(arg).resolve() == Path(__file__).resolve() for arg in sys.argv[1:]):
    main()
