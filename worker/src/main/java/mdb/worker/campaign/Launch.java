package mdb.worker.campaign;

import arc.struct.*;
import arc.util.*;
import mdb.worker.*;
import mindustry.content.*;
import mindustry.content.TechTree.*;
import mindustry.game.EventType.*;
import arc.math.*;
import mindustry.game.*;
import mindustry.type.*;
import mindustry.world.blocks.storage.*;

import static mindustry.Vars.*;

/**
 * Launch gating and loadouts: a port of the {@code PlanetDialog} sector selection and launch path
 * (ui/dialogs/PlanetDialog.java:420-436,1356-1425) and of {@code LaunchLoadoutDialog} (item capacity, validity), for
 * {@code mode == look} on a Serpulo-like planet. Launch pads (the in-sector launch path) are not implemented.
 */
public final class Launch{
    private Launch(){}

    public static final Seq<CoreBlock> CORES = Seq.with((CoreBlock)Blocks.coreShard, (CoreBlock)Blocks.coreFoundation, (CoreBlock)Blocks.coreNucleus);

    /** Why a sector cannot be selected / landed on, or null when it can ({@code canSelect} + {@code isLocked}). */
    public static @Nullable String gate(Sector sector){
        if(sector.planet.generator == null) return "this planet has no sector generator";
        if(sector.isShielded()) return "shielded: capture " + sector.preset.shieldSectors.select(s -> !s.isCaptured()).map(s -> s.preset != null ? s.preset.name : "" + s.id).toString(", ") + " first";
        if(sector.hasBase() || sector.id == sector.planet.startSector) return null;
        if(sector.preset != null && sector.preset.requireUnlock){
            TechNode node = sector.preset.techNode;
            boolean ok = sector.preset.unlocked() || node == null || node.parent == null
                || (node.parent.content.unlockedHost() && (!(node.parent.content instanceof SectorPreset p) || p.sector.hasBase()));
            if(!ok){
                String why = node.parent.content instanceof SectorPreset p && !p.sector.hasBase() ? "capture " + p.name + " first (you need a base there)" : "research " + node.parent.content.name + " first";
                return "locked: " + why;
            }
            if(sector.preset.locked() && node != null){
                Seq<String> miss = Research.missingObjectives(node);
                return "locked: not yet unlocked" + (miss.isEmpty() ? "" : "; needs " + miss.toString("; "));
            }
            return null;
        }
        if(!sector.planet.generator.allowLanding(sector)){
            if(!sector.planet.allowLaunchToNumbered) return "this planet does not allow landing on numbered sectors";
            return "numbered sectors need an adjacent base with a core of size 4+ (foundation) that is not under attack";
        }
        return null;
    }

    /** {@code PlanetDialog.findLauncher}: the sector the cores launch from. {@code selected} is the sector being played (or null). */
    public static @Nullable Sector findLauncher(Sector to, @Nullable Sector selected){
        if(to.planet.generator == null) return null;
        Sector actual = selected != null && selected.planet == to.planet ? selected : null;
        Sector cand = to.planet.generator.findLaunchCandidate(to, actual);
        return cand == null && actual != null && !actual.isAttacked() ? actual : cand;
    }

    public static boolean hasNoCandidate(Sector sector, @Nullable Sector selected){
        return sector != sector.planet.getStartSector() && !sector.hasBase() && findLauncher(sector, selected) == null;
    }

    public static CoreBlock coreBlock(String name){
        for(CoreBlock c : CORES) if(c.name.equals(name) || c.name.equals("core-" + name)) return c;
        throw RpcException.app("invalid_loadout", "unknown core '" + name + "'; use core-shard, core-foundation or core-nucleus");
    }

    /** Core types selectable for a launch from {@code from} to {@code dest} ({@code LaunchLoadoutDialog}). */
    public static Seq<CoreBlock> coreOptions(Sector from, Sector dest){
        CoreBlock best = dest.allowLaunchSchematics() ? (from.info.bestCoreType instanceof CoreBlock b ? b : (CoreBlock)from.planet.defaultCore) : (CoreBlock)from.planet.defaultCore;
        return CORES.select(c -> c.size <= best.size);
    }

    public static int capacity(Sector from, CoreBlock core){
        return (int)(from.planet.launchCapacityMultiplier * core.itemCapacity);
    }

    public static final class Plan{
        public Sector to, from; // from == null: free launch (start sector without a base)
        public CoreBlock core;
        public ItemSeq resources = new ItemSeq(), total = new ItemSeq();
        public boolean toExisting;
    }

