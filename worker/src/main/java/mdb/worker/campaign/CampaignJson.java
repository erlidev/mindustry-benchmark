package mdb.worker.campaign;

import arc.struct.*;
import arc.util.*;
import arc.util.serialization.*;
import mdb.worker.*;
import mindustry.content.*;
import mindustry.content.TechTree.*;
import mindustry.game.*;
import mindustry.type.*;
import mindustry.ctype.*;

import static mindustry.Vars.*;

/** JSON views of the campaign state for the campaign tools (compact: no nulls, items as {name: amount}). */
public final class CampaignJson{
    private CampaignJson(){}

    public static Seq<SectorPreset> namedPresets(){
        return content.sectors().select(p -> p.planet == Planets.serpulo && p.requireUnlock);
    }

    /** The id agents use: the preset name for named sectors, else the number. */
    public static String sid(Sector s){
        return s.preset != null && s.preset.requireUnlock ? s.preset.name : "" + s.id;
    }

    public static Sector resolve(String id){
        if(id == null || id.isEmpty()) throw RpcException.invalidParams("missing sector (preset name like frozenForest, or a sector number)");
        String key = id.trim();
        for(SectorPreset p : namedPresets()){
            if(p.name.equalsIgnoreCase(key) || p.localizedName.equalsIgnoreCase(key) || p.name.equalsIgnoreCase(key.replace(" ", ""))) return p.sector;
        }
        try{
            int n = Integer.parseInt(key.replace("sector-serpulo-", "").replace("#", ""));
            if(n >= 0 && n < Planets.serpulo.sectors.size) return Planets.serpulo.sectors.get(n);
            throw RpcException.app("unknown_sector", "sector " + n + " does not exist (0.." + (Planets.serpulo.sectors.size - 1) + ")");
        }catch(NumberFormatException e){
            Seq<String> names = namedPresets().map(p -> p.name);
            throw RpcException.app("unknown_sector", "no sector '" + id + "'; named sectors: " + names.toString(", ") + "; or a number 0.." + (Planets.serpulo.sectors.size - 1));
        }
    }

    public static Jval items(ItemSeq seq){
        Jval o = Jval.newObject();
        seq.each((i, a) -> {
            if(a != 0) o.put(i.name, a);
        });
        return o;
    }

    public static Jval stacks(ItemStack[] stacks){
        Jval o = Jval.newObject();
        for(ItemStack s : stacks) o.put(s.item.name, s.amount);
        return o;
    }

    static String captureText(SectorPreset p){
        if(p.captureWave > 0) return "survive " + p.captureWave + " waves" + (p.attackAfterWaves ? ", then destroy the enemy cores" : "");
        return "destroy the enemy base";
    }

    /** Status of a named preset: captured | base (held, not yet captured) | available | locked. */
    public static String presetState(SectorPreset p){
        Sector s = p.sector;
        if(s.info.wasCaptured || (s.save != null && s.isCaptured() && s.hasBase())) return s.hasBase() ? "captured" : "captured_lost";
        if(s.hasBase()) return "base";
        return Launch.gate(s) == null ? "available" : "locked";
    }

    public static boolean wasCaptured(SectorPreset p){
        Sector s = p.sector;
        return s.info.wasCaptured || (s.save != null && s.isCaptured() && s.hasBase());
    }

