package mdb.worker.refgen;

import arc.graphics.*;
import arc.struct.*;
import arc.util.serialization.*;
import mindustry.ctype.*;
import mindustry.type.*;

import java.lang.reflect.*;
import java.math.*;

/** JSON helpers for the reference generator: compact numbers, reflective allowlisted field reads. */
final class RJ{
    private RJ(){}

    /** Rounds to 6 significant digits; integral values come out as integers. */
    static Jval num(double v){
        if(Double.isNaN(v) || Double.isInfinite(v)) return Jval.valueOf("inf");
        if(v == Math.rint(v) && Math.abs(v) < 1e15) return Jval.valueOf((long)v);
        BigDecimal bd = new BigDecimal(v).round(new MathContext(6));
        return Jval.valueOf(bd.doubleValue());
    }

    static double r(double v){
        if(Double.isNaN(v) || Double.isInfinite(v)) return 0;
        return new BigDecimal(v).round(new MathContext(6)).doubleValue();
    }

    static Jval obj(){
        return Jval.newObject();
    }

    static Jval arr(){
        return Jval.newArray();
    }

    /** Puts a value unless it is null, false, zero, empty or NaN (absent = false/0/empty in the reference). */
    static void put(Jval o, String k, Object v){
        Jval j = conv(v);
        if(j == null) return;
        o.put(k, j);
    }

    /** Like {@link #put} but keeps zeros and falses. */
    static void putKeep(Jval o, String k, Object v){
        if(v == null) return;
        Jval j = convKeep(v);
        if(j != null) o.put(k, j);
    }

    static Jval convKeep(Object v){
        if(v instanceof Boolean b) return Jval.valueOf(b.booleanValue());
        if(v instanceof Number n) return num(n.doubleValue());
        return conv(v);
    }

    static Jval conv(Object v){
        if(v == null) return null;
        if(v instanceof Jval j) return j.isObject() && j.asObject().size == 0 ? null : j.isArray() && j.asArray().size == 0 ? null : j;
        if(v instanceof Boolean b) return b ? Jval.valueOf(true) : null;
        if(v instanceof Number n){
            double d = n.doubleValue();
            if(d == 0) return null;
            return num(d);
        }
        if(v instanceof String s) return s.isEmpty() ? null : Jval.valueOf(s);
        if(v instanceof Enum<?> e) return Jval.valueOf(e.name());
        if(v instanceof MappableContent m) return Jval.valueOf(m.name);
        if(v instanceof Color) return null;
        if(v instanceof ItemStack[] a) return a.length == 0 ? null : stacks(a);
        if(v instanceof LiquidStack[] a) return a.length == 0 ? null : lstacks(a, 1f);
        if(v instanceof ItemStack s) return stacks(new ItemStack[]{s});
        if(v instanceof LiquidStack s) return lstacks(new LiquidStack[]{s}, 1f);
        if(v instanceof Iterable<?> it){
            Jval a = Jval.newArray();
            for(Object e : it){
                Jval c = convKeep(e);
                if(c != null) a.add(c);
            }
            return a.asArray().size == 0 ? null : a;
        }
        if(v.getClass().isArray()){
            Jval a = Jval.newArray();
            int n = Array.getLength(v);
            for(int i = 0; i < n; i++){
                Jval c = convKeep(Array.get(v, i));
                if(c != null) a.add(c);
            }
            return a.asArray().size == 0 ? null : a;
        }
        return null;
    }

    static Jval stacks(ItemStack[] s){
        Jval o = Jval.newObject();
        for(ItemStack x : s) o.put(x.item.name, Jval.valueOf(x.amount));
        return o;
    }

    static Jval stacks(Seq<ItemStack> s){
        Jval o = Jval.newObject();
        for(ItemStack x : s) o.put(x.item.name, Jval.valueOf(x.amount));
        return o;
    }

    /** Liquid stacks scaled by {@code mul} (e.g. 60 for per-tick to per-second). */
    static Jval lstacks(LiquidStack[] s, float mul){
        Jval o = Jval.newObject();
        for(LiquidStack x : s) o.put(x.liquid.name, num(x.amount * mul));
        return o;
    }

    // ---- reflective field access

    static Field find(Class<?> c, String name){
        for(Class<?> k = c; k != null; k = k.getSuperclass()){
            try{
                Field f = k.getDeclaredField(name);
                f.setAccessible(true);
                return f;
            }catch(NoSuchFieldException ignored){}
        }
        return null;
    }

    static Object get(Object o, String name){
        Field f = find(o.getClass(), name);
        if(f == null) throw new IllegalArgumentException("allowlisted field " + name + " not found on " + o.getClass().getName());
        try{
            return f.get(o);
        }catch(IllegalAccessException e){
            throw new IllegalStateException(e);
        }
    }

    /**
     * Copies allowlisted fields. A name may carry a unit suffix: {@code range:t} (world units to tiles, key {@code range_tiles}),
     * {@code speed:s} (per tick to per second, key {@code speed_per_s}), {@code x:k} keeps zeros.
     */
    static void fields(Jval rec, Object o, String... names){
        for(String spec : names){
            String name = spec, mode = "";
            int i = spec.indexOf(':');
            if(i > 0){
                name = spec.substring(0, i);
                mode = spec.substring(i + 1);
            }
            Object v = get(o, name);
            switch(mode){
                case "t" -> {
                    if(v instanceof Number n && n.doubleValue() != 0) rec.put(name + "_tiles", num(n.doubleValue() / 8.0));
                }
                case "s" -> {
                    if(v instanceof Number n && n.doubleValue() != 0) rec.put(name + "_per_s", num(n.doubleValue() * 60.0));
                }
                case "k" -> putKeep(rec, name, v);
                default -> put(rec, name, v);
            }
        }
    }
}
