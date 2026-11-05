package mdb.worker;

import arc.struct.*;
import arc.util.serialization.*;
import mdb.worker.actions.*;
import mindustry.type.*;
import mindustry.world.*;
import mindustry.world.blocks.defense.turrets.*;
import mindustry.world.blocks.production.*;

import static mindustry.Vars.*;

/** {@code lookup {name}}: basic stats of a block, item or unit (the game reference proper is milestone 3). */
public final class ContentMethods{
    private ContentMethods(){}

    public static void register(Rpc rpc, Engine engine){
        rpc.register("lookup", p -> {
            String name = p.requireStr("name");
            try{
                return block(Names.block(name));
            }catch(ActionError ignored){}
            try{
                return item(Names.item(name));
            }catch(ActionError ignored){}
            try{
                return unit(Names.unit(name));
            }catch(ActionError ignored){}
            Seq<String> all = new Seq<>();
            content.blocks().each(b -> all.add(b.name));
            content.items().each(i -> all.add(i.name));
            content.units().each(u -> all.add(u.name));
            Seq<String> sugg = Names.closest(all, name);
            throw RpcException.app("unknown_content", "no block, item or unit named '" + name + "'" + (sugg.isEmpty() ? "" : "; did you mean " + String.join(", ", sugg) + "?"));
        });
    }

    private static Jval stacks(ItemStack[] reqs){
        Jval o = Jval.newObject();
        for(ItemStack s : reqs) o.put(s.item.name, s.amount);
        return o;
    }

    static Jval block(Block b){
        Jval o = Jx.obj("kind", "block", "name", b.name, "title", b.localizedName, "category", b.category.name(), "size", b.size,
            "health", b.health, "cost", stacks(b.requirements), "build_s", Jx.r2(b.buildTime / 60f),
            "rotate", b.rotate ? true : null, "solid", b.solid ? true : null, "item_capacity", b.hasItems ? b.itemCapacity : null);
        if(b.size % 2 == 0) o.put("footprint", "origin is the bottom-left tile; covers x..x+" + (b.size - 1) + ", y..y+" + (b.size - 1));
        else if(b.size > 1) o.put("footprint", "origin is the centre; covers +-" + (b.size / 2) + " tiles around it");
        if(b.consPower != null) o.put("power_use_per_s", Jx.r2(b.consPower.usage * 60f));
        if(b instanceof Turret t){
            o.put("range_tiles", Jx.r2(t.range / tilesize));
            o.put("reload_ticks", Jx.r2(t.reload));
            o.put("targets", (t.targetAir ? "air" : "") + (t.targetAir && t.targetGround ? "+" : "") + (t.targetGround ? "ground" : ""));
            if(t instanceof ItemTurret it){
                Jval ammo = Jval.newArray();
                it.ammoTypes.each((item, bullet) -> ammo.add(item.name));
                o.add("ammo", ammo);
            }
        }
        if(b instanceof Drill d){
            o.put("drill_tier", d.tier);
            o.put("base_drill_time", Jx.r2(d.drillTime));
        }
        if(b.description != null) o.put("description", b.description.length() > 160 ? b.description.substring(0, 160) : b.description);
        return o;
    }

    static Jval item(Item i){
        return Jx.obj("kind", "item", "name", i.name, "title", i.localizedName, "hardness", i.hardness, "cost", Jx.r2(i.cost),
            "flammability", i.flammability > 0 ? Jx.r2(i.flammability) : null, "explosiveness", i.explosiveness > 0 ? Jx.r2(i.explosiveness) : null,
            "radioactivity", i.radioactivity > 0 ? Jx.r2(i.radioactivity) : null);
    }

    static Jval unit(UnitType u){
        return Jx.obj("kind", "unit", "name", u.name, "title", u.localizedName, "health", u.health, "armor", u.armor,
            "speed_tiles_per_s", Jx.r2(u.speed * 60f / tilesize), "flying", u.flying ? true : null, "range_tiles", Jx.r2(u.maxRange / tilesize),
            "hit_size", u.hitSize, "item_capacity", u.itemCapacity, "build_speed", u.buildSpeed > 0 ? Jx.r2(u.buildSpeed) : null,
            "mine_tier", u.mineTier >= 0 && u.mineSpeed > 0 ? u.mineTier : null, "weapons", u.weapons.size);
    }
}
