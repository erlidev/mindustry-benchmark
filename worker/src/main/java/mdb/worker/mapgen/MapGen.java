package mdb.worker.mapgen;

import arc.files.*;
import arc.struct.*;
import arc.util.*;
import mdb.worker.*;
import mindustry.content.*;
import mindustry.game.*;
import mindustry.io.*;
import mindustry.maps.Map;
import mindustry.world.*;

import java.io.*;
import java.util.*;

import static mindustry.Vars.*;

/**
 * Generates the small custom maps of the public development pack (scenarios/maps/*.msav) programmatically, so they are
 * reproducible and reviewable as code. Layouts are plain rectangles on purpose: the scripted reference bots use exact
 * coordinates, and the maps are the same for every seed.
 *
 * <pre>
 * java -cp mdb-worker.jar:mindustry-server.jar:assets mdb.worker.mapgen.MapGen --out scenarios/maps [--only name]
 * </pre>
 *
 * The saved file embeds a timestamp, so regenerating changes its bytes but not the world it loads (tests compare the
 * loaded state hash and the tile content, not the file hash). Scenarios record the file's sha256 in episode.json.
 */
public final class MapGen{
    private MapGen(){}

    interface Builder{ void build(Grid g); }

    /** Tile painting helpers. */
    static final class Grid{
        final int w, h;
        Grid(int w, int h){ this.w = w; this.h = h; }

        Tile t(int x, int y){ return world.tile(x, y); }

        void floor(Block f){
            for(int x = 0; x < w; x++) for(int y = 0; y < h; y++) t(x, y).setFloor(f.asFloor());
        }

        void floorRect(int x0, int y0, int x1, int y1, Block f){
            for(int x = x0; x <= x1; x++) for(int y = y0; y <= y1; y++) t(x, y).setFloor(f.asFloor());
        }

        void ore(int x0, int y0, int x1, int y1, Block ore){
            for(int x = x0; x <= x1; x++) for(int y = y0; y <= y1; y++) t(x, y).setOverlay(ore);
        }

        /** Rock walls around the playable area, 3 tiles thick. */
        void border(){
            for(int x = 0; x < w; x++) for(int y = 0; y < h; y++){
                if(x < 3 || y < 3 || x >= w - 3 || y >= h - 3) t(x, y).setBlock(Blocks.stoneWall);
            }
        }

        void wall(int x0, int y0, int x1, int y1, Block b){
            for(int x = x0; x <= x1; x++) for(int y = y0; y <= y1; y++) t(x, y).setBlock(b);
        }

        void put(Block b, int x, int y, Team team, int rot){
            t(x, y).setBlock(b, team, rot);
            if(t(x, y).build == null && !(b.size > 1)) throw new IllegalStateException("could not place " + b.name + " at " + x + "," + y);
        }

        void core(int x, int y, Team team){ put(Blocks.coreShard, x, y, team, 0); }
    }

    public static void main(String[] args) throws Exception{
        String outDir = "scenarios/maps", only = null, dataDir = null;
        for(int i = 0; i < args.length; i++){
            switch(args[i]){
                case "--out" -> outDir = args[++i];
                case "--only" -> only = args[++i];
                case "--data-dir" -> dataDir = args[++i];
                default -> { System.err.println("usage: MapGen --out DIR [--only name] [--data-dir DIR]"); System.exit(2); }
            }
        }
        Log.level = Log.LogLevel.warn;
        Log.useColors = false;
        Log.logger = (lvl, text) -> System.err.println("[" + lvl.name().toUpperCase() + "] " + Log.removeColors(text));
        if(dataDir == null) dataDir = java.nio.file.Files.createTempDirectory("mapgen").toString();
        Engine engine = new Engine(new Fi(new File(dataDir).getAbsoluteFile()));
        engine.boot();
        new File(outDir).mkdirs();
        OrderedMap<String, Object[]> maps = maps();
        for(var e : maps){
            if(only != null && !only.equals(e.key)) continue;
            Object[] spec = e.value; // w, h, description, builder
            generate(engine, new File(outDir, e.key + ".msav"), e.key, (Integer)spec[0], (Integer)spec[1], (String)spec[2], (Builder)spec[3]);
            System.err.println("wrote " + e.key + ".msav");
        }
        System.exit(0);
    }

