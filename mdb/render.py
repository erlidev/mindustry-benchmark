"""Terse human-readable text renderings of tool results (``structuredContent`` carries the full data)."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from . import reference
from .api_types import ApiError


def _j(v: Any) -> str:
    return json.dumps(v, separators=(",", ":"), ensure_ascii=False)


def _kv(d: dict[str, Any], skip: tuple[str, ...] = ()) -> str:
    return " ".join(
        f"{k}={_j(v) if isinstance(v, (dict, list)) else v}" for k, v in d.items() if k not in skip
    )


def render_error(e: ApiError) -> str:
    extra = {k: v for k, v in e.extra.items() if v not in (None, [], {})}
    s = f"ERROR {e.code}: {e.msg}"
    if "did_you_mean" in extra:
        s += f"\n  did you mean: {', '.join(map(str, extra.pop('did_you_mean')))}"
    rej = extra.pop("rejected", None)
    extra.pop("pending", None)
    if extra:
        s += "\n  " + _kv(extra)
    if rej:
        s += "\n" + "\n".join("  also " + _rej(r) for r in rej[1:6])
    return s


def _rej(r: dict[str, Any]) -> str:
    rest = {k: v for k, v in r.items() if k not in ("i", "code", "msg")}
    return f"#{r.get('i', 0)} {r.get('code')}: {r.get('msg', '')}" + (f" ({_kv(rest)})" if rest else "")


def _pt(p: Any) -> str:
    return f"{p['x']:g},{p['y']:g}" if isinstance(p, dict) else str(p)


def _items(d: dict[str, Any], rates: dict[str, Any] | None = None) -> str:
    parts = []
    for k, v in d.items():
        r = (rates or {}).get(k)
        parts.append(f"{k} {v}" + (f" ({r:+d}/min net)" if r else ""))
    return ", ".join(parts)


def _event(e: dict[str, Any]) -> str:
    t = e.get("type", "?")
    tick = e.get("tick")
    at = f"t{tick} " if tick is not None else ""
    if t == "building_destroyed":
        loc = e.get("at") or [[e.get("x"), e.get("y")]]
        return f"{at}destroyed {e.get('n', 1)}x {e.get('block')} at {' '.join(f'({a[0]},{a[1]})' for a in loc[:3])}"
    if t == "building_damaged":
        return f"{at}hit {e.get('block')} ({e.get('x')},{e.get('y')}) hp {e.get('hp')} x{e.get('hits')}"
    if t == "core_damaged":
        return f"{at}CORE damaged -{e.get('lost')} hp now {e.get('hp')}"
    if t == "core_destroyed":
        return f"{at}CORE DESTROYED"
    if t == "wave_spawned":
        return f"{at}wave {int(e.get('wave', 1)) - 1} spawned (wave counter now {e.get('wave')})"
    if t == "unit_lost":
        return f"{at}lost {e.get('n', 1)}x {e.get('unit')}{' (you)' if e.get('player') else ''} at ({e.get('x')},{e.get('y')})"
    if t in ("built", "deconstructed"):
        return f"{at}{t} " + ", ".join(f"{n}x {b}" for b, n in (e.get("blocks") or {}).items())
    if t == "enemy_near":
        return f"{at}enemy {e.get('unit')} near ({e.get('x')},{e.get('y')}) dist {e.get('dist')}"
    if t == "transfers":
        parts = [
            f"{verb} " + ", ".join(f"{n} {i}" for i, n in e[k].items())
            for k, verb in (("take", "took"), ("give", "gave"))
            if e.get(k)
        ]
        return f"{at}hand transfers: " + "; ".join(parts)
    if t == "transfer_failed":
        where = f" at ({e['x']},{e['y']})" if "x" in e else ""
        return f"{at}hand transfer failed{where} ({e.get('code')}): {e.get('msg')}"
    if t == "sector_captured":
        return f"{at}SECTOR CAPTURED: {e.get('sector')}"
    if t == "sector_lost":
        return f"{at}SECTOR LOST: {e.get('sector')} (core destroyed)"
    if t == "ucontrol_build_rejected":
        return f"{at}processor build of {e.get('block')} at ({e.get('x')},{e.get('y')}) was rejected: {e.get('reason')}"
    if t == "game_over":
        return f"{at}GAME OVER winner={e.get('winner')} won={e.get('won')}"
    return f"{at}{t} " + _kv(e, ("type", "tick"))


def _at(v: dict[str, Any]) -> str:
    return " ".join(f"({a[0]},{a[1]})" for a in v.get("at", [])) + (
        f" +{v['n'] - len(v['at'])} more" if v["n"] > len(v.get("at", [])) else ""
    )


def _issue_lines(iss: Any) -> list[str]:
    if not iss:
        return ["issues: none now"]
    out = []
    if "drills_blocked" in iss:
        v = iss["drills_blocked"]
        out.append(f"issues: {v['n']} drill(s) full and not delivering anywhere (output blocked) at {_at(v)}")
    if "turrets_no_ammo" in iss:
        v = iss["turrets_no_ammo"]
        out.append(f"issues: {v['n']} turret(s) without ammo at {_at(v)}")
    if "no_power" in iss:
        v = iss["no_power"]
        out.append(f"issues: {v['n']} powered block(s) with no power at {_at(v)}")
    if "build_stalled" in iss:
        v = iss["build_stalled"]
        short = f"; core is short of {', '.join(v['core_short_of'])}" if v.get("core_short_of") else ""
        out.append(f"issues: {v['n']} build plan(s) made no progress{short}")
    return out


def _objective_lines(o: dict[str, Any]) -> list[str]:
    out = [
        f"map objective ({o.get('type')}) [untrusted map text]: {(o.get('untrusted_text') or '').replace(chr(10), ' / ')}"
    ]
    for m in o.get("markers", []) or []:
        t = m.get("untrusted_text")
        out.append(f"  marker at ({m.get('x')},{m.get('y')})" + (f" [untrusted]: {t}" if t else ""))
    return out


def digest_lines(d: dict[str, Any]) -> list[str]:
    lines = []
    head = f"tick {d.get('tick')} turn {d.get('turn')} | wave {d.get('wave')}"
    if "win_wave" in d:
        head += f"/{d['win_wave']}"
    if "wave_in_s" in d:
        head += f" (next in {d['wave_in_s']:.0f}s)"
    head += f" | enemies {d.get('enemies', 0)} | core {d.get('core_pct', 0)}%"
    if d.get("game_over"):
        head += f" | GAME OVER winner={d.get('winner')}"
    lines.append(head)
    if "items" in d:
        lines.append(
            "items: "
            + (_items(d["items"], d.get("rate")) or "none")
            + (" (rates paused: builder active)" if d.get("rate_paused") else "")
        )
    if d.get("income"):
        lines.append(
            "income (delivered into the core by drills/belts, last wait): "
            + ", ".join(f"{k} {v}/min" for k, v in d["income"].items())
        )
    elif d.get("income_none"):
        lines.append("income: nothing has been delivered into the core by drills/belts yet")
    if "issues" in d:
        lines += _issue_lines(d["issues"])
    me = d.get("me")
    if me:
        if me.get("dead"):
            lines.append("you: DEAD (respawns at the core)")
        else:
            s = f"you: ({me.get('x'):g},{me.get('y'):g}) hp {me.get('hp_pct', 100)}%"
            if me.get("moving_to"):
                s += f" moving to ({_pt(me['moving_to'])})"
            if me.get("queue_n"):
                q = ", ".join(
                    f"{b['block']}@{b['x']},{b['y']} {round(b.get('progress', 0) * 100)}%{' STUCK' if b.get('stuck') else ''}"
                    for b in me.get("queue", [])
                )
                s += f" | build queue {me['queue_n']}: {q}"
            if me.get("carry"):
                s += f" | carrying {me['carry']['n']} {me['carry']['item']}"
            lines.append(s)
    if d.get("pending"):
        p = d["pending"]
        lines.append(
            f"pending {p['n']} ({p['ids']}): "
            + "; ".join(p.get("first", []))
            + ("; ..." if p["n"] > len(p.get("first", [])) else "")
        )
    if "next_waves" in d:
        lines.append(
            "next waves: "
            + "; ".join(
                f"w{w['wave']} " + ",".join(f"{n}x{u}" for u, n in w["units"].items())
                for w in d["next_waves"]
            )
        )
    if "power" in d:
        lines.append(
            "power: "
            + (
                "none"
                if not d["power"]
                else "; ".join(
                    f"({g['x']},{g['y']}) n={g['n']} +{g['prod']:g}/-{g['need']:g} bal {g['bal']:+g} stored {g['stored']:g}"
                    for g in d["power"]
                )
            )
        )
    if "units" in d:
        lines.append(
            "units: "
            + (", ".join(f"{n}x{u}" for u, n in d["units"].items()) or "none")
            + (f" (cap {d['unit_cap']})" if "unit_cap" in d else "")
        )
    if "cores" in d:
        lines.append(
            "cores: "
            + "; ".join(f"{c['block']}@{c['x']},{c['y']} hp {round(c['hp'] * 100)}%" for c in d["cores"])
            + (f" cap {d['item_cap']}/item" if d.get("item_cap") else "")
        )
    for o in d.get("objectives", []) or []:
        lines += _objective_lines(o)
    for m in d.get("messages", []) or []:
        lines.append(f"msg t{m.get('tick')} {m.get('from')}: [untrusted] {m.get('untrusted_text')}")
    if d.get("notes"):
        lines.append("notes: " + d["notes"].replace("\n", " | "))
    left = d.get("left")
    if left:
        lines.append(
            f"budget left: {left['turns']} turns, {left['ticks']} ticks, {left['calls_this_turn']} calls this turn, {left['calls_total']} tool calls in total"
        )
    return lines


def r_get_status(d: dict[str, Any]) -> str:
    return "\n".join(digest_lines(d))


def r_wait(d: dict[str, Any]) -> str:
    s = f"advanced {d['advanced']} ticks ({d['reason']})"
    if d.get("applied"):
        s += f"; applied {d['applied']} actions"
    out = [s]
    if d.get("note"):
        out.append("note: " + d["note"])
    for x in d.get("dropped", []) or []:
        rest = {k: v for k, v in x.items() if k not in ("id", "tool", "what", "code", "msg")}
        out.append(
            f"DROPPED {x['id']} {x.get('what', '')}: {x.get('code')} {x.get('msg', '')}"
            + (f" ({_kv(rest)})" if rest else "")
        )
    for e in d.get("events", []) or []:
        out.append("event " + _event(e))
    if d.get("events_omitted"):
        out.append(f"(+{d['events_omitted']} more events omitted)")
    out += digest_lines(d)
    if d.get("finished"):
        f = d["finished"]
        out.append(f"EPISODE FINISHED ({f['reason']}): " + _score_line(f.get("score")))
    return "\n".join(out)


def _score_line(sc: dict[str, Any] | None) -> str:
    if not sc:
        return ""
    metric = sc.get("metric", "waves_survived")
    if metric == "waves_survived":
        diag = f"waves survived {sc.get('raw')}/{sc.get('target')}"
    else:
        diag = f"{metric} {sc.get('raw')}"
    verdict = "PASSED" if sc.get("passed") else "NOT PASSED"
    return f"{verdict} ({diag})"


def r_action(d: dict[str, Any]) -> str:
    s = f"queued {d.get('queued', 0)}"
    if d.get("ids"):
        s += f" ({d['ids']})"
    if d.get("line_tiles"):
        s += f" line of {d['line_tiles']} tiles"
    s += f"; {d.get('pending', 0)} pending, applied at the next wait"
    for b, f in (d.get("footprint") or {}).items():
        s += f"; {b}: {f}"
    for m in d.get("moves", []) or []:
        s += (
            f"; will take {m['moved']} {m['item']} (carrying {m['carrying']})"
            if "carrying" in m
            else f"; will deposit {m['moved']} (next deposit needs {m['cooldown_ticks']} ticks since the last)"
        )
    if d.get("cancelled_pending"):
        s += f"; dropped {d['cancelled_pending']} pending builds"
    out = [s]
    for r in d.get("rejected", []) or []:
        out.append("  rejected " + _rej(r))
    for w in d.get("warnings", []) or []:
        out.append(f"  warning #{w.get('i', 0)} {w.get('code')}: {w.get('msg')}")
    return "\n".join(out)


def r_observe_region(d: dict[str, Any]) -> str:
    x, y, w, h = d["x"], d["y"], d["w"], d["h"]
    out = [f"region x={x}..{x + w - 1} y={y}..{y + h - 1} (rows top = y {y + h - 1})"]
    for name in ("block", "ore", "floor", "team"):
        lay = d.get(name)
        if not lay:
            continue
        leg = {k: v for k, v in lay["legend"].items()}
        out.append(f"[{name}] " + " ".join(f"{k}={v}" for k, v in leg.items()))
        pad = len(str(y + h - 1))
        for i, row in enumerate(lay["rows"]):
            out.append(f"{y + h - 1 - i:>{pad}} {row}")
        out.append(
            " " * pad
            + " "
            + "".join(str((x + c) % 10) for c in range(w))
            + f"  (x last digit; first col x={x})"
        )
    if d.get("empty_layers"):
        out.append("empty layers: " + ", ".join(d["empty_layers"]))
    return "\n".join(out)


def r_find_ores(d: dict[str, Any]) -> str:
    cs = d.get("clusters", [])
    out = [f"{len(cs)} of {d.get('total', len(cs))} clusters (by {d.get('sorted_by')})"]
    for c in cs:
        s = f"{c['item']} n={c['n']} at ({c['x']},{c['y']}) bbox {c['bbox']}"
        if "free" in c:
            s += f" free={c['free']}"
        if "dist" in c:
            s += f" dist={c['dist']}"
        if c.get("wall"):
            s += " (wall ore)"
        out.append(s)
    return "\n".join(out)


def r_list_buildings(d: dict[str, Any]) -> str:
    if "plans" in d:  # detail=ghosts: rebuild plans of destroyed blocks
        out = [
            f"{d.get('team')}: {d['total']} rebuild plans"
            + (f" (showing {len(d['plans'])}, next cursor {d['next']})" if d.get("next") else "")
        ]
        out += [
            f"{p['block']} ({p['x']},{p['y']})" + (f" rot {p['rot']}" if "rot" in p else "")
            for p in d["plans"]
        ]
        if d.get("note"):
            out.append(d["note"])
        return "\n".join(out)
    if "by_block" in d:
        return f"{d.get('team')}: {d['total']} buildings: " + ", ".join(
            f"{n}x {b}" for b, n in d["by_block"].items()
        )
    out = [
        f"{d.get('team')}: {d['total']} buildings"
        + (f" (showing {len(d['buildings'])}, next cursor {d['next']})" if "next" in d else "")
    ]
    for r in d.get("runs", []) or []:
        out.append(
            f"{r['block']} line ({r['from'][0]},{r['from'][1]})->({r['to'][0]},{r['to'][1]}) n={r['n']}"
            + (f" rot={r['rot']}" if "rot" in r else "")
            + (f" cfg={_j(r['cfg'])}" if "cfg" in r else "")
        )
    for b in d.get("buildings", []):
        rest = {k: v for k, v in b.items() if k not in ("block", "x", "y", "hp")}
        hp = "" if b.get("hp") == 1 else f" hp {round(b['hp'] * 100)}%"
        out.append(f"{b['block']} ({b['x']},{b['y']}){hp}" + (f" {_kv(rest)}" if rest else ""))
    return "\n".join(out)


def r_list_units(d: dict[str, Any]) -> str:
    if "by_type" in d:
        return f"{d.get('team')}: {d['total']} units: " + ", ".join(
            f"{n}x {b}" for b, n in d["by_type"].items()
        )
    out = [f"{d.get('team')}: {d['total']} units" + (f" (next cursor {d['next']})" if "next" in d else "")]
    for u in d.get("units", []):
        rest = {k: v for k, v in u.items() if k not in ("id", "type", "x", "y", "hp")}
        out.append(
            f"#{u['id']} {u['type']} ({u['x']:g},{u['y']:g}) hp {round(u['hp'] * 100)}%"
            + (f" {_kv(rest)}" if rest else "")
        )
    return "\n".join(out)


def _approach_text(d: dict[str, Any]) -> str:
    out = ""
    if d.get("drop_zone_radius"):
        out += f" (enemy drop zone radius {d['drop_zone_radius']:g} tiles: no building there)"
    for g in d.get("ground", []) or []:
        if g.get("blocked"):
            out += f"\nground route from {tuple(g['from'])}: none (enemies cannot walk to your core)"
            continue
        eta = ", ".join(f"{u} {t:g}s" for u, t in (g.get("eta_s") or {}).items())
        out += (
            f"\nground route from {tuple(g['from'])}: {g['tiles']} tiles to the core, walking time {eta}; waypoints "
            + " -> ".join(f"({p[0]},{p[1]})" for p in g["path"])
        )
    for a in d.get("air", []) or []:
        eta = ", ".join(f"{u} {t:g}s" for u, t in (a.get("eta_s") or {}).items())
        out += f"\nair units enter at {tuple(a['from'])}, fly {a['tiles']} tiles straight to the core: {eta}"
    return out


def r_get_map_info(d: dict[str, Any]) -> str:
    t = d.get("untrusted_text", {})
    s = f"map {d['width']}x{d['height']} {d.get('mode')} | name [untrusted]: {t.get('name')}"
    if d.get("playable_area"):
        a = d["playable_area"]
        s += f"\nplayable x={a['x']}..{a['x'] + a['w'] - 1} y={a['y']}..{a['y'] + a['h'] - 1} (outside: `darkness`)"
    if d.get("spawns"):
        s += "\nspawns: " + ", ".join(f"({p['x']},{p['y']})" for p in d["spawns"])
    s += _approach_text(d)
    s += "\ncores: " + ", ".join(f"{c['team']} {c['block']}@{c['x']},{c['y']}" for c in d.get("cores", []))
    s += f"\nyou: {d.get('default_team')}; enemy: {d.get('wave_team')}; waves {d.get('waves')} win_wave {d.get('win_wave')}"
    if d.get("lighting"):
        s += "\nthe map is dark (lighting on) but every tile is visible; fog of war is off"
    ov = d.get("overview")
    if ov:
        s += f"\noverview (x{ov['x0']}..{ov['x0'] + ov['w'] - 1}, y{ov['y0']}..{ov['y0'] + ov['h'] - 1}; 1 char = {ov['cell']} tiles; top row = highest y):\n"
        s += "\n".join(ov["rows"]) + "\nlegend: " + ov["legend"].split(". Row 1")[0]
    return s


def r_wave_info(d: dict[str, Any]) -> str:
    out = [
        f"wave {d.get('current_wave')}"
        + (f", next in {d['countdown']}s" if "countdown" in d else "")
        + (f", win at {d['win_wave']}" if "win_wave" in d else "")
        + " | spawns "
        + ", ".join(f"({p['x']},{p['y']})" for p in d.get("spawn_points", []))
    ]
    for w in d.get("waves", []):
        out.append(
            f"w{w['wave']} (+{w.get('in', '?')}s) {w['enemies']} enemies: "
            + ", ".join(
                f"{g['n']}x{g['unit']}"
                + ("(air)" if g.get("air") else "")
                + ("(boss)" if g.get("boss") else "")
                + (f" shield {g['shield']}" if g.get("shield") else "")
                for g in w["groups"]
            )
        )
    return "\n".join(out)


def r_power_graphs(d: dict[str, Any]) -> str:
    gs = d.get("graphs", [])
    if not gs:
        return "no power graphs"
    return "\n".join(
        f"graph {g.get('id')} ({g.get('x')},{g.get('y')}) n={g.get('n')} prod {g.get('produced')}/s need {g.get('needed')}/s bal {g.get('balance')} sat {g.get('satisfaction')} stored {g.get('stored')}/{g.get('capacity')}"
        for g in gs
    )


def r_minimap(d: dict[str, Any]) -> str:
    return f"minimap {d.get('width')}x{d.get('height')} px at scale {d.get('scale', 1)} (image attached; north up, 1 px per tile at scale 1)"


def r_screenshot(d: dict[str, Any]) -> str:
    from .screenshot import text_summary

    return text_summary(d)


def r_lookup(d: dict[str, Any]) -> str:
    kind = d.get("kind")
    rest = {k: v for k, v in d.items() if k not in ("kind", "name", "title", "description", "footprint")}
    s = f"{kind} {d.get('name')} ({d.get('title')}): " + _kv(rest)
    if d.get("footprint"):
        s += f"\nfootprint: {d['footprint']}"
    if d.get("description"):
        s += f"\n{d['description']}"
    return s


def r_inspect(d: dict[str, Any]) -> str:
    return _j(d)


def r_session(d: dict[str, Any]) -> str:
    return _generic(d)


def r_get_briefing(d: dict[str, Any]) -> str:
    out = [
        f"{d.get('title') or d['scenario']} - team {d['team']} ({d.get('role')})",
        d.get("briefing", ""),
        "objective: " + d["objective"],
        "you are " + d.get("you", ""),
    ]
    m = d.get("map", {})
    out.append(
        f"map [untrusted name: {m.get('untrusted_text', {}).get('name')}] {m.get('size')} cores {_j(m.get('cores'))} enemy spawns {_j(m.get('spawns'))} playable {_j(m.get('playable_area'))}"
        + _approach_text(m)
        + "\n(get_map_info adds an ASCII overview of the map)"
    )
    for o in d.get("map_objectives", []) or []:
        out += _objective_lines(o)
    b = d["budgets"]
    out.append(
        f"budgets: {b['max_turns']} turns, {b['max_ticks']} ticks, {b['max_tool_calls']} tool calls; per turn {b['max_calls_per_turn']} calls, {b['max_actions_per_call']} actions/call; min advance {b['min_advance_ticks']}+{b['action_cost_ticks']}/action call; wait max {b['max_wait_ticks']}"
    )
    out.append("rules: " + _kv(d.get("rules", {})))
    if d.get("hand_transfers"):
        out.append(d["hand_transfers"])
    out.append(d.get("next", ""))
    return "\n".join(x for x in out if x)


def r_episode_status(d: dict[str, Any]) -> str:
    s = f"phase {d['phase']} | tick {d['tick']} turn {d['turn']} wave {d['wave']} | left {_kv(d['left'])} | {_so_far(d['score'])}"
    if d.get("finish_reason"):
        s += f" | FINISHED ({d['finish_reason']}): " + _score_line(d.get("result"))
    if d.get("hint"):
        s += f" | {d['hint']}"
    return s


def _so_far(sc: dict[str, Any]) -> str:
    unit = "waves survived so far" if sc.get("metric") == "waves_survived" else f"{sc.get('metric')} so far"
    tgt = f"/{sc['target']}" if sc.get("metric") == "waves_survived" else ""
    return f"{'PASSED' if sc.get('passed') else 'not passed yet'} ({unit} {sc.get('so_far')}{tgt})"


def r_server_info(d: dict[str, Any]) -> str:
    e = d.get("engine", {})
    sp = d.get("scenario_pack") or {}
    return (
        f"Mindustry {e.get('version')} (pinned {str(e.get('pinned_commit'))[:9]}, built from {str(e.get('engine_commit'))[:9]}, arc {e.get('arc_hash')}) "
        f"content {str(e.get('content_hash'))[:12]} | benchmark {d.get('benchmark_revision')} | {d.get('api')} | "
        f"reference {d.get('reference', {}).get('version')} {d.get('reference', {}).get('hash')} | "
        f"scenario {d.get('scenario')} (pack {sp.get('pack')} {str(sp.get('scenario_sha256', ''))[:8]}) | phase {d.get('phase')}"
    )


def r_resign(d: dict[str, Any]) -> str:
    return "resigned; episode finished. " + _score_line(d.get("score")) if d.get("finished") else "resigned"


def r_notes_read(d: dict[str, Any]) -> str:
    return d["notes"] if d["notes"] else "(notes empty)"


def r_notes_write(d: dict[str, Any]) -> str:
    return f"notes saved ({d['bytes']}/{d['limit']} bytes)"


def r_text(d: dict[str, Any]) -> str:
    return d["text"]


def r_validate_mlog(d: dict[str, Any]) -> str:
    if d.get("ok"):
        s = f"OK: {d.get('statements')} statements, {d.get('bytes')} bytes"
    else:
        s = "INVALID"
    for e in d.get("errors", []) or []:
        s += f"\n  error line {e.get('line')}: {e.get('code')} {e.get('msg')}"
    for w in d.get("warnings", []) or []:
        s += f"\n  warning line {w.get('line')}: {w.get('code')} {w.get('msg')}"
    return s


def r_read_processor(d: dict[str, Any]) -> str:
    s = f"{d.get('block')} ({d.get('x')},{d.get('y')}) counter {d.get('counter')} ipt {d.get('ipt')} enabled {d.get('enabled')} statements {d.get('statements')}"
    if d.get("unit"):
        s += f" unit {d['unit']}"
    if d.get("vars"):
        s += "\nvars: " + _kv(d["vars"])
    if d.get("untrusted_text"):
        s += "\ntext [untrusted]: " + d["untrusted_text"]
    if d.get("links"):
        s += "\nlinks: " + _j(d["links"])
    s += "\n" + d.get("code", "")
    return s


def _generic(d: dict[str, Any]) -> str:
    return "\n".join(f"{k}: {_j(v) if isinstance(v, (dict, list)) else v}" for k, v in d.items())


_RENDERERS: dict[str, Callable[[dict[str, Any]], str]] = {
    "get_status": r_get_status,
    "wait": r_wait,
    "observe_region": r_observe_region,
    "find_ores": r_find_ores,
    "list_buildings": r_list_buildings,
    "list_units": r_list_units,
    "get_map_info": r_get_map_info,
    "wave_info": r_wave_info,
    "power_graphs": r_power_graphs,
    "minimap": r_minimap,
    "screenshot": r_screenshot,
    "inspect": r_inspect,
    "lookup": r_lookup,
    "get_briefing": r_get_briefing,
    "episode_status": r_episode_status,
    "server_info": r_server_info,
    "resign": r_resign,
    "notes_read": r_notes_read,
    "notes_write": r_notes_write,
    "api_manual": r_text,
    "mlog_reference": r_text,
    "validate_mlog": r_validate_mlog,
    "read_processor": r_read_processor,
}


_RENDERERS.update(dict.fromkeys(reference.TOOL_NAMES, r_text))


def render(tool: str, d: dict[str, Any]) -> str:
    fn = _RENDERERS.get(tool)
    if fn is not None:
        return fn(d)
    if "queued" in d:
        return r_action(d)
    return _generic(d)
