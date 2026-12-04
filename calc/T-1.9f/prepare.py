"""Generate the two trial inputs from the released skeleton parameters."""

from pathlib import Path

import yaml


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TRIAL_ORIFICE_MM = 8.76
TRIAL_UNLOAD_S = .228


def main():
    out = HERE / "params"
    out.mkdir(exist_ok=True)
    for density_kg_m3 in (90, 160):
        suffix = ".160" if density_kg_m3 == 160 else ""
        source = ROOT / f"calc/T-2.10/params/params.a20_skeleton{suffix}.yaml"
        data = yaml.safe_load(source.read_text(encoding="utf-8"))
        model = data["cycle_model"]
        assert model["process"]["bulk_density_kg_m3"] == density_kg_m3
        orifice, = [row for row in model["decompression"]["path"] if row["name"] == "OR8"]
        assert orifice["d_mm"] == 8.65 and model["process"]["unload_s"] == .230
        orifice["d_mm"] = TRIAL_ORIFICE_MM
        model["process"]["unload_s"] = TRIAL_UNLOAD_S
        (out / f"params.washer.{density_kg_m3}.yaml").write_text(
            yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
