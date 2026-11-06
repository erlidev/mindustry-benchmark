# Live spectating

Watch any episode, running or finished, with the **unmodified official Mindustry v160.7 client** (spec "Logging, replays and spectating",
"Live spectating"). Spectators never connect to the live game and cannot affect it; scores never depend on any of this.

```bash
uv run mdb serve --episode survival/ground-zero-15 --seed 3     # the live service (writes runs/<episode>/...)
uv run mdb spectate                                              # the lobby: one address, TCP+UDP 6567; --runs, --public-host, --mirror-speed ...
uv run mdb serve --spectate --episode survival/ground-zero-15    # both in one command (the lobby watches the service's --runs; Ctrl-C stops both)
```

`serve --spectate` takes the lobby options too (`--lobby-port`, `--lobby-public-host` because `--public-host` is the MCP URL host, `--mirror-speed`, `--idle-exit`, `--mirror-xmx`, `--debug`).

In the client: **Play > Join Game**. On the same LAN the lobby appears in the list by itself ("Mindustry benchmark (spectate)", map
"Benchmark spectator lobby"); elsewhere use *Add server* with `host:6567`. The lobby shows a menu of the episodes under `runs/`
(`scenario | agent | wave | status`, newest first, running ones marked). Pick one and the client is moved to that episode's mirror.
Ports 6568-6767 (TCP and UDP) are used by mirrors; open them next to 6567 if a firewall is in the way.

## How it works

```
 live service ──writes──▶ runs/<ep>/{episode.json, actions.jsonl, keyframes.jsonl, keyframes/*.msav, transcript.jsonl, metrics.json}
                                          │ (read only, tailed)
 official client ──▶ lobby JVM ──Call.connect──▶ mirror JVM (one per watched episode) ◀── official clients
                    (SpectateMain lobby)         (SpectateMain mirror)
```

- **Mirror worker** (`worker/.../spectate/Mirror.java`). Loads the scenario and seed from `episode.json`, then replays exactly like
  `mdb replay`: per `actions.jsonl` row it applies the logged actions at the logged tick and steps the logged chunks. It is paced at
  `speed` x real time (1x default; 2x, 4x, 8x, pause from the menu), tails the files the live service is still appending to, **waits when it has
  caught up**, and never touches the live worker (the cost is reading files, about one more core when playing). At every keyframe row
  it snapshots, hashes and compares with `keyframes.jsonl`; on a mismatch it reloads that live keyframe (`keyframes/turn-NNNN.msav`),
  re-adds the agents and re-sends the world to every spectator, which shows as a small jump. Seeking and *Jump to live* are described under "Seeking".
  While the replay is paused or waiting for the live game the engine's game state is set to *paused*, so the clients freeze too (bullets, units and
  turrets stop instead of carrying on against a server that is not stepping).
- **One mirror per watched episode**, started on demand by the lobby (a child JVM, `-Xmx512m`), stopped by itself 30 s after the last
  spectator left (`--idle-exit`) and when the lobby dies. Everyone on a mirror shares one timeline.
- **Real networking.** The mirror and the lobby are ordinary engine servers (`ArcNetProvider`, `net.host(port)`), so the client's build-version
  check applies: a client that is not build 160 is kicked (`NetServer` connect handler). Only the lobby answers LAN discovery
  (`ArcNetProvider` discovery handler); a mirror's is disabled, because the client de-duplicates servers per IP and would otherwise list
  whichever answered first.
- **Harmless spectators** (`SpectatorNet.java`). They are put on team 200, which never has a core, building or unit, so the engine spawns no
  unit for them. An action filter (`Administration.addActionFilter`) rejects every action from a player that is not an in-process agent
  (counted in the mirror status as `rejected_actions`; actions that need team ownership are refused earlier by the engine itself). Chat
  reaches other spectators only (the agents are loopback players, not connections). Their `Player` entity ids come from a separate range
  (`1<<29` up) and the shared id counter is restored after each join, so joining or leaving never shifts the ids the replay creates
  (ids are part of the state hash). Votekick is off, names may repeat.