    public static Jval overview(){
        Planet pl = Planets.serpulo;
        Jval o = Jval.newObject();
        o.put("planet", pl.name);
        long ticks = Engine.tickOffset + (engine_hasGame() ? (long)state.tick : 0);
        o.put("minutes", Jx.r2(ticks / 3600.0));
        o.put("turn", universe.turn());
        Sector cur = Campaign.currentSector();
        if(cur != null){
            Jval here = Jx.obj("sector", sid(cur), "id", cur.id, "wave", state.wave, "win_wave", state.rules.winWave > 0 ? state.rules.winWave : null,
                "attack", state.rules.attackMode ? true : null, "captured", cur.isCaptured() ? true : null, "lost", state.gameOver ? true : null);
            o.add("here", here);
        }
        Jval bases = Jval.newArray();
        for(Sector s : pl.sectors){
            if(!s.hasBase()) continue;
            ItemSeq items = s.items();
            Jval b = Jx.obj("sector", sid(s), "id", s.id, "core", core(s), "playing", s.isBeingPlayed() ? true : null,
                "captured", s.isCaptured() ? true : null, "attacked", s.isAttacked() && !s.isCaptured() ? true : null);
            b.add("items", items(items));
            Jval rate = Jval.newObject();
            s.info.production.each((item, stat) -> {
                int perMin = Math.round(stat.mean * 60f);
                if(perMin != 0) rate.put(item.name, perMin);
            });
            if(rate.asObject().size > 0) b.add("per_min", rate);
            bases.add(b);
        }
        o.add("bases", bases);

        Seq<String> cap = new Seq<>(), base = new Seq<>(), avail = new Seq<>(), locked = new Seq<>();
        for(SectorPreset p : namedPresets()){
            switch(presetState(p)){
                case "captured", "captured_lost" -> cap.add(p.name);
                case "base" -> base.add(p.name);
                case "available" -> avail.add(p.name);
                default -> locked.add(p.name);
            }
        }
        Jval presets = Jval.newObject();
        presets.add("captured", Jx.strs(cap));
        presets.add("in_progress", Jx.strs(base));
        presets.add("available", Jx.strs(avail));
        presets.put("locked", locked.size);
        o.add("presets", presets);
        if(!lostNames().isEmpty()) o.add("lost", Jx.strs(lostNames()));

        int[] t = techCounts();
        o.add("research", Jx.obj("done", t[0], "total", t[1]));
        o.add("pool", items(Research.pooled()));
        return o;
    }

    static Seq<String> lostNames(){
        Seq<String> out = new Seq<>();
        for(Sector s : Campaign.lost) if(!s.hasBase()) out.add(sid(s));
        return out;
    }

    static boolean engine_hasGame(){
        return Campaign.engine != null && Campaign.engine.hasGame();
    }

    static String core(Sector s){
        return s.isBeingPlayed() && !state.rules.defaultTeam.cores().isEmpty() ? state.rules.defaultTeam.cores().max(c -> c.block.size).block.name
            : s.info.bestCoreType.name;
    }

    /** Tech nodes that cost something (the researchable body of the tree): [done, total]. */
    public static int[] techCounts(){
        int done = 0, total = 0;
        for(TechNode n : Research.serpuloNodes()){
            if(!countsForScore(n)) continue;
            total++;
            if(n.content.unlockedHost()) done++;
        }
        return new int[]{done, total};
    }

    /** Sector nodes and free nodes (items, liquids, root) are not part of the tech fraction; they unlock by themselves. */
    public static boolean countsForScore(TechNode n){
        return n.parent != null && n.requirements.length > 0 && !(n.content instanceof SectorPreset);
    }

    public static Jval sectorInfo(Sector s){
        Jval o = Jval.newObject();
        o.put("sector", sid(s));
        o.put("id", s.id);
        SectorPreset p = s.preset;
        if(p != null && p.requireUnlock){
            o.put("name", p.localizedName);
            o.put("difficulty", Jx.r2(p.difficulty));
            o.put("capture", captureText(p));
            o.put("state", presetState(p));
            if(p.captureWave > 0) o.put("capture_wave", p.captureWave);
            if(p.techNode != null && p.techNode.parent != null) o.put("unlocked_by", p.techNode.parent.content.name);
        }else{
            o.put("threat", Jx.r2(s.threat));
            o.put("enemy_base", s.hasEnemyBase());
            o.put("state", s.hasBase() ? (s.isCaptured() ? "captured" : "base") : "unclaimed");
        }
        if(s.hasBase() || s.isBeingPlayed()){
            o.add("items", items(s.items()));
            o.put("core", core(s));
            if(s.isAttacked() && !s.isCaptured()) o.put("attacked", true);
        }
        if(s.info.resources != null && s.info.resources.size > 0){
            o.add("resources", Jx.arr(s.info.resources.select(r -> r instanceof Item).map(r -> r.name)));
        }
        Jval near = Jval.newArray();
        for(Sector n : s.near()) near.add(Jx.obj("sector", sid(n), "id", n.id, "base", n.hasBase() ? true : null));
        o.add("neighbors", near);

        String gate = Launch.gate(s);
        Sector cur = Campaign.currentSector();
        Jval launch = Jval.newObject();
        if(s.isBeingPlayed()){
            launch.put("here", true);
        }else if(s.hasBase()){
            launch.put("possible", true);
            launch.put("note", "you hold a base here: launch(\"" + sid(s) + "\") switches to it for free");
        }else if(gate != null){
            launch.put("possible", false);
            launch.put("why", gate);
        }else{
            Sector from = Launch.findLauncher(s, cur != null && cur.hasBase() ? cur : null);
            if(from == null && s != s.planet.getStartSector()){
                launch.put("possible", false);
                launch.put("why", s.preset == null ? "needs an adjacent base with a core of size 4+ (foundation)" : "no base can reach it");
            }else{
                launch.put("possible", true);
                if(from != null){
                    launch.put("from", sid(from));
                    Jval cores = Jval.newArray();
                    for(var c : Launch.coreOptions(from, s)){
                        cores.add(Jx.obj("core", c.name, "cost", stacks(c.requirements), "capacity_per_item", Launch.capacity(from, c)));
                    }
                    launch.add("cores", cores);
                    if(!s.allowLaunchLoadout()) launch.put("note", "the loadout is fixed by the sector");
                }else{
                    launch.put("note", "free landing with the default loadout");
                }
            }
        }
        o.add("launch", launch);
        return o;
    }