    /**
     * Validates a launch and computes the loadout; throws a coded error when it is not allowed.
     * {@code fromHint} is the sector the agent names (default: the played sector).
     */
    public static Plan plan(Sector to, @Nullable Sector fromHint, @Nullable String coreName, @Nullable ObjectIntMap<Item> items){
        Plan p = new Plan();
        p.to = to;
        Sector cur = Campaign.currentSector();
        if(cur != null && cur == to && cur.isBeingPlayed()) throw RpcException.app("already_there", "you are already in " + describe(to));
        String why = gate(to);
        if(why != null) throw RpcException.app("not_permitted", describe(to) + " cannot be entered: " + why);
        if(to.hasBase()){
            p.toExisting = true;
            return p;
        }
        Sector selected = fromHint != null ? fromHint : (cur != null && cur.hasBase() ? cur : null);
        if(fromHint != null && (!fromHint.hasBase() || fromHint.isAttacked() || fromHint.planet != to.planet)){
            throw RpcException.app("not_permitted", describe(fromHint) + " cannot launch: " + (!fromHint.hasBase() ? "no base there" : fromHint.isAttacked() ? "it is under attack" : "other planet"));
        }
        Sector from = findLauncher(to, selected);
        if(from == null){
            if(to == to.planet.getStartSector()){
                p.core = (CoreBlock)to.planet.defaultCore; // free launch: default loadout, nothing paid
                return p;
            }
            throw RpcException.app("no_launcher", "no base can launch to " + describe(to) + (to.preset == null ? ": numbered sectors need an adjacent base with a core of size 4+ (core-foundation)" : ": you have no base that can reach it"));
        }
        if(fromHint != null && from != fromHint) throw RpcException.app("not_permitted", describe(fromHint) + " cannot launch to " + describe(to) + (to.preset == null ? " (numbered sectors launch from an adjacent base with a core of size 4+)" : "") + "; " + describe(from) + " can");
        p.from = from;

        Seq<CoreBlock> options = coreOptions(from, to);
        CoreBlock core = coreName == null ? options.first() : coreBlock(coreName);
        if(!options.contains(core)) throw RpcException.app("invalid_loadout", core.name + " is not available from " + describe(from) + "; options: " + options.toString(", ", c -> c.name));
        p.core = core;

        ItemSeq sitems = from.items();
        ItemSeq schem = new ItemSeq();
        for(ItemStack s : core.requirements) schem.add(s.item, s.amount);
        int cap = capacity(from, core);

        if(!to.allowLaunchLoadout()){
            //the destination fixes the items (LaunchLoadoutDialog.update)
            if(to.preset != null){
                var rules = to.preset.generator.map.rules();
                for(var stack : rules.loadout) if(stack.item.isOnPlanet(from.planet)) p.resources.add(stack.item, stack.amount);
            }
        }else if(items == null){
            for(Item item : content.items()){
                if(!item.isOnPlanet(from.planet)) continue;
                int v = Mathf.clamp(sitems.get(item) - schem.get(item), 0, cap);
                if(v > 0) p.resources.set(item, v);
            }
        }else{
            for(var e : items){
                if(!e.key.isOnPlanet(from.planet)) throw RpcException.app("invalid_loadout", e.key.name + " does not exist on " + from.planet.name);
                if(e.value < 0) throw RpcException.app("invalid_loadout", "negative amount for " + e.key.name);
                if(e.value > cap) throw RpcException.app("invalid_loadout", "launch capacity per item is " + cap + " (" + from.planet.launchCapacityMultiplier + " x " + core.name + " capacity " + core.itemCapacity + "); asked " + e.value + " " + e.key.name);
                p.resources.set(e.key, e.value);
            }
        }
        schem.each(p.total::add);
        p.resources.each(p.total::add);
        Seq<String> missing = new Seq<>();
        p.total.each((item, amount) -> {
            if(sitems.get(item) < amount) missing.add(item.name + " " + sitems.get(item) + "/" + amount);
        });
        if(missing.any()){
            throw RpcException.app("insufficient_resources", describe(from) + " lacks launch resources (core cost " + describeItems(schem) + " + loadout): " + missing.toString(", "));
        }
        return p;
    }

    /** Pays for the plan and moves there ({@code PlanetDialog.playSelected}: remove items, then {@code Control.playSector(from, sector)}). */
    public static Campaign.Entered execute(Plan p, long seed){
        if(p.toExisting) return Campaign.enterSector(p.to, null, seed);
        if(p.from == null){
            universe.clearLoadoutInfo();
            return Campaign.enterSector(p.to, null, seed);
        }
        universe.updateLoadout(p.core);
        universe.updateLaunchResources(p.resources);
        ItemSeq req = new ItemSeq();
        for(ItemStack s : p.core.requirements) req.add(s.item, s.amount);
        p.from.removeItems(req);
        p.from.removeItems(universe.getLaunchResources());
        arc.Events.fire(new SectorLaunchLoadoutEvent(p.to, p.from, universe.getLastLoadout()));
        return Campaign.enterSector(p.to, p.from, seed);
    }

    public static String describe(Sector s){
        return s.preset != null && (s.preset.requireUnlock || s.preset.showHidden) ? s.preset.name : "sector " + s.id;
    }

    public static String describeItems(ItemSeq seq){
        Seq<String> out = new Seq<>();
        seq.each((i, a) -> out.add(a + " " + i.name));
        return out.toString(", ");
    }
}