- **In-game UI** (all server-driven, rendered by the stock client; classic menus rather than the `Call.menuBuilder` DSL because a plain
  menu is enough for five buttons and stays valid across client UI changes):
  - *Lobby menu*: `Call.menu`, six episodes per page (running first, then newest), two lines per button: `scenario sSEED` and
    `model (harness) | wave W/WIN | score raw (normalised) | won/lost/running`; buttons *< Newer*, *Running only*, *Refresh*, *Older >*.
    Choosing one starts the mirror and sends `Call.connect(ip, port)` (`core/NetClient.java:393-394`); the redirect host is `127.0.0.1` for loopback
    clients, else `--public-host` (default: the machine's site-local IPv4). A running episode opens at its live edge, a finished one replays from the start.
  - *Replay controls* (`MirrorMenus.java`): opened on join, reopened with `/menu` (aliases `/m`, `/controls`). It is a remote control: every press is
    followed by the menu again (after the new world has loaded when the press moved the replay); *Close* hides it.
    Rows: Pause/Resume, 1x 2x 4x 8x; -10 turns, -1, +1, +10 turns; < Wave, Wave >, < Event, Event >; Timeline..., Jump to live (Go to end for a
    finished episode), Restart; Camera follow/free, Labels on/off, Episode list, Close. The message shows the badge (below), turn, game time, wave, speed,
    the number of spectators and a timeline bar (`>` playhead, `|` wave, `!` core hit or end; green `=` played).
  - *Timeline panel*: 0/25/50/75/100 %, one button per wave seen in the log (W1, W2, ...), and *Events...*, a list of 14 events around where you are
    (wave spawned, core hit, losses, end) with game time; each goes to 2 s before the event.
  - Chat commands (shared by everyone watching; a chat line says who did what): `/seek <turn | tTICK | wWAVE | PERCENT% | +N | -N | start | live>`,
    `/next` and `/prev [wave|event|core|loss]`, `/speed 1|2|4|8`, `/pause`, `/live`, `/follow`, `/labels`, `/menu`, `/lobby` (back to the episode list).
  - *Follow the agent*: `Call.setCameraPosition` to the agent's builder unit (or its core when it is dead) at 30 Hz for spectators in follow mode
    (`/follow` frees it, per spectator).
  - *HUD text* (`Call.setHudText`, 4 Hz, 4-6 lines at the top centre under the stock wave bar): the badge **LIVE** (green: a running episode, caught up),
    **BEHIND LIVE m:ss** (orange, running, trailing) or **REPLAY** (finished episode; "REPLAY - end" at the end), scenario and agent,
    turn/limit, game time, wave/win wave, speed or *paused* or *waiting for the game*, the timeline bar, core items (5), the last two tool calls and the
    agent's last team message. Everything that originates from the agent (tool arguments, chat) is untrusted: `[` is escaped so it cannot restyle the
    HUD, values are capped and the chat line is quoted. `~` after the speed marks an approximate branch (see Seeking).
  - *World labels* (`Call.labelReliable`, 2 Hz, fixed ids so they refresh instead of stacking): `+ block` on the first six pending build plans, `x block`
    on deconstruction plans, `> unit` on the target of every commanded unit; `/labels` or the menu switches them off for everyone. The stock client
    already draws the builder's active plan and beam (the unit snapshot carries `plans`), so the labels only add the queue.
    There are no engine "markers": `Call.createMarker` is `called = Loc.server`, i.e. it would write into the mirror's own world state.

## Seeking

Everything is measured in game ticks of the logged episode. A seek (menu, `/seek`, `/next`, stdin `seek`/`seek_turn`/`live`) is queued and carried out by the
mirror's main loop between steps (never inside an engine frame); a newer request replaces a waiting one, and a seek leaves at least twice its own
duration before the next starts, so clicking cannot keep a core busy next to the live game. It picks the cheapest of three ways to reach the tick
(estimated from the measured fast-forward rate, `ff_ticks_per_second`; `--seek-budget`, default 6 s, is how long an *exact* way may take):

| Way | Exact? | When |
| --- | --- | --- |
| `continue`: fast-forward from where the mirror is | yes, if the mirror is on the exact timeline | forward seeks (and Jump to live) |
| `replay0`: load the start (map + seed, as `mdb replay`) and fast-forward | yes | backward seeks; Restart; also re-establishes the exact timeline after a keyframe branch |
| `keyframe`: load the newest keyframe at or before the target (with its extras) and fast-forward | the keyframe's own state hashes exactly; what follows is a branch (the save omits bullets in flight, unit AI, conveyor item phases), flagged `~` in the HUD and `exact_timeline: false` | only when no exact way fits the budget (very long or heavy episodes) |

While fast-forwarding the mirror **mutes broadcast traffic** (`SpectateNetProvider`): clients receive no entity snapshots or reliable calls for a world they
are not looking at (those would be replayed on the world they load next); once per second each spectator gets a progress HUD text and an empty entity
snapshot (which resets the client's 20 s "no snapshots" timeout). At the end the world is sent to every spectator once (`Call.worldDataBegin` + a world
stream, the flow `ServerControl.reload` uses), the controls reappear, and playback continues at the chosen speed. Every keyframe passed on the way is still
snapshotted and compared with the live hash (the live game snapshotted there, and a snapshot is visible in the state hash): `seeks[]` in the mirror status
records `method`, `exact`, `ms`, `keyframes_checked/ok` and the state `hash` at the landing tick.

Targets: *turn N* = the end of that turn's `wait`; *wave N*, *next/prev event* use `Timeline.java`, built from the `wait` results in `transcript.jsonl`
(the events the agent was told about, with exact ticks: `wave_spawned`, `core_damaged`, `core_destroyed`, `building_destroyed`, `unit_lost`, `game_over`;
a wave without such an event falls back to the turn that first showed it; core hits and losses within 10 s of each other are one entry). Seeks land 2 s
before the event. The log of a running episode is followed, so new waves and events appear as they happen; seeking beyond the log goes to the live edge.

*Jump to live* is a forward seek to the newest logged row: exact when the mirror is on the exact timeline (it normally is: it never needs a reload),
so unlike the old keyframe jump it does not start a drifting branch. A mirror started for a running episode (`--start live`, what the lobby does) opens
there; a finished episode opens at tick 0.

## Files and commands

| What | Where |
| --- | --- |
| Lobby / mirror launcher | `mdb spectate` (`mdb/spectate.py`), `java ... mdb.worker.spectate.SpectateMain lobby|mirror` |
| Mirror, lobby, HUD, spectator rules | `worker/src/main/java/mdb/worker/spectate/` |
| Headless test client | `mdb.worker.spectate.client.SpectateClient` (a real `NetClient` over `ArcNetProvider`, stub UI) |
| Tests | `uv run pytest tests/test_spectate.py` (needs the built worker; ~1 min; one episode, at most a mirror + client or lobby + mirror + client at once) |
| Mirror status | `runs/.spectate/mirrors/<ep>/status.json` (state, tick, lag, spectators, keyframe checks, resyncs, joins with hash sections, rejected actions) and `mirror.log` |
| Mirror stdin commands (`--watch-stdin`) | `{"cmd":"speed","value":2}`, `{"cmd":"pause","value":true}`, `{"cmd":"live"}`, `{"cmd":"seek","tick":N}`, `{"cmd":"seek_turn","turn":N}`, `{"cmd":"run_to","turn":N}`, `{"cmd":"quit"}` |
| Mirror options | `--start begin|live`, `--seek-budget S` (also `mdb spectate --seek-budget`), `--snapshot-ms 60`, `--speed 1|2|4|8|max` |
| Headless client | `SpectateClient --steps "say:/seek t5000|wait:2|menu:Replay controls:8|report|sleep:3"`: chat lines, waiting for worlds, pressing menu buttons by index, entity counts; it also runs the real `NetClient` timeouts and client snapshots, and fails if the server drops it |

A mirror also runs stand-alone: `java ... SpectateMain mirror --run-dir runs/EP --data-dir DIR --port 6568 --speed max --exit-at-end --status-file F`
replays at full speed, checks every keyframe and exits (a cheap "does this log still replay exactly?" check without a second live worker).

## What the spectator sees, and how close it is to a normal game

The mirror is an ordinary server; the stock client does what it does in any multiplayer game. What that means for fidelity:

| Aspect | State |
| --- | --- |
| Units, buildings, items, power, waves | Exact on the mirror (bit-exact replay, hash-checked at every keyframe); the client gets them by world stream, entity snapshots and block snapshots like on any server |
| Unit motion | Entity snapshots every **60 ms** (the engine default is 200 ms: units stepped at 5 Hz; `--snapshot-ms`). The client interpolates between them. Camera follow is set at 30 Hz (was 10 Hz) |
| Bullets, effects, sounds, weapon fire | Not sent: the client simulates them from the synced state (unit snapshots carry `mounts`, aim and `isShooting`; turrets and drills update on the client), exactly as on any server. They are plausible but not identical to the server's bullets (a shot may look like a miss while the server counted the hit). Nothing the engine draws is missing because of the mirror, but nothing is replayed bit-exactly either |
| Pause and waiting for the live game | The engine state is set to *paused*, so the clients freeze (before, bullets and units carried on against a stopped server) |
| Speed above 1x | The server steps faster, the client still simulates at 1x: units jump between snapshots and bullets fly at normal speed. Fine for skimming, not for watching a fight; use 1x for that |
| Build plans | The unit snapshot carries the builder's queue, so the stock client draws the active plan and the beam; the extra labels (`+ block`, at most six) show the queue and can be turned off (`/labels`) |
| Team colours | Spectators are on a core-less team (200) because the engine would spawn a unit for a player on a team with a core (and entity ids are part of the state hash). Buildings and units keep their real team colours; the stock core-items panel is empty for team 200, so the items are in the HUD text |
| HUD | Four to six lines, top centre under the stock wave bar, instead of eight; tool calls reduced to the last two. Agent chat is the quoted `says:` line |
| Camera zoom, sound volume, UI scale | Client side; the server cannot set them |
| After a keyframe reload (hash mismatch recovery, or a `keyframe` seek) | A branch: the world is hash-identical at the keyframe, then drifts (bullets in flight, unit AI and conveyor item phases are not in the save). Marked with `~` in the HUD and `exact_timeline: false` in the status; Restart or any seek that fits the budget goes back to the exact timeline |

## Limits and known approximations

- Every keyframe is written with `keyframes/turn-N.extras.json` (generator states, entity id counter, update id, internal time). A reload
  restores them, so the reloaded world hashes **exactly** like the live keyframe (`keyframe_hash_exact` in `seeks[]`, `hash_exact` in `resync_log[]`; tested by
  `test_keyframe_seek_is_a_hash_exact_but_approximate_branch`). What follows is a branch that drifts. Measured (ground-zero reference episode, restore keyframe turn 40, compare with
  the exact timeline tick by tick; `{"cmd":"dump"}` writes every building and unit field of a mirror for diffing): the first hash part to differ is `building_items`/`teams` **1 tick** after the
  restore (core copper off by two items), `buildings`/`tiles` after 5, `units` after ~600, `bullets` after ~3000. Field-level diff of what the save + extras still omit:
  1. **Which buildings are awake.** `Groups.build` holds only updating buildings; idle ones (empty conveyors, ...) are removed by `Building.sleep()`. After a load all are awake (97 vs 78 in that world).
  2. **The update order of `Groups.build`** (`index__build`): history-dependent (a woken building is appended, a removed one is swapped with the last), so the loaded order differs and items move in a different order.
  3. **Transient building fields:** conveyor item positions `xs/ys` (the save quantises them to bytes) and `minitem/mid/clogHeat`, router `time`, the dump rotation `cdump`, drill `timeDrilled`, turret `shootWarmup/warmupHold`, `timer` intervals.
  4. **Units:** the agents' units are created again on restore (new entity ids, plans re-queued, `ConstructBuild.progress` and the construction cost taken from the core differ), enemy AI state (targets, retarget timers), bullets in flight, `BlockIndexer` list orders, flow-field caches, `Time.run` tasks.
  Items 1-3 are fixable: an experiment capturing every primitive/array field of every building by reflection plus the `Groups.build` order and the awake set (42 kB of extras per keyframe instead of 0.4 kB for 110 buildings) made all buildings
  field-identical after the restore (including update order). The world still diverged on the next tick because of item 4 (the builder's construction progress, then every enemy unit's AI), and exact continuation needs all of 4, so it was not merged:
  it would add size and a reflection dependency on engine internals for no exact result. Therefore **seeks do not depend on keyframes**: they re-simulate from the nearest exact source, the current exact timeline or tick 0 (a whole 57,000-tick episode in 0.3-0.5 s), and
  load a keyframe only past `--seek-budget`. Hash-mismatch recovery and the budget fallback remain branches; the status flags them.
- The mirror follows the live game at `speed` x real time, so with the model thinking it usually waits, but over a long episode it can fall far behind a
  fast live game. *Jump to live* fast-forwards the exact timeline (about 60,000 ticks/s on a ground-zero sized world, so a 15-minute catch-up takes about 1 s;
  a heavy world with hundreds of units is far slower and falls back to a keyframe once the estimate exceeds `--seek-budget`).
- A mirror is shared: every spectator on it sees the same tick and every control press moves everyone. A spectator joining a mirror that is already
  playing starts wherever it is.
- Fog, Erekir and multi-team episodes are as unsupported here as in the worker.
- Spectators are not told about episodes that start after they opened the menu: press *Refresh* (or `/episodes` in the lobby).
- The seek speed bounds how long the world is frozen: a seek that has to replay an hour of a 1,000-unit game would take minutes (the clients are kept
  alive and see the progress text, but they cannot watch meanwhile). Lower `--seek-budget` to prefer a keyframe branch on such episodes.

## Measured (this machine: Ryzen 5 7600, 12 threads, `-Xmx512m`; reference bot episodes, fresh logs)

Seek latency, one mirror, no client, full-speed fast-forward (`ms` is the whole seek: load or continue, fast-forward with hash checks, world state hash; sending the world to a
client adds a few ms for ~20 kB):

| Episode | Ticks / turns | ff rate | Forward seek (continue) 25 / 50 / 75 / live | Backward seek (replay from 0) to 50 % / 25 % / start |
| --- | --- | --- | --- | --- |
| survival/ground-zero-15 | 56,977 / 135 | 63k ticks/s | 468 / 325 / 259 / 311 ms | 535 / 239 / 29 ms |
| survival/frozen-forest-15 | 10,931 / 78 | 57k | 136 / 52 / 82 / 107 ms | 118 / 46 / 22 ms |
| survival/stained-mountains-10 | 14,017 / 89 | 80k | 156 / 61 / 117 / 170 ms | 159 / 103 / 41 ms |
| lab/power-grid | 36,000 / 120 | 137k | 178 / 88 / 68 / 51 ms | 160 / 74 / 8 ms |
| attack/legion | 5,107 / 31 | (prior 20k) | 141 / 41 / 61 / 91 ms | 102 / 40 / 18 ms |

(each forward seek jumps a quarter of the episode, 3-14k ticks; every keyframe passed was hash-checked: all ok.) Menu presses add the world reload on the client (a loading
screen of well under a second on loopback).

Accuracy: seeks by `continue` and `replay0` land on the same state hash as the live game at every keyframe turn, and a mid-turn tick reached forward from the start and again
backward from the end has the identical hash (`test_seek_backward_and_forward_lands_on_the_exact_state`); the mirror reports `resyncs: 0` through all seeks. A `keyframe`
seek hashes exactly at the keyframe tick and differs afterwards (tick 5,000 of ground-zero: a different hash than the exact one).

The live episode: with a mirror following it at 1x (start at the live edge, status polling) the reference bot's ground-zero episode takes 2.29 s against 2.25 s alone (noise). While
the mirror seeks to a random tick four times a second (the worst case, before seeks were rate-limited) the live episode took about +20 % (2.27 s -> 2.7 s), +10 % with the mirror
pinned to other cores, and no change with a busy Python loop on another core, so it is shared-cache/memory contention between two JVMs and not CPU time. With the rate limit
(a seek waits twice its own duration) a handful of seeks per episode still costs about +10-12 % *during* the seeks; following costs nothing measurable.

## For the owner: what to verify by hand with the real desktop client

The headless client proves the protocol, the world, the server-driven packets, the timeouts and the hashes. It cannot show whether the stock UI draws them
well. Please check once with a v160.7 desktop client (same build, or it is kicked):

1. `mdb spectate`, then **Join Game**: the lobby is listed without typing (LAN) and shows version 160 / "official"; across subnets use the `host:6567` field.
2. Episode list: two-line buttons readable (scenario + seed; model, wave, score, status), paging (*Older >*, *Running only*, *Refresh*); a running episode is marked `>` and opens at its live edge, a finished one at its start; the camera ends up on the agent.
3. **Jump to live** (the reported bug): press it on a running and on a finished episode; the screen goes through a short loading state and then shows the game again, the menu comes back, you stay connected; wait one minute afterwards to be sure. Repeat after pausing.
4. Every other control, each with a wait: 1x/2x/4x/8x, Pause/Resume, -10/-1/+1/+10 turns, < Wave / Wave >, < Event / Event >, Timeline (0-100 %, W1..Wn, Events...), Restart, Camera, Labels, Episode list (back to the lobby and pick another episode), `/seek 20`, `/seek w5`, `/seek t3000`, `/seek 50%`, `/seek -5`, `/next core`. Check you are never disconnected and the controls menu reappears after a world reload.
5. The picture is right after a seek backward/forward (buildings, units, wave and items match the HUD; nothing of the previous position is left over), and a long seek shows the "Seeking ... N%" HUD instead of a frozen or black screen.
6. Camera: follow mode keeps the builder centred and the motion looks smooth (30 Hz); `/follow` frees it and arrow keys/WASD pan; you have no unit and cannot place blocks.
7. HUD text: 4-6 lines at the top centre, readable at 1080p and on a small window; the badge (LIVE green / BEHIND LIVE / REPLAY) is clear; the timeline bar shows waves (`|`) and core hits (`!`); it does not overlap the stock wave bar or the minimap badly. Does the text still overlap anything on your screen (tell me where)?
8. Labels: pending-plan labels appear, refresh without flicker, are not too many, disappear when built; `/labels` turns them off; the builder's own plan outline and beam are drawn by the stock client.
9. Units look smooth at 1x (60 ms snapshots). Is a paused replay completely still (bullets, units)? At 4x the picture is chunky by design.
10. Two clients at once: controls are shared and each press moves both; chat works; neither sees the other's chat go to the agent (it cannot).
11. Leave while watching: the mirror JVM exits ~30 s later (`ps`), the lobby keeps listing the episode.
12. A client of a different build (e.g. v155) is kicked with the version message, not crashed.
13. Watching a really live episode (`mdb serve` + `mdb baseline` / a model): "BEHIND LIVE m:ss" while trailing, *waiting for the game* while the model thinks, the list showing "running" and the current wave, and new waves/events appearing in the timeline as the game goes on.
