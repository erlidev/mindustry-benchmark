# Screenshots: the `screenshot` tool and the render worker

`screenshot(x, y, w, h, scale?, highlight?, grid?)` returns a PNG of what the real game draws for a tile rectangle, plus a short text
legend. It exists because `minimap` is one colour per tile: a screenshot shows real sprites, rotations, items on belts, turrets, units,
ore, floors, team colours, damage and the builder's plans, so an agent can read the layout the way a player does.

```
screenshot()                                    # 32x32 tiles around your builder, 16 px per tile
screenshot(x=113, y=43, w=32, h=32, highlight=["conveyor", "enemies", "copper"], grid=8)
screenshot(x=97, y=25, w=64, h=64, scale=8, highlight=["path", "spawns"])
```

Example images (reference bot's neighbourhood on Ground Zero, built with `debug_place`): `docs/img/screenshot-base.png`
(32x32 tiles, scale 16, highlights `conveyor`, `enemy_units`, `duo`, grid 8) and `docs/img/screenshot-overview.png` (64x64, scale 8, `path`, `cores`).

## Contract

- **Read-only, no game time.** Counts as an ordinary read call (call budgets, `max_tool_calls`); never advances the game, never changes it.
- **Coordinates are tiles, like every other tool**: `x` = left tile, `y` = bottom tile, `w`,`h` tiles (default 32, max 64). **+y is up**: the top
  image row is the highest y, as in the game and in `observe_region`. Rulers with tile numbers run along the left and bottom edges; `grid=N` draws a
  line through the centre of every tile whose x or y is a multiple of N. The result (text and `structuredContent` `read`, because some clients such as Claude Code show only the structured part) gives the exact mapping:
  `tile x = x0 + floor((px - 28) / scale)`, `tile y = y0 + h - 1 - floor(py / scale)` (28 px = width of the left ruler).
- `scale` is pixels per tile: 8, 16 (default) or 32. The longest plot side is capped at 1280 px (so 64 tiles at scale 8 or 16, 40 at 32), which keeps
  the image below the size vision models downscale and context-cheap. Regions outside the map are clipped (the text says so). `x`/`y` default to the area around your builder.
- **Cost in context** (vision tokens are about width x height / 750): 32x32 @16 = 540x526 px, about 380 tokens; 64x64 @8 about 390; 64x64 @16 (1052x1038) about 1,450;
  40x40 @32 about 1,500. The tool description and schema add about 220 tokens to `tools/list`.
- **Highlights** (`highlight`, up to 8 strings, each gets a colour and a number in the legend; "in view" = inside the rectangle):

  | Spec | Outlines |
  | --- | --- |
  | a block name (`conveyor`, `Mechanical Drill`) | every such building |
  | a unit name (`dagger`, `flare`) | every such unit (ring) |
  | an item name (`copper`, `sand`) | its ore tiles (filled) |
  | `enemies`, `enemy_units`, `enemy_buildings`, `units`, `own_units`, `buildings`, `own_buildings` | by team (relative to your team) |
  | `cores`, `damaged` | core buildings; buildings below full health |
  | `spawns` | ground spawn points with the drop-zone circle |
  | `path` | the ground route from each spawn to your core (the engine's `costGround` flow field, as in `get_map_info`) |
  | `plans` | your queued build plans and the actions you queued this turn |
  | `"x,y"` | a tile (crosshair) |

  Unknown specs are listed in `notes` with suggestions; the rest still render.
- **Build plans** are drawn as translucent ghosts like the client's: the builder's queue (strong) and actions validated this turn but not applied yet (faint).
- **Fog** is off in v1, so everything is visible. When fog arrives the render worker must apply the slot team's visibility (enemy units/buildings through `inFogTo`,
  undiscovered tiles as black), as for every other observation tool.

## How it works

```
live episode worker --snapshot (SaveIO, read-only)--> game API service --restore--> render worker (second JVM, --render)
                                                                                    SoftBatch + the game's own draw code --> PNG
```

1. **The live game is never drawn from.** The service takes the live worker's `snapshot` (the same call keyframes use; measured: the state hash is identical
   before and after any number of screenshots, `tests/test_screenshot.py`), restores it into a *separate* JVM and renders there. If the live state hash is
   unchanged since the previous screenshot, the restore is skipped. The builder's plan queue is not in a save, so the service reads it with `slot_plans` (a read-only RPC) and passes it along.
2. **The render worker is `mdb.worker.Main --render`**: the normal worker started with a flag that enables the `render` RPC (the live worker refuses it). It starts lazily on the first
   screenshot (about 1.5 s including the JVM and atlas), stays for the episode, and is closed with it (`Episode._abort_worker`). `-Xmx600m`, about 320-400 MB resident.
