"""Game reference: record coverage, manual citations, result-size ceilings, name resolution, hashes (no JVM needed)."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pytest
from test_service_unit import call, env  # noqa: F401  (fixture)

from mdb import reference as R
from mdb.api_types import ApiError
from mdb.refbuild import HASHED, manifest, sha256_files

ROOT = Path(__file__).resolve().parent.parent
REF = ROOT / "reference"
ENGINE_SRC = ROOT / "third_party" / "mindustry" / "core" / "src" / "mindustry"
MAX_CHARS = 16_000  # 4,000 tokens at 4 chars per token


@pytest.fixture(scope="module")
def ref() -> R.Reference:
    return R.load()


def tokens(d: dict) -> int:
    return len(d["text"]) // 4


# ---------------------------------------------------------------------------------------------------- coverage


def test_every_content_entry_has_a_record_and_every_stat_maps_to_a_field():
    cov = json.loads((REF / "coverage.json").read_text())
    lines = [json.loads(x) for x in (REF / "content.jsonl").read_text().splitlines() if x.strip()]
    assert cov["content_total"] == cov["records"] == len(lines) >= 700
    assert sum(cov["counts"].values()) == len(lines)
    assert cov["stat_gaps"] == {}, (
        f"stat keys the game shows that no record field carries: {cov['stat_gaps']}"
    )
    names = {(r["type"], r["name"]) for r in lines}
    assert len(names) == len(lines), "duplicate (type, name) records"
    for r in lines:
        assert r["name"] and r["type"]
    types = {r["type"] for r in lines}
    assert {"block", "unit", "item", "liquid", "status", "weather", "sector", "planet"} <= types


def test_hints_techtree_and_mlog_registry_are_complete():
    assert len(json.loads((REF / "hints.json").read_text())) == 40
    tech = json.loads((REF / "techtree.json").read_text())["nodes"]
    assert len(tech) > 300 and any("parent" in n and n.get("cost") for n in tech)
    mlog = json.loads((REF / "mlog.json").read_text())["statements"]
    assert (
        len(mlog) == 53 and sum(1 for s in mlog if not s["privileged"]) == 28
    )  # spec: 53 registered, 28 normal


def test_manifest_hash_matches_files():
    m = json.loads((REF / "manifest.json").read_text())
    assert m == manifest(REF) | {k: m[k] for k in m if k not in manifest(REF)}
    manual = sorted(f"manual/{p.name}" for p in (REF / "manual").glob("*.md"))
    assert m["reference_hash"] == sha256_files(REF, [*HASHED, *manual])
    assert len(m["reference_hash"]) == 64


# ---------------------------------------------------------------------------------------------------- manual

CHAPTERS = [
    "construction", "logistics", "production", "power", "liquids", "support", "combat.damage", "combat.status",
    "combat.turrets", "units", "waves", "campaign", "fog", "erekir",
]  # fmt: skip


def test_manual_has_every_spec_chapter_and_cited_sections(ref):
    assert set(CHAPTERS) <= set(ref.chapters)
    assert ref.chapters["fog"]["deferred"] and ref.chapters["erekir"]["deferred"]
    assert len(ref.sections) >= 60
    for s in ref.sections.values():
        assert re.fullmatch(r"[a-z0-9.-]+", s.id) and "." in s.id, s.id
        assert s.cites, f"manual section {s.id} cites no source line"
        assert not s.body.count("{{"), s.id
        assert s.id.split(".")[0] == s.chapter.split(".")[0], s.id


def test_manual_citations_point_into_the_engine_source():
    if not ENGINE_SRC.exists():
        pytest.skip("engine source not cloned")
    n = 0
    for f in (REF / "manual").glob("*.md"):
        for m in re.finditer(r"`([\w/]+\.java):(\d+)(?:-(\d+))?`", f.read_text()):
            path = ENGINE_SRC / m.group(1)
            assert path.exists(), f"{f.name}: {m.group(1)}"
            total = len(path.read_text().split("\n"))
            a, b = int(m.group(2)), int(m.group(3) or m.group(2))
            assert 1 <= a <= b <= total, f"{f.name}: {m.group(0)} outside file of {total} lines"
            assert b - a <= 300, f"{f.name}: {m.group(0)} is too wide to be a useful citation"
            n += 1
    assert n >= 120


def test_citations_name_the_symbol_they_claim():
    """Spot checks that resolved line ranges still land on the code they describe (guards against engine drift)."""
    if not ENGINE_SRC.exists():
        pytest.skip("engine source not cloned")
    checks = {
        "construction.build-speed": ("entities/comp/BuilderComp.java", "float bs = 1f / entity.buildCost"),
        "combat.damage.armor": ("entities/Damage.java", "minArmorDamage * damage"),
        "waves.groups": ("game/SpawnGroup.java", "unitScaling"),
        "production.drills": ("world/blocks/production/Drill.java", "hardnessDrillMultiplier"),
        "liquids.flow": ("entities/comp/BuildingComp.java", "liquidPressure"),
    }
    for sid, (path, needle) in checks.items():
        lines = (ENGINE_SRC / path).read_text().split("\n")
        spans = [
            (int(a), int(b or a))
            for p, a, b in re.findall(r"`([\w/]+\.java):(\d+)(?:-(\d+))?`", R.load().sections[sid].body)
            if p == path
        ]
        assert spans, (sid, path)
        assert any(needle in "\n".join(lines[a - 1 : b]) for a, b in spans), (sid, needle)


def test_read_manual_sections_chapters_and_cursor(ref):
    r = R.call("read_manual", {"section": "power.graphs"})
    assert "satisfaction" in r["text"] and "PowerGraph.java" in r["text"]
    c = R.call("read_manual", {"section": "power"})
    assert "power.graphs" in c["text"] and c["sections"]
    with pytest.raises(ApiError) as e:
        R.call("read_manual", {"section": "power.graph"})
    assert e.value.code == "unknown_section" and "power.graphs" in e.value.extra["did_you_mean"]
    big = R.read_manual(ref, "reference.conventions")
    assert "cursor" not in big
    # paging: force a tiny page size
    old = R.PAGE_CHARS
    R.PAGE_CHARS = 300
    try:
        p1 = R.read_manual(ref, "construction.placement")
        assert p1["cursor"]
        p2 = R.read_manual(ref, "construction.placement", p1["cursor"])
        assert p2["text"] != p1["text"]
    finally:
        R.PAGE_CHARS = old


# ---------------------------------------------------------------------------------------------------- results


def test_lookup_records_and_derived_stats(ref):
    duo = R.call("lookup", {"name": "duo"})
    assert duo["name"] == "duo" and duo["health"] == 250
    cu = next(a for a in duo["ammo"] if a["ammo"] == "copper")
    assert cu["dps"] == pytest.approx(27) and cu["shots_per_s"] == pytest.approx(3)
    drill = R.call("lookup", {"name": "Mechanical Drill"})
    assert drill["calc"]["ore"]["copper"]["per_s_full"] == pytest.approx(0.3692, rel=1e-3)
    gp = R.call("lookup", {"name": "graphite-press"})
    assert gp["calc"]["out_per_min"] == {"graphite": 40} and gp["calc"]["in_per_min"] == {"coal": 80}
    gen = R.call("lookup", {"name": "combustion-generator"})
    assert gen["calc"]["power_s"] == 60
    dagger = R.call("lookup", {"name": "dagger"})
    assert dagger["calc"]["dps"] == pytest.approx(40, abs=0.5)
    assert R.call("lookup", {"name": "copper"})["hardness"] == 1


def test_names_resolve_case_insensitively_and_misses_suggest(ref):
    for q in (
        "duo",
        "DUO",
        " Duo ",
        "mechanical-drill",
        "Mechanical Drill",
        "mechanical drill",
        "mechanical_drill",
    ):
        assert R.call("lookup", {"name": q})["name"] in ("duo", "mechanical-drill")
    with pytest.raises(ApiError) as e:
        R.call("lookup", {"name": "dagr"})
    assert e.value.code == "unknown_content" and "dagger" in e.value.extra["did_you_mean"]
    with pytest.raises(ApiError) as e:
        R.call("lookup", {"name": "graphite pres"})
    assert "graphite-press" in e.value.extra["did_you_mean"]
    # explicit type disambiguation
    assert R.call("lookup", {"name": "item:copper"})["type"] == "item"
    # a name shared by two entries answers with the preferred one and mentions the other
    shared = [n for n, rs in ref.by_name.items() if len(rs) > 1]
    if shared:
        r = R.call("lookup", {"name": shared[0]})
        assert r["also"]


def test_list_content_filters_and_paging(ref):
    t = R.call("list_content", {"type": "block", "filter": "turret"})
    assert t["total"] >= 20 and "duo" in t["text"] and "kiln" not in t["text"]
    assert "terrain" in R.call("list_content", {"type": "block"})["text"]
    ctx = R.Ctx(rules={"banned_blocks": ["duo"]})
    r = R.call("list_content", {"type": "block", "filter": "turret buildable_now"}, ctx)
    assert "duo:" not in r["text"] and "hail:" in r["text"]
    units = R.call("list_content", {"type": "unit"})
    assert units["total"] >= 60 and units["text"].count("\n") >= 60
    page = R.call("list_content", {"type": "block", "filter": "terrain"})
    assert page["cursor"]
    page2 = R.call("list_content", {"type": "block", "filter": "terrain", "cursor": page["cursor"]})
    assert page2["items"][0]["name"] not in [i["name"] for i in page["items"]]
    with pytest.raises(ApiError) as e:
        R.call("list_content", {"type": "bloc"})
    assert e.value.code == "invalid_params" and "block" in e.value.extra["did_you_mean"]


def test_search_recipe_compare_rules_mlog(ref):
    s = R.call("search_reference", {"query": "power graph satisfaction batteries"})
    assert s["hits"][0]["id"] == "manual:power.graphs"
    s = R.call("search_reference", {"query": "mender"})
    assert any(h["id"] == "block:mender" for h in s["hits"][:3])
    g = R.call("recipe_graph", {"name": "graphite"})
    assert "graphite-press 40/min" in g["text"] and "duo" in g["text"]
    g3 = R.call("recipe_graph", {"name": "silicon", "depth": 3})
    assert "silicon-smelter" in g3["text"] and "coal" in g3["text"]
    w = R.call("recipe_graph", {"name": "water"})
    assert any(p["block"] == "mechanical-pump" for p in w["made_by"])
    c = R.call("compare", {"names": ["duo", "hail"]})
    assert c["rows"]["health"] == [250, 260] or c["rows"]["health"][0] == 250
    with pytest.raises(ApiError) as e:
        R.call("compare", {"names": ["duo", "copper"]})
    assert e.value.code == "mixed_types"
    with pytest.raises(ApiError):
        R.call("compare", {"names": ["duo"]})
    rs = R.call("rules_summary", {}, R.Ctx(rules={"waves": True, "win_wave": 15, "loadout": {"copper": 500}}))
    assert "win_wave = 15" in rs["text"] and "loadout = copper 500" in rs["text"]
    m = R.call("mlog_reference", {"instruction": "jump"})
    assert "jump" in m["text"] and "always" in m["text"]
    assert "28 " in R.call("mlog_reference", {})["text"] or "28" in R.call("mlog_reference", {})["text"]
    with pytest.raises(ApiError) as e:
        R.call("mlog_reference", {"instruction": "setblock"})
    assert e.value.code == "not_available"
    with pytest.raises(ApiError) as e:
        R.call("mlog_reference", {"instruction": "jmp"})
    assert "jump" in e.value.extra["did_you_mean"]
    with pytest.raises(ApiError):
        R.call("tech_tree", {}, R.Ctx())
    assert "serpulo" in R.call("tech_tree", {}, R.Ctx(campaign=True))["text"]


def test_no_scenario_or_scoring_information_in_the_reference():
    blob = ""
    for p in [REF / "content.jsonl", REF / "hints.json", *(REF / "manual").glob("*.md")]:
        blob += p.read_text().lower()
    for word in ("idle_baseline", "ground-zero-15", "superhuman", "benchmark scenario", "scoring.reference"):
        assert word not in blob, word


# ---------------------------------------------------------------------------------------------------- sizes


def test_result_size_ceilings(ref):
    """Every result stays under about 4,000 tokens (16,000 chars), for every record and every section."""
    worst: dict[str, int] = {}

    def check(tool: str, d: dict) -> None:
        n = len(d["text"])
        worst[tool] = max(worst.get(tool, 0), n)
        assert n <= MAX_CHARS, (tool, n)

    for r in ref.records:
        check("lookup", R.lookup(ref, f"{r['type']}:{r['name']}"))
    for sid in ref.sections:
        check("read_manual", R.read_manual(ref, sid))
    for c in ref.chapters:
        check("read_manual", R.read_manual(ref, c))
    check("reference_index", R.reference_index(ref))
    ctx = R.Ctx()
    for t in R.LIST_TYPES:
        cur = None
        while True:
            d = R.list_content(ref, t, "terrain" if t == "block" else None, cur, ctx)
            check("list_content", d)
            cur = d.get("cursor")
            if not cur:
                break
    for r in ref.records:
        if r["type"] in ("item", "liquid"):
            check("recipe_graph", R.recipe_graph(ref, r["name"], 3))
    for q in ("drill", "copper ore", "how do I power a turret", "unit factory", "liquid", "armor"):
        check("search_reference", R.search_reference(ref, q, 20))
    check("compare", R.compare(ref, ["arkyid", "dagger", "scepter", "reign", "toxopid", "fortress"]))
    check("mlog_reference", R.mlog_reference(ref, None))
    for s in ref.mlog["statements"]:
        if not s["privileged"]:
            check("mlog_reference", R.mlog_reference(ref, s["name"]))
    # the typical call is much smaller than the ceiling
    assert tokens(R.reference_index(ref)) < 3500
    assert tokens(R.lookup(ref, "duo")) < 800
    assert tokens(R.mlog_reference(ref, None)) < 250


def test_many_sizes_are_listed_for_the_status_log(ref, capsys):
    rows = {
        "reference_index": R.reference_index(ref),
        "lookup duo": R.lookup(ref, "duo"),
        "lookup arkyid": R.lookup(ref, "arkyid"),
        "read_manual power.graphs": R.read_manual(ref, "power.graphs"),
        "list_content turret": R.list_content(ref, "block", "turret", None, R.Ctx()),
        "search 'drill'": R.search_reference(ref, "drill"),
        "recipe_graph silicon 2": R.recipe_graph(ref, "silicon", 2),
        "compare duo hail lancer": R.compare(ref, ["duo", "hail", "lancer"]),
    }
    with capsys.disabled():
        print("\nreference result sizes (tokens ~ chars/4):")
        for k, v in rows.items():
            print(f"  {k:28s} {len(v['text']) // 4:5d}")


# ---------------------------------------------------------------------------------------------------- episode wiring


def test_tools_work_through_an_episode_without_a_briefing_and_report_the_hash(env):  # noqa: F811
    make, _ = env
    ep, _slot, _ = make()
    r = ep.call_tool(ep.slots[0], "lookup", {"name": "duo"})  # before get_briefing: allowed, read-only
    assert not r.is_error and r.data["name"] == "duo" and "ammo:" in r.text
    r = call(ep, "read_manual", section="waves.countdown")
    assert not r.is_error and "waveSpacing" in r.text
    r = ep.call_tool(ep.slots[0], "lookup", {"name": "dagr"})
    assert r.is_error and "dagger" in r.text
    r = call(ep, "rules_summary")
    assert "win_wave = 15" in r.text
    si = call(ep, "server_info")
    assert si.data["reference"]["hash"] == R.load().hash[:16] and R.load().hash[:16] in si.text
    # they count toward the budgets like any other call
    before = ep.slots[0].total_calls
    call(ep, "compare", names=["duo", "hail"])
    assert ep.slots[0].total_calls == before + 1


def test_reference_hash_is_stable_over_file_bytes():
    h = hashlib.sha256()
    for n in HASHED:
        h.update((REF / n).read_bytes())
    assert h.hexdigest()  # smoke: the files exist and are readable; the manifest test checks the real hash