    static void generate(Engine engine, File file, String name, int w, int h, String desc, Builder b){
        Rules rules = new Rules();
        rules.waves = false;
        rules.waveTimer = false;
        rules.fog = false;
        rules.attackMode = false;
        state.rules = rules;
        world.loadGenerator(w, h, tiles -> {
            tiles.fill();
            Grid g = new Grid(w, h);
            b.build(g);
        });
        state.rules = rules;
        StringMap tags = new StringMap();
        tags.put("name", name);
        tags.put("author", "mdb");
        tags.put("genfilters", "[]"); // the default filters would scatter random ores and boulders at every load
        tags.put("description", desc);
        Map map = new Map(new Fi(file), w, h, tags, true);
        state.map = map;
        try{
            MapIO.writeMap(new Fi(file), map);
        }catch(IOException e){
            throw new UncheckedIOException(e);
        }
    }

    // ------------------------------------------------------------------ the maps

    static OrderedMap<String, Object[]> maps(){
        OrderedMap<String, Object[]> m = new OrderedMap<>();
        m.put("lab-copper-lead", new Object[]{72, 56, "Lab: copper and lead fields east and west of the core.", (Builder)MapGen::labCopperLead});
        m.put("lab-graphite", new Object[]{72, 56, "Lab: a coal field east of the core.", (Builder)MapGen::labGraphite});
        m.put("lab-silicon", new Object[]{72, 56, "Lab: coal field east, sand floor around, a small coal patch by the core.", (Builder)MapGen::labSilicon});
        m.put("lab-power", new Object[]{72, 56, "Lab: a large coal field, copper and lead west of the core.", (Builder)MapGen::labPower});
        m.put("attack-outpost", new Object[]{100, 56, "Attack: a lightly defended enemy outpost 72 tiles east.", (Builder)g -> attackMap(g, false)});
        m.put("attack-stronghold", new Object[]{100, 56, "Attack: an enemy stronghold with hails and walls 72 tiles east.", (Builder)g -> attackMap(g, true)});
        m.put("attack-fortress", new Object[]{100, 56, "Attack: a fortified enemy base 72 tiles east, coal for graphite beside your core.", (Builder)g -> attackHard(g, false)});
        m.put("attack-legion", new Object[]{100, 56, "Attack: a fortified enemy base that builds dagger units, 72 tiles east.", (Builder)g -> attackHard(g, true)});
        return m;
    }

    static void base(Grid g, Block floor){
        g.floor(floor);
        g.border();
    }

    /** Core at (36,28). Copper x 44..63, y 24..33 east, lead x 9..28, y 24..33 west (mirrored through x=36). */
    static void labCopperLead(Grid g){
        base(g, Blocks.stone);
        g.core(36, 28, Team.sharded);
        g.ore(44, 24, 63, 33, Blocks.oreCopper);
        g.ore(9, 24, 28, 33, Blocks.oreLead);
    }

    /** Coal x 54..65, y 20..34. */
    static void labGraphite(Grid g){
        base(g, Blocks.stone);
        g.core(36, 28, Team.sharded);
        g.ore(54, 20, 65, 34, Blocks.oreCoal);
    }

    /** Darksand everywhere (drills on it give sand); coal x 52..63, y 26..30; a 2x2 coal patch at (43,28) next to where generators fit. */
    static void labSilicon(Grid g){
        base(g, Blocks.darksand);
        g.core(36, 28, Team.sharded);
        g.ore(52, 26, 63, 30, Blocks.oreCoal);
        g.ore(43, 28, 44, 29, Blocks.oreCoal);
    }

    /** Coal x 42..65, y 22..33; copper x 8..19, y 22..33 and lead x 8..19, y 36..45 west of the core. */
    static void labPower(Grid g){
        base(g, Blocks.stone);
        g.core(30, 28, Team.sharded);
        g.ore(42, 22, 65, 33, Blocks.oreCoal);
        g.ore(8, 22, 19, 33, Blocks.oreCopper);
        g.ore(8, 36, 19, 45, Blocks.oreLead);
    }

