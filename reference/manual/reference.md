# reference: How to read this reference

Chapter `reference` (start here). Text is hand-written; every rule cites the Mindustry v160.7 source.

## reference.conventions: Units, fields and citations
- **Source paths** are relative to `core/src/mindustry/` of the engine source (tag v160.7). A citation `world/Block.java:1453-1464` is a file and line range; a method is cited by its whole body.
- **Time.** 60 ticks = 1 second. Content records keep engine tick values for cooldowns (`reload`, `craftTime`, `drillTime`) and give rates per second or minute under `calc`.
- **Length.** Records give lengths in tiles (suffix `_tiles`); one tile is 8 world units (`Vars.tilesize`). Raw engine fields such as `Turret.range` are world units.
- **Absent means default.** A boolean that is missing is false, a number that is missing is 0, `size` missing on terrain is 1. Keys you may rely on being present are listed per type in `list_content`.
- **Records are generated** from the running engine (`refgen`) and checked with `refgen --verify` (measured within 2%). The manual explains rules; numbers for a particular block, unit or item come from `lookup`.
- **Names.** Internal names (`graphite-press`) and English names (`Graphite Press`) both work, any case.
Source: `Vars.java:135` (`tilesize`), `core/Logic.java:524-528` (one frame is one tick).