3. **Drawing** (`worker/src/main/java/mdb/worker/render/`): the game's real atlas (`sprites.aatls` + pages, shipped in `engine/dist/assets/sprites` by `build-engine.sh`) is installed as
   `Core.atlas` with page textures that have no OpenGL behind them (`SoftTexture`), and `content.load()` binds every block, unit and floor region exactly as the client does.
   `SceneRenderer` then follows `Renderer.draw`: floor layers (`FloorRenderer.cacheChunkLayer` logic, incl. edges and ore overlays), block shadows (the 1 px/tile shadow map, bilinear),
   static walls, buildings (`BlockRenderer`: cached and dynamic draw paths, cracks, team overlay), all drawable entities (`Groups.draw`: units, bullets, puddles, fires), build plans, and the
   map-edge darkness. Everything is the game's own `Block.drawBase`/`Building.draw`/`Unit.draw` code; `SoftBatch` is an Arc `Batch` that sorts by z like `SpriteBatch` and rasterises quads
   (bilinear sampling from box-filtered mip levels of each sprite) into an int array instead of sending them to a GPU. `Annotate` adds rulers, grid and highlights with Java2D and a built-in 3x5 digit font.
   The real `Renderer` object is constructed over a no-op GL (`NoGL`) because block code reads `renderer.blocks.cracks`, `renderer.fluidFrames`, shader uniforms and so on; its event listeners are dropped.
4. Determinism and hygiene: the render JVM shares nothing with the live one; the output does not depend on a GPU, a display or the driver, so the same snapshot always gives the same pixels on any host.

### Why not a real GL renderer (options considered)

| Option | Verdict |
| --- | --- |
| Official client (Arc's SDL3 backend; no LWJGL in v160.7) with `SDL_VIDEODRIVER=offscreen` and EGL (Mesa llvmpipe, or NVIDIA via EGL device) | Needs libSDL3 natives, a GL driver and the whole client (assets, UI, audio stubs): 1 GB+ heap, host-dependent pixels (driver, antialiasing), unavailable in CI/containers without GPU libs. Highest fidelity (shaders), highest cost; not attempted. |
| Xvfb in a container | No Xvfb on the host; same client weight as above plus a container hop per screenshot. |
| EGL pbuffer bindings from Java for Arc's `GL20` | Nothing in the tree provides them (no LWJGL/JOGL); a hand-written FFI layer for ~150 GL calls just to push sprites. |
| **Software compositor over the game's own draw code (chosen)** | Reuses the real sprite atlas and draw logic, so rotations, conveyor items, turret parts, unit layers, team colours and build plans are the game's; pure JVM, ~320-400 MB, deterministic, 10-120 ms per frame. Loses GPU-only effects (see below). |

The renderer is deliberately a library over any loaded world (`SceneRenderer.render(x, y, w, h, scale, viewer, plans)` returns a framebuffer), so spectating can reuse it later
(thumbnails of a mirror's world for the lobby/episode list, replay contact sheets, a web viewer fed by the mirror) without a GPU or a display on the server.

## Fidelity: what is not the client's pixels

- Shader effects are skipped: animated water/slag/tar distortion (liquid floors are the plain tile art), shields/force fields, build beams, bloom, ambient lighting on `lighting` maps, weather, weather/fog overlays.
- Particle effects, sounds, UI, names and chat bubbles are not drawn. Bullets in flight are not in a save, so a snapshot has none (turrets are drawn, shots are not).
- Sprite edges are not anti-aliased and use bilinear filtering from mipmaps like the client's linear filter, so fine pixel art at scale 8 is softer than at 32.
- A block whose draw code throws is skipped (counted in the render worker's `draw_errors`); none were seen on the scenarios in the pack.

## Files

| What | Where |
| --- | --- |
| Tool schema, text | `mdb/tools.py` (`screenshot`), `mdb/render.py` (`r_screenshot`), `mdb/screenshot.py` (`text_summary`) |
| Service side (snapshot -> restore -> render, lifecycle, saved copies) | `mdb/screenshot.py`, `Episode._t_screenshot`; copies of what the agent saw go to `runs/<episode>/screenshots/` (first 60) |
| Render worker | `worker/src/main/java/mdb/worker/render/` (`RenderMethods` RPC, `SceneRenderer`, `SoftBatch`, `SoftTexture`, `RenderSetup`, `NoGL`, `Highlights`, `Annotate`) |
| RPC | `render` (render worker only) and `slot_plans` (any worker), `docs/worker-rpc.md` |
| Tests | `uv run pytest tests/test_screenshot.py` (needs the built worker; one live + one render JVM) |