    /**
     * 100x56. Player core (14,28) with copper x 20..31, y 20..27 and lead x 20..31, y 30..37 beside it. Enemy (crux) core at
     * (86,28): ring of duos, copper walls on its west side; the stronghold has a foundation core (more health), hails, more duos and a second wall line.
     */
    static void attackMap(Grid g, boolean strong){
        base(g, Blocks.stone);
        g.core(14, 28, Team.sharded);
        g.ore(20, 20, 31, 27, Blocks.oreCopper);
        g.ore(20, 30, 31, 37, Blocks.oreLead);
        if(strong) g.put(Blocks.coreFoundation, 86, 28, Team.crux, 0);
        else g.core(86, 28, Team.crux);
        int[][] duos = strong
            ? new int[][]{{81, 24}, {81, 32}, {91, 24}, {91, 32}, {80, 28}, {93, 28}, {86, 22}, {86, 34}}
            : new int[][]{{82, 25}, {82, 31}, {90, 25}, {90, 31}, {80, 28}};
        for(int[] d : duos) g.put(Blocks.duo, d[0], d[1], Team.crux, 0);
        if(strong){
            int[][] hails = {{78, 24}, {78, 32}, {84, 21}, {84, 35}};
            for(int[] d : hails) g.put(Blocks.hail, d[0], d[1], Team.crux, 0);
        }
        // wall line west of the base
        for(int y = 22; y <= 34; y++) g.put(Blocks.copperWall, 77, y, Team.crux, 0);
        if(strong) for(int y = 20; y <= 36; y++) g.put(Blocks.copperWall, 75, y, Team.crux, 0);
    }

    /**
     * The harder attack maps (100x56). Player core (14,28); copper x 20..31, y 20..27 and lead x 20..31, y 30..37 beside it; a coal
     * field x 32..43, y 20..34 (graphite needs a press chain: the loadout has little graphite). Enemy foundation core at (86,28)
     * behind three wall lines, 14 duos and 6 hails; the legion variant adds a ground factory that keeps producing daggers.
     */
    static void attackHard(Grid g, boolean factories){
        base(g, Blocks.stone);
        g.core(14, 28, Team.sharded);
        g.ore(20, 20, 31, 27, Blocks.oreCopper);
        g.ore(20, 30, 31, 37, Blocks.oreLead);
        g.ore(32, 20, 43, 34, Blocks.oreCoal);
        g.put(Blocks.coreFoundation, 86, 28, Team.crux, 0);
        int[][] duos = {{81, 22}, {81, 34}, {91, 22}, {91, 34}, {80, 28}, {93, 28}, {86, 20}, {86, 36}, {80, 25}, {80, 31}, {83, 18}, {83, 38}, {89, 18}, {89, 38}};
        for(int[] d : duos) g.put(Blocks.duo, d[0], d[1], Team.crux, 0);
        int[][] hails = {{78, 22}, {78, 34}, {84, 21}, {84, 35}, {79, 28}, {88, 24}};
        for(int[] d : hails) g.put(Blocks.hail, d[0], d[1], Team.crux, 0);
        for(int y = 22; y <= 34; y++) g.put(Blocks.copperWall, 77, y, Team.crux, 0);
        for(int y = 20; y <= 36; y++) g.put(Blocks.copperWall, 75, y, Team.crux, 0);
        for(int y = 18; y <= 38; y++) g.put(Blocks.copperWall, 73, y, Team.crux, 0);
        if(factories){
            for(int[] f : new int[][]{{87, 22}}){
                g.put(Blocks.groundFactory, f[0], f[1], Team.crux, 2); // faces west: the units walk out towards the player
                ((mindustry.world.blocks.units.UnitFactory.UnitFactoryBuild)g.t(f[0], f[1]).build).currentPlan = 0; // dagger
                // sandbox sources touching the factory keep it supplied (power conducts between adjacent blocks)
                g.put(Blocks.powerSource, f[0] + 2, f[1], Team.crux, 0);
                g.put(Blocks.itemSource, f[0], f[1] - 2, Team.crux, 0);
                ((mindustry.world.blocks.sandbox.ItemSource.ItemSourceBuild)g.t(f[0], f[1] - 2).build).outputItem = Items.silicon;
                g.put(Blocks.itemSource, f[0], f[1] + 2, Team.crux, 0);
                ((mindustry.world.blocks.sandbox.ItemSource.ItemSourceBuild)g.t(f[0], f[1] + 2).build).outputItem = Items.lead;
            }
        }
    }
}