    public static Jval techNode(TechNode n, boolean detail){
        UnlockableContent c = n.content;
        Jval o = Jval.newObject();
        o.put("name", c.name);
        o.put("type", c.getContentType().name());
        boolean unlocked = c.unlockedHost();
        o.put("state", unlocked ? "unlocked" : Research.researchable(n) ? "researchable" : "locked");
        if(n.parent != null) o.put("parent", n.parent.content.name);
        if(!unlocked){
            if(n.requirements.length > 0){
                Jval cost = Jval.newObject(), done = Jval.newObject();
                for(int i = 0; i < n.requirements.length; i++){
                    cost.put(n.requirements[i].item.name, n.requirements[i].amount);
                    if(n.finishedRequirements[i].amount > 0) done.put(n.requirements[i].item.name, n.finishedRequirements[i].amount);
                }
                o.add("cost", cost);
                if(done.asObject().size > 0) o.add("paid", done);
            }
            Seq<String> miss = Research.missingObjectives(n);
            if(!Research.parentUnlocked(n)) miss.insert(0, "research " + n.parent.content.name);
            if(miss.any()) o.add("needs", Jx.strs(miss));
        }
        if(detail){
            Jval kids = Jval.newArray();
            for(TechNode k : n.children) kids.add(k.content.name);
            o.add("children", kids);
        }
        return o;
    }

    /** filter: researchable (default) | unlocked | locked | all | next (researchable plus nodes waiting on one thing). */
    public static Jval techTree(String filter, String nodeName, int limit){
        Jval o = Jval.newObject();
        if(nodeName != null){
            TechNode n = Research.find(nodeName);
            if(n == null){
                Seq<String> names = Research.serpuloNodes().map(x -> x.content.name);
                throw RpcException.app("unknown_content", "'" + nodeName + "' is not in the Serpulo tech tree" + closest(names, nodeName));
            }
            return techNode(n, true);
        }
        int[] t = techCounts();
        o.put("done", t[0]);
        o.put("total", t[1]);
        o.add("pool", items(Research.pooled()));
        Jval rows = Jval.newArray();
        int total = 0;
        for(TechNode n : Research.serpuloNodes()){
            boolean unlocked = n.content.unlockedHost();
            boolean r = Research.researchable(n);
            boolean show = switch(filter){
                case "all" -> true;
                case "unlocked" -> unlocked;
                case "locked" -> !unlocked && !r;
                default -> r && !(n.content instanceof SectorPreset);
            };
            if(!show) continue;
            total++;
            if(rows.asArray().size < limit) rows.add(techNode(n, false));
        }
        o.put("filter", filter);
        o.put("matching", total);
        o.add("nodes", rows);
        if(total > limit) o.put("more", total - limit);
        return o;
    }

    static String closest(Seq<String> names, String key){
        Seq<String> out = new Seq<>();
        String k = key.toLowerCase();
        for(String n : names) if(n.toLowerCase().contains(k) || k.contains(n.toLowerCase())) out.add(n);
        if(out.isEmpty()) return "";
        out.truncate(5);
        return "; did you mean " + out.toString(", ") + "?";
    }

    /** Inputs of the campaign score: every named preset with its difficulty and capture state, and the tech fraction. */
    public static Jval score(){
        Jval presets = Jval.newArray();
        for(SectorPreset p : namedPresets()){
            presets.add(Jx.obj("preset", p.name, "difficulty", Jx.r2(p.difficulty), "captured", wasCaptured(p), "state", presetState(p)));
        }
        int[] t = techCounts();
        return Jx.obj("presets", presets, "tech_done", t[0], "tech_total", t[1], "lost", Jx.strs(lostNames()));
    }
}
