package mdb.worker.campaign;

import arc.files.*;
import arc.struct.*;
import arc.util.*;
import arc.util.serialization.*;
import mdb.worker.*;
import mindustry.content.*;
import mindustry.game.*;
import mindustry.type.*;
import mindustry.world.*;

import java.io.*;
import java.nio.charset.*;

import static mindustry.Vars.*;

/**
 * Preset dump (spec "Risks"): {@code World.loadSector} on every Serpulo preset (named and hidden community ones) in one JVM,
 * recording what loads. {@code java -cp ... mdb.worker.campaign.PresetDump [--out reference/campaign_presets.json]}.
 */
public final class PresetDump{
    public static void main(String[] args) throws Exception{
        PrintStream stdout = new PrintStream(new FileOutputStream(FileDescriptor.out), false, StandardCharsets.UTF_8);
        System.setOut(System.err);
        String out = "reference/campaign_presets.json";
        String objectivesOf = null;
        for(int i = 0; i < args.length; i++){
            if(args[i].equals("--out")) out = args[++i];
            else if(args[i].equals("--objectives")) objectivesOf = args[++i];
        }
        Log.level = Log.LogLevel.warn;
        Log.useColors = false;
        Log.logger = (lvl, text) -> System.err.println("[" + lvl.name().toUpperCase() + "] " + Log.removeColors(text));

        Engine.campaignMode = true;
        Engine engine = new Engine(new Fi(java.nio.file.Files.createTempDirectory("presetdump").toFile()));
        engine.boot();
        final String want = objectivesOf;
        if(want != null){
            SectorPreset p = content.sectors().find(x -> x.name.equals(want));
            engine.resetForNewWorld();
            world.loadSector(p.sector, new WorldParams(){{ saveInfo = false; }});
            state.rules.sector = p.sector;
            int i = 0;
            for(var o : state.rules.objectives.all){
                String text = "";
                try{ text = o.text() == null ? "" : o.text().replace("\n", " "); }catch(Throwable t){}
                String parents = "";
                for(var par : o.parents) parents += state.rules.objectives.all.indexOf(par) + ",";
                stdout.println(i++ + " " + o.getClass().getSimpleName() + " parents[" + parents + "] +flags" + java.util.Arrays.toString(o.flagsAdded) + " -flags" + java.util.Arrays.toString(o.flagsRemoved) + " hidden=" + o.hidden + " | " + text);
            }
            stdout.println("rules: waveTimer=" + state.rules.waveTimer + " flags=" + state.rules.objectiveFlags);
            stdout.flush();
            System.exit(0);
        }
        Jval rows = Jval.newArray();
        int ok = 0, failed = 0;
        Seq<SectorPreset> presets = content.sectors().select(p -> p.planet == Planets.serpulo);
        presets.sort((a, b) -> Integer.compare(a.sector.id, b.sector.id));
        for(SectorPreset p : presets){
            boolean hidden = !p.requireUnlock;
            Sector s = p.sector;
            Jval row = Jx.obj("name", p.name, "sector", s.id, "hidden", hidden ? true : null, "difficulty", (double)p.difficulty,
                "capture_wave", p.captureWave > 0 ? p.captureWave : null, "last", p.isLastSector ? true : null, "attack_after_waves", p.attackAfterWaves ? true : null,
                "launch_loadout", p.overrideLaunchDefaults ? p.allowLaunchLoadout : null);
            long t0 = System.nanoTime();
            try{
                engine.resetForNewWorld();
                mindustry.game.Determinism.reseed(1);
                world.loadSector(s, new WorldParams(){{ saveInfo = false; }});
                state.rules.sector = s;
                var r = state.rules;
                row.put("w", world.width());
                row.put("h", world.height());
                row.put("own_cores", r.defaultTeam.cores().size);
                row.put("enemy_cores", r.waveTeam.cores().size);
                row.put("spawns", spawner.countSpawns());
                row.put("waves", r.waves);
                row.put("attack_mode", r.attackMode);
                row.put("win_wave", r.winWave);
                row.put("wave_timer", r.waveTimer);
                row.put("wave_spacing", (double)r.waveSpacing);
                row.put("spawn_groups", r.spawns.size);
                row.put("objectives", r.objectives.all.size);
                row.put("world_processors", r.disableWorldProcessors ? 0 : state.teams.get(Team.derelict).buildings.count(b -> b.block instanceof mindustry.world.blocks.logic.LogicBlock) + r.defaultTeam.data().buildings.count(b -> b.block instanceof mindustry.world.blocks.logic.LogicBlock));
                row.put("limit_map_area", r.limitMapArea);
                row.put("fog", r.fog);
                row.put("banned_blocks", r.bannedBlocks.size);
                Jval loadout = Jval.newObject();
                for(ItemStack st : r.loadout) loadout.put(st.item.name, st.amount);
                row.add("loadout", loadout);
                row.add("resources", Jx.arr(s.info.resources.select(c -> c instanceof Item).map(c -> c.name)));
                if(r.defaultTeam.core() != null) row.put("core", r.defaultTeam.core().block.name);
                row.put("ok", true);
                ok++;
            }catch(Throwable t){
                row.put("ok", false);
                row.put("error", Strings.getSimpleMessage(t));
                failed++;
            }
            row.put("load_ms", Math.round((System.nanoTime() - t0) / 1e6));
            rows.add(row);
            System.err.println("dumped " + p.name + " ok=" + row.get("ok"));
        }
        Jval res = Jx.obj("engine", "v160.7", "presets", rows, "ok", ok, "failed", failed,
            "named", presets.count(p -> p.requireUnlock), "hidden", presets.count(p -> !p.requireUnlock),
            "serpulo_sectors", Planets.serpulo.sectors.size, "erekir_presets", content.sectors().count(p -> p.planet == Planets.erekir));
        File f = new File(out);
        f.getAbsoluteFile().getParentFile().mkdirs();
        try(Writer w = new OutputStreamWriter(new FileOutputStream(f), StandardCharsets.UTF_8)){
            w.write(res.toString(Jval.Jformat.formatted));
        }
        stdout.println("presets " + presets.size + " ok " + ok + " failed " + failed);
        stdout.flush();
        System.exit(0);
    }
}
