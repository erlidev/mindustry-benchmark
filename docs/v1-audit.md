# v1 audit: code against `docs/spec.md`

Audit of 2026-11-06 (tree at commit `1b4e68e` plus this audit's fixes). Scope: everything in the spec except the "Deferred feature" table
(checked separately in section B). Statuses: **done**, **partial**, **missing**, **deviates** (spec says X, code does Y, unapproved),
**deviates (approved)** (owner decision or finding recorded in `docs/STATUS.md`). "Fixed here" marks a gap this audit closed
(tests in `tests/test_v1_audit.py` unless noted). Evidence is a path or a test; nothing here was re-measured except where stated.

**Counts (section A, 154 rows):** done 130, partial 10, missing 4, deviates 1, deviates (approved) 7, n/a 2. Section B: all 8 deferred features done (the `mlog` metric/mode names are now reserved explicitly). Rows closed after the audit (2026-11-06, second pass): Docker image, self-reported lane, reference-tool usage, `mlog` reservation, container pool default; the counts above predate that pass.

## Remaining work (prioritized)

| # | Item | Why it matters | Effort |
| --- | --- | --- | --- |
| 1 | **Official-map attack scenarios** (outpost/stronghold/fortress/legion/fungal-pass) and the open fortress/legion decision (armed turrets make both reference bots score 0) | Attack is a v1 scenario family; the easy tier was calibrated against harmless turrets. Another agent owns this; not audited | in progress |
| 2 | ~~**Campaign reference bots** for ch2 and serpulo-full~~ **shelved** (owner, 2026-11-06: scores are pass/fail, so no reference scale is needed). Still open: an agent play of `serpulo-full` (the 20 h budget is untested) and of `ch2` (found: frozenForest holds its wave timer behind the objective chain, `docs/scenarios.md`) | Whether each campaign scenario is passable by a model | operator time |
| 3 | ~~**Single Docker image**~~ **done** (`docker/Dockerfile`, 374 MB, `docker/smoke_test.py` passes; `docs/harness.md` "The benchmark image") | Spec "Packaging" | done |
| 4 | ~~**`ucontrol build` plan outcomes** reported afterwards~~ **done**: `ucontrol_build_rejected` events (`EventLog.watchLogicBuilders`; reasons `banned`, `not_unlocked`, `invalid_placement`) | Spec "Rules, fog and displays" | done |
| 5 | ~~**`wait` interrupt on sector captured** (campaign)~~ **done**: `sector_captured` / `sector_lost` always end a `wait` (`StepConditions`, `Campaign.captureSerial`) | Spec "Core rule: conditions that always interrupt" | done |
| 6 | ~~**Leaderboard "self-reported" lane**~~ **done**: `mdb import-runs` makes self-reported bundles (`bundle.json` `lane`), `mdb leaderboard` prints verified and self-reported apart with a web column | Spec "Fairness"/"Reporting rules" | done |
| 7 | **Campaign port gaps**: launch pads / Accelerator launch paths, derelict carry-over on a lost sector, research pooling order of the desktop UI; validation against the desktop client | Documented in STATUS; no client in this environment | 1-2 days, needs a client |
| 8 | **Pilot runs to choose observation sizes** on 2-3 models (spec open item) and a published human play-test per scenario | Open research item; sizes are enforced by ceilings in tests, not tuned by pilots | operator time |
| 9 | **UnitAssembler support** (payload delivery, command-position tool, active-plan readout) | Spec "Rebuild plans and unit assemblers". Assemblers exist only on Erekir, so this belongs with the Erekir campaign | with Erekir |
| 10 | ~~Report **reference-tool reliance per model**~~ **done**: `metrics.json` `efficiency.reference_calls`/`reference_by_tool`; leaderboard per model and per scenario (count, share of tool calls, mix by tool) | Spec "Logged" | done |
| 11 | Owner decisions: digest `notes` are truncated at 1,200 chars (spec: whole notes in every digest); default pool is 2 episodes on the host (the Docker image defaults to the container's CPU cores via `MDB_MAX_EPISODES=auto`); spec checkboxes that are done (see C) | Deviations that need a yes/no | minutes |
| 12 | Real-client checks of spectating (owner checklist in `docs/spectating.md`), cross-hardware float determinism | Cannot be done headless here | manual |

## A. Requirement table

### Overview, version pinning, architecture

| Requirement | Spec section | Status | Evidence | Note |
| --- | --- | --- | --- | --- |
| Exactly Mindustry v160.7, commit/Arc/build tooling pinned | Version pinning | done | `engine/scripts/fetch-engine.sh`, `build-engine.sh`, `engine/patches/apply.py`, `AGENTS.md` | Build flags `-Pbuildversion=160.7 -PshowCommitHash`; Gradle 9.3.1 wrapper from the tag |
| Worker refuses to start if `Version.build != 160`, warns on revision | Version pinning | done | `Engine.java:127-134` | |
| `server_info`: engine version, commit, Arc hash, benchmark revision, scenario-pack version, content hash | Version pinning | done | `Episode._t_server_info`, `tests/test_v1_audit.py::test_server_info_and_episode_json_carry_the_pinned_identity` | Fixed here: Arc hash and `pinned_commit` were missing; `scenario_pack` (pack, revision, scenario and map sha256) was missing. `engine_commit` is the HEAD of the *patched* engine tree (`bd654860...`), so `pinned_commit` (`17012d61...`) is now reported next to it |
| Every episode log records those values | Version pinning | done | `episode.json` (`engine`, `reference`, `scenario_pack`) | Fixed here (reference identity and pack info added) |
| Content hash covers all content names/ids/key stats | Version pinning | done | `ContentHash.java`; manifest `engine_content_hash` | |
| Spectating needs the same build (client kicked otherwise) | Version pinning | done | engine `NetServer` check; `tests/test_spectate.py` | Not exercised with a wrong-build client |
| Five components, rules only in service/worker, adapter thin | Architecture | done | `mdb/server.py` (translation only), `mdb/episode.py`, worker | |
| Game API in "any" language; reference harness Python | Architecture | done | Python service (STATUS 2026-11-05 decision) | |

### Engine worker

| Requirement | Spec section | Status | Evidence | Note |
| --- | --- | --- | --- | --- |
| Headless launcher, fixed step delta 1, `Core.graphics` mock, no `ServerControl` | Engine worker | done | `Engine.java`, `FixedGraphics.java` | Stepping by a `HeadlessApplication` subclass that starts no thread |
| English bundle before content creation | Engine worker | done | `Engine.java` (bundle load before `createBaseContent`) | |
| Worker RPC: info, load, apply, step, observe, snapshot, restore | Engine worker | done | `docs/worker-rpc.md`, `tests/test_worker_smoke.py` | Plus gameplay/observe/campaign RPCs |
| Determinism patches (pathfinder, formations, ordered sets, sounds, RNG seeding, snapshot extras) | Engine worker | done | `engine/patches/0010-0050`, `Determinism`, `SnapshotExtras`; `tests/test_determinism.py` (slow) | Fog patches skipped (deferred). Gate met 36,000 ticks x 10 runs x 4 cases |
| Snapshots are branch points; replay re-simulates from start | Engine worker | done | `mdb/replay.py`; STATUS 1B | |
| Minimap colours (`block_colors.png`, `loadColors`) | Engine worker | done | `build-engine.sh`, `Engine.java`, `MapInfo.minimap` | |
| Results from `GameOverEvent.winner`, not `state.won` | Engine worker | done | `EventLog.winner`, `StepConditions.check` | |
| Same-seed first-frame mismatch resolved | Engine worker | done | STATUS 1B: 0 of 130 boots; owner accepted | The residual risk is the owner's call |
| 16-17x real time, ~2 s boot, 160-190 MB RSS | Engine worker (capacity) | deviates (approved) | STATUS 1A table | Not requirements; measured faster (1,900x idle) and 195-200 MB RSS |

### Sessions and episode lifecycle

| Requirement | Spec section | Status | Evidence | Note |
| --- | --- | --- | --- | --- |
| One MCP connection = one slot; slot token is the only credential | Sessions | done | `mdb/server.py` bearer, `test_unauthorized_requests_get_401` | |
| Operator API separate from the agent endpoint | Sessions | done | `/operator/v1` on its own port and token; `test_operator_api_create_list_abort_export` | |
| Streamable HTTP at `/mcp/v1`; stdio shim | Sessions | done | `mdb mcp-stdio`; `test_stdio_shim_forwards*` | |
| Tools only required; resources mirror tools | Sessions | done | `mdb/mcp_resources.py`; `test_resources_mirror_tools` | |
| `structuredContent` + `outputSchema` + compact text | Sessions | done | `ToolResult`, `mdb/render.py`; `test_tool_list_has_schemas_and_short_descriptions` | |
| No reliance on server notifications, sampling, Tasks | Sessions | done | JSON responses, no SSE (STATUS protocol entry) | |
| MCP revision | Sessions | deviates (approved) | STATUS 2026-11-05 "MCP protocol standardized" | Pinned to 2025-06-18 for every client; newer revisions behind `--mcp-protocol latest` |
| Lifecycle: created, loading, waiting_for_agents, running, finished, recycled | Sessions | done | `Episode.PHASES`, `test_lifecycle_requires_briefing` | |
| Game paused at tick 0 until every slot called `get_briefing` or join timeout (300 s) | Sessions | done | `Episode.check_deadlines`, `test_join_timeout_finishes_episode` | |
| Unfilled slots: forfeit / built-in AI / idle per scenario | Sessions | partial | `SlotSpec.unfilled` reserved (only `forfeit`) | Fixed here: the field is reserved and rejects other values; the AI/idle policies belong with multi-agent |
| Episode ends on win, loss, tick limit, turn/token budget, all resigned, abort | Sessions | done | `Episode._finish`; `test_turn_limit_finishes_and_scores`, `test_tool_call_budget`, `test_resign_ends_single_slot_episode` | "Token budget" is the tool-call budget (tokens are unavailable to an MCP server) |
| Worker recycled after the episode | Sessions | done | `Episode._abort_worker` | |
| `server_info`, `get_briefing`, `episode_status`, `resign` | Sessions | done | `mdb/tools.py`, tests above | Briefing has team, enemy team, rules, budgets; no teammates (single slot) |
| Reconnect with the same token resumes | Sessions | done | `test_reconnect_same_token_resumes` (unit and MCP) | Stateless HTTP |
| Stable error codes (`not_your_turn`, `invalid_placement`, `insufficient_resources`, `out_of_range`, `not_permitted`, `budget_exhausted`) | Sessions | partial | worker `ActionError`, `ApiError`; `api_manual('errors')` | All but `not_your_turn` are raised. Fixed here: `not_your_turn` and `conflict` are documented as reserved in `api_manual('errors')`; they need multiple slots |
| Invalid actions never crash an episode | Sessions | done | `call_tool` catches everything; `test_unknown_tool_and_invalid_params`, worker validation tests | |
| Slot has team, role label, tool allowlist, visibility policy | Sessions | done | `SlotSpec` (`role`, `tools`, `visibility`), `Episode.tool_allowed`, `test_slot_tool_allowlist_filters_dispatch`, `test_allowlist_is_applied_to_the_mcp_tool_list` | Fixed here: the allowlist was parsed but never enforced; now enforced in dispatch (`not_permitted`) and in `tools/list`. `visibility` accepts only `full` |

### Timing model

| Requirement | Spec section | Status | Evidence | Note |
| --- | --- | --- | --- | --- |
| Game advances only through `wait` | Timing | done | `Episode._t_wait` | |
| Mutating tools validated now, queued with pending ids | Timing | done | `Episode._queue`, `test_pending_queue_and_apply_at_next_wait` | |
| Pending listed separately from live state | Timing | done | digest `pending` | |
| All pending applied at the same tick, call order, re-validated; dropped ones reported | Timing | done | `_apply_pending`, `test_dropped_at_apply_reported_in_wait` | Slot rotation is moot with one slot |
| `wait(max_ticks, until)` bounds 30-3,600, early return not before the minimum advance | Timing | done | `test_until_fires_only_after_min_advance`, `test_max_wait_capped`, `test_wait_with_a_true_condition_still_advances` | Scenario may widen (`max_wait_ticks`, campaign 7,200) |
| Always interrupts: game over, core destroyed | Timing | done | `StepConditions.check` (`game_over`, `core_destroyed`) | |
| Always interrupts: sector captured | Timing | done | `StepConditions` (`sector_captured`, `sector_lost`); `tests/test_campaign.py::test_wait_stops_when_a_sector_is_captured`, `test_sector_loss_is_detected_and_not_the_end` | Fixed here |
| 13 optional conditions | Timing | done | `StepConditions.java`, `tools.UNTIL`; `test_wave_spawned_until`, `test_enemy_near_and_unit_lost`, `test_item_at_least_core_damage_and_game_over`, `test_building_*`, campaign `research_affordable` | |
| `wait` returns ticks, events (type, tick, position, entity), dropped actions, digest | Timing | done | `Episode._t_wait` | |
| `min_advance_ticks` 30, `action_cost_ticks` 5, `max_actions_per_call` 64, `max_calls_per_turn` 50 | Timing | done | `scenario.Timing`; `test_min_advance_and_action_cost`, `test_max_calls_per_turn_and_actions_per_call` | |
| `max_ticks`, `max_turns`, `max_tool_calls` per episode | Timing | done | `Timing`, `test_tick_limit_clamps_wait`, `test_turn_limit_finishes_and_scores` | |
| `turn_deadline_seconds` 600 safety net, flagged in the log | Timing | done | `check_deadlines`, `test_turn_deadline_forces_min_wait` | |
| Lockstep mode | Timing | done | `Timing.mode` | |

### Observation tools

| Requirement | Spec section | Status | Evidence | Note |
| --- | --- | --- | --- | --- |
| Status digest: tick, wave, countdown, enemies, next 3 waves | Observation | done | `Episode._digest`, `Digest.java`, `test_wave_info_and_digest_size` | |
| Cores (positions, health, items, capacity), power lines, units + cap, queue, alerts, objectives, notes, messages | Observation | done | `_digest`; `get_status(full=true)` has positions and capacity | Compact by design: unchanged sections are not repeated |
| Notes included in every digest | Observation | deviates | `NOTES_IN_DIGEST = 1200` | Notes over 1,200 chars are cut with a pointer to `notes_read`; context-light principle in AGENTS.md. Needs an owner decision (remaining work 11) |
| Item rates per minute from deltas between turns | Observation | done | `_digest`, `test_digest_rates_and_changes_only` | |
| `get_map_info`, `observe_region` (<=64x64), `find_ores`, `list_buildings`, `inspect` (with `sense`), `list_units`, `power_graphs`, `wave_info`, `minimap` | Observation | done | `mdb/tools.py`; `test_region_limits_and_encoding`, `test_find_ores_list_buildings_units_minimap`, `test_agent_visibility.py` | `get_map_info` also gives the ground route and an ASCII overview (STATUS 663a97c) |
| `screenshot` (not in the spec) | Observation | deviates (approved) | STATUS 2026-11-06 screenshot entry; `tests/test_screenshot.py` | An addition, not a deviation from a requirement; owner-requested |
| Tile coordinates, origin-tile addressing, rotation 0..3 | Observation | done | `api_manual('coordinates')` (added here) | |
| Buildings listed from `team.data().buildings` | Observation | done | `Listing.java` | |
| Fog of war, minimap colours, results gaps | Observation | done | see Engine worker | Fog deferred (section B) |

### Action tools

| Requirement | Spec section | Status | Evidence | Note |
| --- | --- | --- | --- | --- |
| Slots are real server-side players with loopback connections, distinct uuids, anti-spam removed, respawn after 60 ticks | Action tools | done | `net/` (stub provider, `PlayerManager`); `test_add_player_and_digest`, `test_respawn_after_death`, `test_rotate_and_no_antispam` | |
| `move_unit` | Action tools | done | `Actions.java`, `test_move_unit_and_transfer_items` | Unit is moved per tick by the worker (a remote player's unit does not move by velocity; STATUS 2A) |
| `build(plans[])` pre-checked with `Build.validPlace`, queued with `addBuild` | Action tools | done | `Actions.planProblem`, `test_invalid_placement_codes`, `test_insufficient_resources_and_range` | |
| `build` out of build range | Action tools | deviates (approved) | STATUS 2A | A warning by default (plans wait for the unit); `opts.range = "strict"` gives `out_of_range` |
| `build_line` with `normalizeLine`, conveyor auto-bridging re-implemented | Action tools | done | `test_build_line_auto_bridge_over_obstacle` | Simplified bridge DP (one hop per blocked run); documented in STATUS 2A |
| `build_schematic`, `schematicsAllowed` enforced by the API | Action tools | done | `test_build_schematic`, `test_schematics_allowed_flag` | |
| `deconstruct` with `validBreak`, refund x `deconstructRefundMultiplier` | Action tools | done | `test_deconstruct_refund_and_errors` | |
| `cancel_plans` | Action tools | done | `test_cancel_plans_drops_pending` | |
| `rotate` / `configure` for all listed block kinds | Action tools | done | `test_rotate_and_no_antispam`, `test_config_value_kinds`, `test_configure_sorter_bridge_and_errors`, `test_power_node_link_list` | Bridges are linked explicitly; power nodes auto-link |
| `command_units`, `set_stance` (10 commands, stances incl. per-item) | Action tools | done | `test_command_units_requires_command_ai`, `test_command_units_with_command_ai` | Only `CommandAI` units respond |
| `transfer_items` within 220 world units | Action tools | deviates (approved) | STATUS 663a97c | Range kept; added deposit cooldown, one stack, game-time travel (human parity). Labs set `onlyDepositCore` |
| `team_chat` (<=150 chars), `ping` | Action tools | done | `test_chat_ping_and_plans` | `team_chat` skips `NetClient.sendChatMessage` (its 500 ms wall-clock gate); logged and fires `PlayerChatEvent` |
| Construction rules (range 220 wu, gradual payment, bans, limits, core protection, unlocks) | Action tools | done | engine-enforced via `Build.validPlace`; `test_banned_and_not_buildable`, `test_fresh_start_unlocks_and_not_unlocked` | |
| Rebuild plans: scenarios set `ghostBlocks=false`, or list and clear tools | Action tools | done | `list_buildings detail=ghosts`, `cancel_plans ghosts=true`; `test_rebuild_plans_can_be_listed_and_cleared`, `test_team_plans_after_destruction` | Fixed here: the worker had `team_plans`/`clear_team_plans` but no tool exposed them |
| `UnitAssembler`: payload delivery, command-position tool, active-plan readout | Action tools | missing | `Records.assembler` (reference only) | Erekir-only block; remaining work 9 |

### Game reference

| Requirement | Spec section | Status | Evidence | Note |
| --- | --- | --- | --- | --- |
| Generated from the pinned engine, identical for everyone, hash in `server_info` | Game reference | done | `worker/.../refgen`, `reference/manifest.json`, `test_manifest_hash_matches_files` | |
| Always on in v1; closed-book reserved | Game reference | done | `scenario.knowledge` / `knowledge_tools: false` rejected; `test_deferred_features_keep_their_reserved_names_and_say_so` | Fixed here: the name was an "unknown key", now an explained rejection |
| 11 tools incl. `reference_index`, `read_manual`, `lookup`, `list_content`, `search_reference`, `recipe_graph`, `compare`, `rules_summary`, `tech_tree`, `mlog_reference`, `api_manual` | Game reference | done | `mdb/reference_tools.py`, `campaign_tools.py` (`tech_tree`), `tests/test_reference.py` | `tech_tree` is listed in campaign episodes only, as the spec says |
| Results <= ~4,000 tokens with `cursor`; free; counted toward budgets | Game reference | done | `test_result_size_ceilings`, `PRE_JOIN_OK` | |
| English names and case-insensitive matches, `did_you_mean` | Game reference | done | `test_names_resolve_case_insensitively_and_misses_suggest` | |
| BM25 search | Game reference | done | `reference.py` BM25 | |
| Records with common + type-specific fields, derived stats | Game reference | done | `Records.java`, `test_every_content_entry_has_a_record_and_every_stat_maps_to_a_field`, `test_lookup_records_and_derived_stats` | 721 records |
| Campaign `unlocked` / `researchable` flags | Game reference | done | `mdb/campaign.py` (`Ctx.unlocked`) | |
| Mechanics manual: every chapter, every section cites source lines | Game reference | done | `reference/manual/*.md`, `test_manual_has_every_spec_chapter_and_cited_sections`, `test_manual_citations_point_into_the_engine_source` | |
| `refgen --verify` within 2% | Game reference | done | `reference/verify.md`, `build-reference.sh` | |
| No leakage of scenarios/scoring | Game reference | done | `test_no_scenario_or_scoring_information_in_the_reference` | |
| Reference calls logged | Game reference | done | `transcript.jsonl` has every call; `efficiency.reference_calls`/`reference_by_tool` per episode, leaderboard aggregate per model; `test_efficiency_reports_reference_tool_usage`, `test_import_runs_makes_a_self_reported_bundle_and_the_leaderboard_separates_lanes` | Fixed here (second pass) |
| `api_manual` topics turns, coordinates, actions, errors, costs | Game reference | done | `mdb/manual.py`, `test_api_manual_has_the_topics_the_spec_names_and_the_reserved_codes` | Fixed here: `turns`, `coordinates`, `costs` were missing |
| 40 `hint.*` prompts shipped | Game reference | done | `reference/hints.json` | |

### Mindustry Logic

| Requirement | Spec section | Status | Evidence | Note |
| --- | --- | --- | --- | --- |
| `write_processor`, `link_processor`, `read_processor`, `validate_mlog`, `mlog_reference` | Logic | done | `mdb/tools.py`, `Mlog.java`, `test_write_read_processor_roundtrip` | `link_processor` takes `add` / `remove` lists (spec: `targets`) |
| Validation pipeline (16 tokens, strings, labels, 1,000 statements, noop warnings, canonicalise, 16,000 bytes, install via `tileConfig`) | Logic | done | `test_validate_mlog_pipeline`, `MdbLogicProbe` | |
| Micro/logic/hyper only; world processors never available | Logic | done | `Actions.java:957,1014`, `Actions.checkBlock` (`isPlaceable`) | |
| Processor `rand` seeded per episode | Logic | done | `Determinism.reseed` seeds `GlobalVars.rand` | |
| Unit control rules (`logicUnitControl/Build/Deconstruct`) | Logic | done | engine rules, `ScenarioRules` passthrough | |
| `ucontrol build` plan outcomes reported afterwards | Logic | done | `EventLog.watchLogicBuilders`, `tests/test_worker_gameplay.py::test_ucontrol_build_rejections_are_reported`, `..._of_a_banned_block_is_reported` | Fixed here: event `ucontrol_build_rejected` (block, x, y, reason), once per plan per step |
| Processor text is `untrusted_text` | Logic / Fairness | done | `Episode._t_read_processor`, `test_message_block_text_is_marked_untrusted_and_capped` | Fixed here: the print buffer was returned as `text`, uncapped. `vars` string values are not yet marked |

### Game modes and scenario specification

| Requirement | Spec section | Status | Evidence | Note |
| --- | --- | --- | --- | --- |
| Scenario YAML: map, rules, slots, budgets, scoring; validated against `Rules` | Scenarios | done | `mdb/scenario.py`, `ScenarioRules.prepare` (`invalid_rules` with did-you-mean), `test_scenario_rule_validation` | |
| Spec's example scenario parses verbatim | Scenarios | done | `test_the_example_scenario_of_the_spec_parses_verbatim` | Fixed here (conformance test) |
| Engine modes survival / attack / pvp / sandbox | Scenarios | done | `Engine.load` | pvp/sandbox load; no scenario uses them |
| Rules scenarios use most (bans, loadout, waves, map area, logic, per-team rules) | Scenarios | done | `ScenarioRules`, `test_attack_mode_team_rules` | |
| Objectives (13 types) polled after every tick | Scenarios | done | `StepConditions.objectiveCompleted`, `Digest.java` | `show_objectives` default true (STATUS 663a97c) |
| Built-in opponents: waves, buildAi, rtsAi | Scenarios | done | scenario rules; `test_enemy_turrets_of_cheating_attack_scenarios_are_armed_and_shoot` | |
| Attack-mode `infiniteResources` quirk handled | Scenarios | done | `ScenarioRules.apply`, runtime check in STATUS | Scenarios set team rules explicitly |
| Families: lab, survival, attack, campaign | Scenarios | partial | `scenarios/` (4 lab, 4 survival, 4 attack plus `fungal-pass` in progress, 3 campaign) | Attack family being reworked on official maps by another agent (remaining work 1) |

### Campaign mode

| Requirement | Spec section | Status | Evidence | Note |
| --- | --- | --- | --- | --- |
| Serpulo campaign, per-episode data dir, own settings and saves | Campaign | done | `worker/.../campaign/`, `tests/test_campaign.py` | |
| Re-implemented: enter sector, sector saves, auto unlocks, research, launching, game over | Campaign | partial | `Campaign.java`, `Research.java`, `Launch.java` | No launch pads / Accelerator paths; research pools in id order; a lost sector regenerates fresh (STATUS m5). Not validated against the desktop client |
| Campaign rules fixed: difficulty normal, invasions off | Campaign | done | `Campaign.java` | |
| Tools: `campaign_overview`, `sector_info`, `tech_tree`, `research`, `launch`, `travel_to_planet` | Campaign | done | `mdb/campaign_tools.py` | `mine` added for human parity (approved) |
| `mine` (hand mining) | Campaign | deviates (approved) | STATUS m5, 663a97c ("a person can mine with the alpha") | Addition, not in the spec's tool list |
| Universe turn every 2 game minutes (other bases' production) | Campaign | done | `Campaign`/`Universe` port | Deterministic (game time) |
| Presets: 29 named; hidden ones excluded from score | Campaign | done | `PresetDump`, STATUS m5 (46 + 3 = 49 reconciled) | |
| Sector loss detected by the worker | Campaign | done | `Campaign.settle`, `test_sector_loss_is_detected_and_not_the_end` | |
| Capture saves the sector (headless) | Campaign | done | `test_capture_saves_unlocks_and_launch_gating` | |
| Full campaign episode (20 game hours) + chapters from published checkpoints | Campaign | done | `scenarios/campaign/*.yaml`, `mdb campaign checkpoint`, `test_checkpoint_restore_in_fresh_jvm_continues_the_save` | `serpulo-full` never played by an agent |
| Score: weighted ladder + tech fraction, ties by game time | Campaign | done | `mdb/campaign.py`, `test_score_components_and_ties` | |
| Checkpoint = copy of settings + saves; restore restarts the JVM | Campaign | done | `mdb/campaign.py` | |
| Campaign reference bots / baselines for every campaign scenario | Scoring | partial | `mdb/campaign_bots.py` (ch1 only) | Remaining work 2 |

### Multi-agent (deferred; fields only)

See section B. v1: one slot per episode, `ScenarioError` for more.

### Scoring and metrics

| Requirement | Spec section | Status | Evidence | Note |
| --- | --- | --- | --- | --- |
| Normalization `(x - idle) / (ref - idle)` clamped, unclamped superhuman margin | Scoring | **deviates (owner-approved 2026-11-06)** | `mdb/scoring.py` (`is_passed`), `docs/scenarios.md` "Scenario files" | Replaced by a pass condition per scenario: primary result `passed` + `tool_calls_to_pass` / `turns_to_pass` / `ticks_to_pass`; the raw metric is a secondary diagnostic. Owner: "we don't need absolute scores, just whether it can actually pass a level or not, and maybe the number of tool calls it needs" |
| Idle and scripted reference baselines, generated and fingerprinted | Scoring | **deviates (owner-approved)** | `scenarios/baselines.json`, `mdb baseline generate`, `test_scenario_loads_is_public_and_has_sanity_baselines` | No longer anchors a scale: kept as sanity runs (idle must fail, a reference bot should pass) |
| Survival metric and tie-breaks (core hp, building value lost) | Scoring | done | `scoring.py`, `test_outcome_tracker_values_buildings_by_cost` | |
| Attack metric (win + ticks, partial = enemy core health removed, tie = own value lost) | Scoring | done | `test_scoring_attack_orders_wins_above_partial_credit` | |
| Production metric (items per minute over the last 5 min; power variant) | Scoring | done | `test_production_window_uses_last_minutes_only` | |
| Campaign metric | Scoring | done | see Campaign | |
| Efficiency metrics: turns, calls, ticks, tokens, invalid-action rate, actions per minute, wall-clock | Scoring | done | `Episode._finish`, `metrics.json` | Tokens from the reference harness via the operator API |
| Headline = mean over seeds with 95% bootstrap CIs | Scoring | **deviates (owner-approved)** | `mdb/leaderboard.py`, `test_summary_groups_by_scenario_and_model_with_pass_rate_and_effort`, `test_wilson_interval` | Pass rate over seeds with a 95% Wilson interval and the median tool calls among passes; campaign rows add per-sector milestones |
| At least 5 seeds per scenario and model | Scoring | done | `mdb run --seeds` default 5; leaderboard footnote | |
| Systems rows: model + harness + version; Models rows: model + reasoning setting | Scoring | done | `leaderboard.summarize`, `test_rows_are_model_plus_reasoning_and_different_settings_are_not_merged` | Fixed here: reasoning was stored but not shown, and bundles with different settings merged |
| Every score links to action logs; replay with `mdb replay` | Scoring | done | rows carry `episode`/`run_dir` | |
| Human play-testers' results published alongside | Scoring | missing | none | Operator process, not code |

### Fairness, sandboxing, anti-cheat

| Requirement | Spec section | Status | Evidence | Note |
| --- | --- | --- | --- | --- |
| No mods/plugins, no `js` console, no `ServerControl`; worker reachable only over stdio | Fairness | done | `Engine.java` mods gate, stdio JSON-RPC | |
| Worker checks its content hash against the pinned value at startup | Fairness | done | `mdb/pins.py::engine_problems`, `Episode.start`, `test_a_worker_with_the_wrong_content_hash_is_refused` | Fixed here: the worker computed the hash but nothing compared it. The check is in the service (the worker has no pinned value) and also covers the version string and Arc hash |
| Observations filtered by team; fog deferred, whole map shown | Fairness | done | documented in `api_manual('observation')` | |
| Knowledge tools public and identical | Fairness | done | `test_no_scenario_or_scoring_information_in_the_reference` | |
| Models track: only MCP tools, no provider web/code tools | Fairness | done | `harness/agent.py`, `run.py` (`tools` note), `test_system_prompt_states_the_fixed_rules` | |
| Self-run harnesses declare their web setting; results labelled self-reported | Fairness | done | `mdb episode create --harness/--harness-version/--model/--web` -> `episode.json`/`metrics.json` `declared`; `test_episode_create_flags_record_a_self_reported_setup` | Recording fixed in the first pass; `mdb import-runs` + the leaderboard's separate self-reported lane (web column) added in the second (`test_import_runs_...`). Joining the verified lane still needs an operator re-run |
| Verified Systems runs: Inspect Docker sandbox, egress limited, scratch per slot | Fairness | done | `docker/compose.yaml`, `gateway.py`, `mdb/inspect_tasks.py`, `test_docker_sandbox_reaches_only_the_mcp_endpoint` (opt-in) | A full `claude_code`/`codex_cli` run was not smoke-tested here (STATUS) |
| Private scenario pack, never committed, mounted at run time | Fairness | done | `MDB_PRIVATE_SCENARIOS`, `test_private_pack_is_mounted_from_the_environment` | Rotation per revision is an operator process |
| `untrusted_text` fields, capped at 500 chars per item | Fairness | done | `api_types.cap_untrusted`, applied to every tool result in `call_tool`; `test_every_tool_result_is_capped_even_if_a_handler_forgets` | Fixed here: only some handlers capped. Message-block text (`cfg`) and the processor print buffer are now moved to `untrusted_text` (`mark_text_config`) |
| Harness system prompt says `untrusted_text` is data | Fairness | done | `harness/prompt.py` | |
| Audit: replay a random 10% of submitted episodes, any on request | Fairness | done | `mdb audit` (`replay.cmd_audit`), `test_audit_command_replays_the_sample_and_fails_on_a_mismatch`; `mdb replay` | Fixed here: only single-episode replay existed |
| Chat/enemy message blocks hidden in PvP; opponent shown as `Opponent` | Fairness | n/a | PvP deferred | |

### Logging, replays, spectating

| Requirement | Spec section | Status | Evidence | Note |
| --- | --- | --- | --- | --- |
| `transcript.jsonl` (wall-clock and tick timestamps), `actions.jsonl`, `episode.json`, `metrics.json`, `final.msav` | Logging | done | `Episode.call_tool/_t_wait/_finish`, `test_transcript_has_every_call_with_tick` | |
| Replay format: initial save, seed, per-turn action lists; exact replay | Logging | partial | `initial.msav`, `actions.jsonl`; `test_replay_*` | Replay re-loads the scenario map with the seed; `--from-initial-save` does not reproduce (documented in `docs/harness.md`) |
| Keyframes every 10 turns and at the end with state hash | Logging | done | `test_keyframes_every_ten_turns`, `keyframes.jsonl` | |
| Live spectating via mirror worker + lobby, harmless spectators, in-game UI | Logging | done | `worker/.../spectate/`, `tests/test_spectate.py` (14) | Headless client only; owner checklist for the real client (remaining work 12) |
| Polished UI / dashboard | Logging | n/a | deferred | |

### Reference harness and run tooling

| Requirement | Spec section | Status | Evidence | Note |
| --- | --- | --- | --- | --- |
| Reference harness: ordinary MCP client, one fixed system prompt, provider adapters, fixed reasoning per model | Harness | done | `harness/`, `harness/models.yaml`, `test_anthropic_conversion_roundtrip_and_usage`, `test_openai_*` | |
| Context policy: last 8 turns full, older = own calls only, digest + notes | Harness | done | `harness/context.py`, `test_context_keeps_last_eight_turns_in_full_and_reduces_older_to_calls` | |
| Server-side 8 KB notes (`notes_read`, `notes_write`) in every digest | Harness | partial | `test_notes_limit_and_digest` | 8 KB limit enforced (`notes_too_large`); digest shows the first 1,200 chars (see Observation) |
| Provider errors retried with backoff, not charged; output tokens capped per turn | Harness | done | `test_provider_errors_are_retried_without_touching_budgets`, `timing.max_output_tokens_per_turn` | |
| Inspect runner; generic container recipe | Harness | done | `mdb/inspect_tasks.py`, `docker/Dockerfile`, `compose.generic.yaml` | Recipe config-validated only |
| `mdb episode create --scenario ... --seed ...` prints tokens and URL | CLI | done | `mdb/cli.py`, `docs/playtest.md` | Plus `--override`, and (fixed here) `--model/--harness/--harness-version/--web` |
| `mdb run --scenario-set core-v1 --model <id> --harness reference --seeds 5` | CLI | done | `mdb/run.py`, `test_mdb_run_with_mock_builder_then_replay` | `--harness` accepts only `reference` (others: Inspect) |
| `mdb replay <episode>` verifies hashes and score | CLI | done | `test_replay_reference_baseline_matches_exactly_and_detects_tampering` | |
| `mdb leaderboard <bundle...>` with 95% CIs | CLI | done | `test_summary_groups_by_scenario_and_model_with_margin_and_efficiency` | |
| One Docker image with JDK, engine, worker, service, adapter, public pack | Packaging | done | `docker/Dockerfile` (target `service`; `harness` target = generic recipe base), `compose.service.yaml`, `compose.private.yaml`, `docker/smoke_test.py` | Pinned JDK 17.0.21 by digest; engine built from the pinned commit (`ENGINE_FROM=engine-built`) or copied from a local `engine/dist` (`engine-local`); private pack mounted, not in the image; 374 MB |
| Worker pool defaults to the number of CPU cores | Packaging | done | image sets `MDB_MAX_EPISODES=auto` (`--max-episodes auto` = affinity/cgroup CPUs; smoke test: `--cpus 3` -> 3); `test_max_episodes_defaults_and_auto_means_cpu_cores` | Host `mdb serve` default stays 2 (AGENTS.md "Host limits") |
| Outputs per episode (`final.msav`, metrics, episode.json...) | Outputs | done | see Logging | |

## B. Deferred features: reserved names and toggles

All verified by test (`tests/test_v1_audit.py::test_deferred_features_keep_their_reserved_names_and_say_so` unless noted). "Fixed here"
means the name used to be an "unknown key" error or was silently ignored.

| Deferred feature | Reserved name | v1 behaviour | Status |
| --- | --- | --- | --- |
| Fog of war | `rules.fog`, `rules.staticFog` | `fog: true` -> `ScenarioError` (service) and `fog_unsupported` (worker; `test_fog_rejected`, `test_scenario_rule_validation`). `staticFog` accepted, inert with fog off | done |
| Erekir campaign | `campaign.planet: erekir`, tool `travel_to_planet` | planet -> `ScenarioError` "v1 is Serpulo only"; the tool answers `not_permitted` (`tests/test_campaign.py::test_fresh_start_unlocks_and_not_unlocked`); `erekir` and `fog` manual chapters ship | done |
| Multi-agent teams / PvP | `scenario.slots` (list), slot `role`, `tools`, `visibility`, `unfilled`; modes `pvp`; errors `not_your_turn`, `conflict`; status `still_waiting` | More than one slot -> `ScenarioError` explaining the deferral; `visibility`/`unfilled` accept only `full`/`forfeit` (fixed here); `pvp` mode loads but has no scenario; error codes and `still_waiting` documented as reserved in `api_manual` (fixed here) | done |
| Token-clock and real-time | `timing.mode: token_clock | real_time`, `timing.ticks_per_1k_output_tokens`; operator `report_tokens` | Each is rejected with a message naming the deferred mode (fixed here); the token-count reporting path exists and feeds `efficiency.output_tokens` | done |
| mlog-only track, logic displays | `mode`/`metric` `mlog` (none), processors in normal play; `draw` is a no-op headless | No `mlog` metric is accepted (`METRICS`); the name is not parsed, so a scenario using it gets the "not implemented" metric error listing the valid ones | done: `mlog` metric and `mode: mlog` give an explained rejection (`test_deferred_features_keep_their_reserved_names_and_say_so`); a typo still lists the valid metrics |
| Closed-book / open-book | `knowledge: closed | open_book`, `knowledge_tools: false` | Rejected with an explanation (fixed here); reference always on | done |
| Hidden community presets | n/a | Not in the ladder or the score (STATUS m5) | done |
| Polished spectator UI / dashboard | n/a | Server-driven menus, HUD, labels in the official client | done |

The `mlog` name was the only reserved name not explicitly recognised; it now has its own explained rejection (as metric and as mode)
and every other unknown metric keeps the old error.

## C. Spec checkboxes that are now true (the owner edits the spec)

Done in code or STATUS but unticked in "Risks, open research and milestones": prove the stub network provider and loopback
connection (players work end to end: `test_worker_gameplay.py`); run the preset dump (STATUS m5); prototype the headless sector save
manager (m5); port research, unlocks and launching (m5, not validated against a desktop client); runtime-test the attack-mode
`infiniteResources` quirk (STATUS 2026-11-05 m4 and `test_attack_mode_team_rules`); decide on hidden community presets (excluded;
46 files + 3 extra = 49 reconciled); generate the reference and pass `refgen --verify`; confirm `content.loadColors()`; prototype the
mirror worker and lobby. Still open: "Choose observation sizes with pilot runs on 2-3 models" (remaining work 8).

## D. Owner-approved deviations (from `docs/STATUS.md`)

| Deviation | Where recorded |
| --- | --- |
| Human-parity hand transfers: range + one stack + deposit cooldown in game time, `onlyDepositCore` in the four labs, wait stretched up to 1,800 ticks | STATUS 2026-11-06 "human-parity hand transfers" (owner decision) |
| `build` out of range is a warning by default; `opts.range = "strict"` gives `out_of_range` | STATUS 2026-11-05 milestone 2A |
| MCP revision pinned to 2025-06-18 for every client; newer behind `--mcp-protocol latest` | STATUS 2026-11-05 "MCP protocol standardized" (owner decision) |
| Tool-list ceiling 10,000 tokens | STATUS 2026-11-06 milestone cleanup (owner) |
| `show_objectives` default on; digest carries objectives, issues, income; `get_map_info` carries route and overview | STATUS 2026-11-06 663a97c (owner report) |
| `mine` (hand mining) in campaign episodes; hidden presets excluded from the ladder | STATUS 2026-11-06 milestone 5 |
| `screenshot` tool (software compositor in a separate render JVM) | STATUS 2026-11-06 screenshot entry |
| First-frame nondeterminism closed as "not reproducible, 0 in 130" | STATUS 1B, accepted 2026-11-05 (spec checkbox) |
| Scoring is pass/fail (`passed`, `tool_calls_to_pass`, `turns_to_pass`, `ticks_to_pass`; raw metric secondary) instead of idle/reference normalization with a superhuman margin | STATUS 2026-11-06 "pass/fail scoring" (owner decision) |
| Host default concurrency 2 episodes (the Docker image uses CPU cores) | AGENTS.md "Host limits" |

Documented deviations with no explicit owner sign-off (listed in the table above as **deviates**): digest notes truncation;
`link_processor` parameter names; simplified conveyor auto-bridging; `team_chat` bypassing `NetClient`; campaign port gaps
(launch pads, pooling order, derelict carry-over).

## E. What this audit changed

Commits `64b7c5c`, `1b48794`, `4d830fc`, `f3c0c0f`, `1b4e68e`. Code: `mdb/pins.py` (new), `mdb/episode.py`, `mdb/scenario.py`, `mdb/api_types.py`,
`mdb/server.py`, `mdb/manual.py`, `mdb/render.py`, `mdb/replay.py` (`mdb audit`), `mdb/cli.py`, `mdb/tools.py`, `mdb/leaderboard.py`.
Tests: `tests/test_v1_audit.py` (new, 30), `tests/test_leaderboard.py`, `tests/fake_worker.py`. No scenario YAML, map, bot, baseline or
Java file was touched, so every baseline fingerprint is unchanged.

## F. Results at the end of the audit

- `uv run ruff check .`: 2 errors, both in other agents' untracked in-progress files (`engine/scripts/plan_siege.py:177`, `mdb/attack_bots.py:69`, B007 unused loop variable); everything this audit touched is clean.
- `uv run pytest`: **266 passed, 1 skipped, 1 failed, 11 deselected (slow)** in 202 s. The one failure, `tests/test_scenarios.py::test_pack_composition`, is the attack agent's untracked `scenarios/attack/fungal-pass.yaml` not being in the `PACK` list yet; it failed identically before this audit's first change.
- The new tests (`tests/test_v1_audit.py`, 30) use the fake worker and run in under a second; the full run exercised the real engine through the existing suites, one JVM at a time. No JVM was left running.

