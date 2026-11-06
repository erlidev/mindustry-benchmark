package mdb.worker.observe;

import arc.struct.*;
import arc.util.serialization.*;
import mdb.worker.*;
import mdb.worker.net.PlayerManager.*;
import mindustry.entities.units.*;
import mindustry.game.*;
import mindustry.gen.*;
import mindustry.type.*;
import mindustry.world.blocks.defense.turrets.*;
import mindustry.world.blocks.production.*;
import mindustry.world.blocks.storage.CoreBlock.*;

import static mindustry.Vars.*;

/**
 * Facts a stuck agent needs, as a compact object that is empty when nothing is wrong (spec "Observation tools"): drills that
 * cannot deliver, item turrets with no ammo, powered blocks with no power, build plans waiting for resources. Facts only, no advice.
 * Positions are origin tiles; at most {@link #MAX} per kind plus the total.
 */
final class Issues{
    private Issues(){}

    static final int MAX = 4;

    static Jval compute(Team team, Slot slot){
        Seq<Building> blockedDrills = new Seq<>(), noAmmo = new Seq<>(), noPower = new Seq<>();
        for(Building b : team.data().buildings){
            if(b.block instanceof Drill){
                if(b.items != null && b.items.total() >= b.block.itemCapacity) blockedDrills.add(b);
            }
            if(b.block instanceof ItemTurret && b instanceof Turret.TurretBuild t && !t.hasAmmo()) noAmmo.add(b);
            if(b.block.consumesPower && b.power != null && !b.block.consPower.buffered && b.enabled && b.power.status < 0.05f
                && !(b.block instanceof Turret && !(b.block instanceof PowerTurret))) noPower.add(b);
        }
        Jval o = Jval.newObject();
        put(o, "drills_blocked", blockedDrills);
        put(o, "turrets_no_ammo", noAmmo);
        put(o, "no_power", noPower);

        // build plans that made no progress last tick: usually the core lacks an item
        Unit u = slot == null ? null : slot.player.unit();
        CoreBuild core = team.core();
        if(u != null && u.isValid() && core != null){
            int stuck = 0;
            ObjectSet<String> missing = new ObjectSet<>();
            for(BuildPlan bp : u.plans()){
                if(!bp.stuck || bp.breaking || bp.block == null) continue;
                stuck++;
                for(ItemStack s : bp.block.requirements){
                    int need = Math.round(s.amount * state.rules.buildCostMultiplier);
                    if(core.items.get(s.item) < Math.max(1, Math.round(need * (1f - bp.progress)))) missing.add(s.item.name);
                }
            }
            if(stuck > 0){
                Jval st = Jx.obj("n", stuck);
                if(missing.size > 0){
                    Seq<String> m = missing.toSeq();
                    m.sort();
                    st.add("core_short_of", Jx.strs(m));
                }
                o.add("build_stalled", st);
            }
        }
        return o;
    }

    private static void put(Jval o, String key, Seq<Building> list){
        if(list.isEmpty()) return;
        list.sort((a, b) -> Integer.compare(a.pos(), b.pos()));
        Jval at = Jval.newArray();
        for(int i = 0; i < Math.min(MAX, list.size); i++){
            Building b = list.get(i);
            at.add(Jx.arr(b.tileX(), b.tileY()));
        }
        o.add(key, Jx.obj("n", list.size, "at", at));
    }
}
