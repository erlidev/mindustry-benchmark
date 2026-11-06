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
  `speed` x real time (1x default; 2x, 4x, pause from the menu), tails the files the live service is still appending to, **waits when it has
  caught up**, and never touches the live worker (the cost is reading files, about one more core when playing). At every keyframe row
  it snapshots, hashes and compares with `keyframes.jsonl`; on a mismatch it reloads that live keyframe (`keyframes/turn-NNNN.msav`),
  re-adds the agents and re-sends the world to every spectator, which shows as a small jump. *Jump to live* does the same with the newest keyframe.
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
  - *Lobby menu*: `Call.menu` with one button per episode. Choosing one starts the mirror and sends `Call.connect(ip, port)`
    (`core/NetClient.java:393-394`); the redirect host is `127.0.0.1` for loopback clients, else `--public-host` (default: the machine's site-local IPv4).
  - *Replay controls*: opened on join, reopened with `/controls`. Buttons 1x, 2x, 4x, Pause/Resume, Jump to live, Camera follow/free, Episode list.
    Chat shortcuts: `/speed 1|2|4`, `/pause`, `/live`, `/follow`, `/lobby`. Controls are shared by everyone; a chat line says who changed what.
  - *Follow the agent*: `Call.setCameraPosition` to the agent's builder unit every 100 ms for spectators in follow mode (`/follow` frees it).
  - *HUD text* (`Call.setHudText`, 4 Hz): scenario and agent, tick, turn/limit, wave/win wave, speed, "N s behind live" or "live",
    turns/tool calls/ticks left, core items, the last four tool calls and the agent's last team message.
    Everything that originates from the agent (tool arguments, chat) is treated as untrusted: `[` is escaped so it cannot restyle the HUD,
    values are capped and the chat line is quoted.
  - *World labels* (`Call.labelReliable`, 2 Hz, re-sent with fixed ids so they refresh instead of stacking, at most 24): `+ block` on each pending build
    plan, `x block` on deconstruction plans, `> unit` on the target of every commanded unit. There are no engine "markers": `Call.createMarker`
    is `called = Loc.server`, i.e. it would write into the mirror's own world state.

## Files and commands

| What | Where |
| --- | --- |
| Lobby / mirror launcher | `mdb spectate` (`mdb/spectate.py`), `java ... mdb.worker.spectate.SpectateMain lobby|mirror` |
| Mirror, lobby, HUD, spectator rules | `worker/src/main/java/mdb/worker/spectate/` |
| Headless test client | `mdb.worker.spectate.client.SpectateClient` (a real `NetClient` over `ArcNetProvider`, stub UI) |
| Tests | `uv run pytest tests/test_spectate.py` (needs the built worker; ~1 min; one episode, at most a mirror + client or lobby + mirror + client at once) |
| Mirror status | `runs/.spectate/mirrors/<ep>/status.json` (state, tick, lag, spectators, keyframe checks, resyncs, joins with hash sections, rejected actions) and `mirror.log` |
| Mirror stdin commands (`--watch-stdin`) | `{"cmd":"speed","value":2}`, `{"cmd":"pause","value":true}`, `{"cmd":"live"}`, `{"cmd":"run_to","turn":N}`, `{"cmd":"quit"}` |

A mirror also runs stand-alone: `java ... SpectateMain mirror --run-dir runs/EP --data-dir DIR --port 6568 --speed max --exit-at-end --status-file F`
replays at full speed, checks every keyframe and exits (a cheap "does this log still replay exactly?" check without a second live worker).

## Limits and known approximations

- Every keyframe is written with `keyframes/turn-N.extras.json` (generator states, entity id counter, update id, internal time). A reload
  restores them, so the reloaded world hashes **exactly** like the live keyframe (`resync_log[].hash_exact` in the mirror status; tested by
  `test_jump_to_live_restores_the_keyframe_exactly_and_playback_continues`). It is still a branch point: the save omits transient state (bullets in
  flight, unit AI, conveyor item phases; measured: a restored copy of a ground-zero episode differs from the original in building items by the next
  keyframe, 10 turns later). So after a reload the mirror may mismatch again at later keyframes in a busy episode and reload again (every 10 turns;
  20-50 ms plus the world re-sent to each spectator). An exact mirror needs no reloads at all (see STATUS). Logs from before this change have no extras files and still reload, inexactly.
- The mirror follows the live game at `speed` x real time, so with the model thinking it usually waits, but over a long episode it can
  fall far behind a fast live game. Use *Jump to live* (latest keyframe, up to 10 turns behind).
- Seeking backwards is not offered. Fog, Erekir and multi-team episodes are as unsupported here as in the worker.
- Spectators are not told about episodes that start after they opened the menu: press *Refresh* (or `/episodes` in the lobby).

## For the owner: what to verify by hand with the real desktop client

The headless client proves the protocol, the world, the server-driven packets and the hashes. It cannot show whether the stock UI draws them
well. Please check once with a v160.7 desktop client (same build, or it is kicked):

1. `mdb spectate`, then **Join Game**: the lobby is listed without typing (LAN) and shows version 160 / "official"; across subnets use the `host:6567` field.
2. The episode menu opens on join, the buttons read well (long scenario/agent names), picking one redirects within a few seconds and the camera ends up on the agent.
3. Camera: follow mode keeps the builder unit centred; `/follow` frees it and arrow keys/WASD pan; check that you cannot walk a unit (you have none) or place blocks.
4. HUD text: position, size and line wrapping of the 6-8 line block; colours; it must stay readable at 1080p and on a small window.
5. Labels: pending-plan labels appear, refresh without flicker, and disappear when the plan is built; command-target labels for commanded units
   (not covered by the automated tests: the reference bot never commands units).
6. Controls menu: 1x/2x/4x/pause/jump to live behave, the chat line announces the change, and the world reload on *Jump to live* does not leave the client stuck on a loading screen.
7. Two clients at once: controls are shared; chat between them works; neither sees the other's chat go to the agent (it cannot).
8. Leave while watching: the mirror JVM exits ~30 s later (`ps`), the lobby keeps listing the episode.
9. A client of a different build (e.g. v155) is kicked with the version message, not crashed.
10. Watching a really live episode (`mdb serve` + `mdb baseline` / a model): the "N s behind live" counter, waiting while the model thinks, and the episode list showing "running" and the current wave.
