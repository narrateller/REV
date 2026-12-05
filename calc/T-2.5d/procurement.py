"""Check the procurement register and count the working-circuit valves."""

from cycle import OUTPUT, ROOT, WORK, gate, read


def complexity(purchased):
    groups = {r["id"]: r["main_valve_count"] for r in purchased["items"] if r.get("main_valve_count")}
    baseline = read(ROOT / "calc/T-2.9h/purchased.a_std.yaml")["items"]
    base_groups = {r["id"]: r["quantity"] for r in baseline
                   if max(r.get("size_NG", 0), r.get("size_DN", 0)) >= 25 or r.get("reserve_ge_NG25")}
    assert groups == {("PRI_EF" if k == "PC" else k): v for k, v in base_groups.items()}
    return dict(count_by_group=groups, valves_ge_NG25=sum(groups.values()), limit=12,
                main_pumps=1, pilot_sections=2, circulation_sections=1, working_accumulators=0, main_tanks=2)


def run():
    listing = (WORK / "purchased.yaml").relative_to(ROOT).as_posix()
    return gate("real_gate", ["--list", listing, "--standards", "ops/gates/standards"],
                OUTPUT / "gates.t25d.real.json")


if __name__ == "__main__":
    result = run()
    print(result["overall"], result["gates"][0]["value"])
    raise SystemExit(result["exit_code"])
