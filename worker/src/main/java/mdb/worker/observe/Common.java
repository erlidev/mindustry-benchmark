package mdb.worker.observe;

import arc.math.geom.*;
import arc.struct.*;
import arc.util.serialization.*;
import mdb.worker.*;
import mdb.worker.actions.*;
import mdb.worker.net.PlayerManager.*;
import mindustry.ai.*;
import mindustry.ai.types.*;
import mindustry.ctype.*;
import mindustry.game.*;
import mindustry.gen.*;
import mindustry.type.*;
import mindustry.world.*;

import static mindustry.Vars.*;

/** Shared helpers for observation queries. */
final class Common{
    private Common(){}

    /** Team from the {@code team} param ("enemy" = wave team), else the slot's team, else the default team. */
    static Team team(Params p){
        String t = p.str("team", null);
        if(t != null){
            if(t.equalsIgnoreCase("enemy")) return state.rules.waveTeam;
            if(t.equalsIgnoreCase("own") || t.equalsIgnoreCase("self") || t.equalsIgnoreCase("all")){
                // fall through to slot / default
            }else{
                try{
                    return Names.team(t);
                }catch(ActionError e){
                    throw RpcException.invalidParams(e.getMessage());
                }
            }
        }
        if(p.has("slot")){
            Slot s = mdb.worker.GameplayMethods.players.require((int)p.integer("slot", 0));
            return s.team;
        }
        return state.rules.defaultTeam;
    }

    static Slot slot(Params p){
        return p.has("slot") ? mdb.worker.GameplayMethods.players.require((int)p.integer("slot", 0)) : null;
    }

    /** Rectangle from {x,y,w,h} fields, or null. */
    static int[] rect(Params p, String key){
        Jval r = p.raw(key);
        if(r == null) return null;
        if(!r.isObject() || !Jx.has(r, "x") || !Jx.has(r, "y") || !Jx.has(r, "w") || !Jx.has(r, "h")){
            throw RpcException.invalidParams("'" + key + "' must be {x, y, w, h} in tiles");
        }
        return new int[]{Jx.integer(r, "x", 0), Jx.integer(r, "y", 0), Math.max(1, Jx.integer(r, "w", 1)), Math.max(1, Jx.integer(r, "h", 1))};
    }

    static int[] point(Params p, String key){
        Jval r = p.raw(key);
        if(r == null) return null;
        int[] pt = ConfigValues.point(r);
        if(pt == null) throw RpcException.invalidParams("'" + key + "' must be {x, y} or [x, y] in tiles");
        return pt;
    }

    static int limit(Params p, int def, int max){
        int l = (int)p.integer("limit", def);
        if(l < 1 || l > max) throw RpcException.invalidParams("'limit' must be 1.." + max);
        return l;
    }

    static double hp(Building b){
        return Jx.r2(b.health / Math.max(b.maxHealth, 1f));
    }

    static String name(Object o){
        if(o instanceof MappableContent c) return c.name;
        return String.valueOf(o);
    }

    /** Serialise a building config to JSON (positions absolute). Null when the block has none. */
    static Jval config(Building b){
        Object c;
        try{
            c = b.config();
        }catch(Throwable t){
            return null;
        }
        if(c == null) return null;
        if(c instanceof MappableContent mc) return Jval.valueOf(mc.name);
        if(c instanceof Point2 pt) return Jx.obj("x", b.tileX() + pt.x, "y", b.tileY() + pt.y);
        if(c instanceof Point2[] pts){
            Jval a = Jval.newArray();
            for(Point2 pt : pts) a.add(Jx.arr(b.tileX() + pt.x, b.tileY() + pt.y));
            return a;
        }
        if(c instanceof Boolean || c instanceof Integer || c instanceof String || c instanceof Float || c instanceof Double) return Jx.of(c);
        if(c instanceof byte[] data) return Jx.obj("bytes", data.length);
        if(c instanceof UnitCommand uc) return Jval.valueOf(uc.name);
        if(c instanceof Building other) return Jx.obj("x", other.tileX(), "y", other.tileY());
        if(c instanceof Item[] items){
            Jval a = Jval.newArray();
            for(Item i : items) a.add(i.name);
            return a;
        }
        return Jval.valueOf(c.toString());
    }

    static String controller(Unit u){
        if(u.isPlayer()) return "player";
        var c = u.controller();
        if(c instanceof CommandAI) return "command";
        if(c instanceof LogicAI) return "logic";
        return "ai";
    }

    static Jval items(mindustry.world.modules.ItemModule m){
        Jval o = Jval.newObject();
        if(m == null) return o;
        for(Item i : content.items()){
            int n = m.get(i);
            if(n > 0) o.put(i.name, n);
        }
        return o;
    }

    static double t1(float v){
        return Math.round(v * 10.0) / 10.0;
    }

    /** Distance in tiles. */
    static float dist(float x1, float y1, float x2, float y2){
        return (float)Math.sqrt((x1 - x2) * (x1 - x2) + (y1 - y2) * (y1 - y2));
    }
}
