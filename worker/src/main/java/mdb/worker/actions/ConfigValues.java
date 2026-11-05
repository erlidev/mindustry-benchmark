package mdb.worker.actions;

import arc.graphics.*;
import arc.math.geom.*;
import arc.struct.*;
import arc.util.serialization.*;
import mdb.worker.*;
import mindustry.ai.*;
import mindustry.type.*;
import mindustry.world.*;

import static mindustry.Vars.*;

/**
 * Converts JSON configuration values to the Java objects the block's {@code config(...)} handlers accept
 * (spec "Configuration values accepted by configure"; io/TypeIO.java:71-187). The accepted kinds come from
 * {@code block.configurations}, so any block registered with the engine works, not just the ones in the spec table.
 */
public final class ConfigValues{
    private ConfigValues(){}

    /** Kinds of value this block accepts, for error messages. */
    public static Seq<String> accepts(Block block){
        Seq<String> out = new Seq<>();
        for(var e : block.configurations){
            Class<?> c = e.key;
            if(c == void.class) out.add("null");
            else if(c == Item.class) out.add("item");
            else if(c == Liquid.class) out.add("liquid");
            else if(c == UnitType.class) out.add("unit type");
            else if(c == UnitCommand.class) out.add("command");
            else if(c == Boolean.class) out.add("true/false");
            else if(c == String.class) out.add("text");
            else if(c == Integer.class) out.add("integer");
            else if(c == Point2.class) out.add("target tile {x,y}");
            else if(c == Point2[].class) out.add("list of target tiles");
            else if(c == byte[].class) out.add("see write_processor");
            else out.add(c.getSimpleName());
        }
        return out;
    }

    public static int[] point(Jval v){
        if(v == null) return null;
        if(v.isArray() && v.asArray().size == 2 && v.asArray().get(0).isNumber() && v.asArray().get(1).isNumber()){
            return new int[]{(int)Math.round(v.asArray().get(0).asDouble()), (int)Math.round(v.asArray().get(1).asDouble())};
        }
        if(v.isObject() && v.has("x") && v.has("y") && v.get("x").isNumber() && v.get("y").isNumber()){
            return new int[]{(int)Math.round(v.get("x").asDouble()), (int)Math.round(v.get("y").asDouble())};
        }
        return null;
    }

    public static int[] requirePoint(Jval v, String what){
        int[] p = point(v);
        if(p == null) throw new ActionError("invalid_params", what + " must be {x,y} or [x,y]");
        return p;
    }

    /**
     * @param ox,oy origin tile of the block that will hold the config (relative encodings are computed from it)
     * @return the config object; {@code null} clears
     */
    public static Object convert(Block block, Jval v, int ox, int oy){
        var cfg = block.configurations;
        if(block instanceof mindustry.world.blocks.logic.LogicBlock){
            throw new ActionError("invalid_config", "processors are configured with write_processor / link_processor");
        }
        if(cfg.size == 0){
            throw new ActionError("not_configurable", block.name + " has no configuration");
        }
        if(v == null || v.isNull()){
            if(cfg.containsKey(void.class)) return null;
            if(cfg.containsKey(Point2.class) && cfg.containsKey(Integer.class)) return Integer.valueOf(-1); // bridge / mass driver unlink
            throw new ActionError("invalid_config", block.name + " cannot be cleared; it accepts: " + String.join(", ", accepts(block)));
        }
        if(cfg.containsKey(Point2[].class) && v.isArray()){
            Seq<Point2> pts = new Seq<>();
            for(Jval e : v.asArray()){
                int[] p = requirePoint(e, "each link target");
                pts.add(new Point2(p[0] - ox, p[1] - oy));
            }
            return pts.toArray(Point2.class);
        }
        if(cfg.containsKey(Point2[].class) && cfg.containsKey(Integer.class) && point(v) != null){
            // a single target tile toggles one link (link if absent, unlink if present)
            int[] p = point(v);
            return Point2.pack(p[0], p[1]);
        }
        if(cfg.containsKey(Point2.class) && point(v) != null){
            int[] p = point(v);
            return new Point2(p[0] - ox, p[1] - oy);
        }
        if(v.isBoolean() && cfg.containsKey(Boolean.class)){
            return v.asBool();
        }
        if(v.isNumber() && cfg.containsKey(Integer.class)){
            return (int)Math.round(v.asDouble());
        }
        if(v.isString()){
            String s = v.asString();
            ActionError first = null;
            if(cfg.containsKey(Item.class)){
                try{ return Names.item(s); }catch(ActionError e){ first = e; }
            }
            if(cfg.containsKey(Liquid.class)){
                try{ return Names.liquid(s); }catch(ActionError e){ if(first == null) first = e; }
            }
            if(cfg.containsKey(UnitType.class)){
                try{ return Names.unit(s); }catch(ActionError e){ if(first == null) first = e; }
            }
            if(cfg.containsKey(UnitCommand.class)){
                try{ return Names.command(s); }catch(ActionError e){ if(first == null) first = e; }
            }
            if(cfg.containsKey(String.class)){
                if(s.length() > maxTextLength) throw new ActionError("invalid_config", "text is longer than " + maxTextLength + " characters");
                return s;
            }
            if(cfg.containsKey(Integer.class)){
                try{
                    return Color.valueOf(s.startsWith("#") ? s.substring(1) : s).rgba();
                }catch(Exception ignored){}
            }
            if(first != null) throw first;
        }
        throw new ActionError("invalid_config", block.name + " does not accept " + Jformat(v) + "; it accepts: " + String.join(", ", accepts(block)))
            .with("accepts", Jx.strs(accepts(block)));
    }

    private static String Jformat(Jval v){
        String s = v.toString(Jval.Jformat.plain);
        return s.length() > 40 ? s.substring(0, 40) + "..." : s;
    }
}
