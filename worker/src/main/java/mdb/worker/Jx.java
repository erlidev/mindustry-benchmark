package mdb.worker;

import arc.struct.*;
import arc.util.serialization.*;

/** Small helpers for building and reading {@link Jval} trees. */
public final class Jx{
    private Jx(){}

    /** Rounds to 2 decimals for compact output. */
    public static double r2(double v){
        if(Double.isNaN(v) || Double.isInfinite(v)) return 0;
        return Math.round(v * 100.0) / 100.0;
    }

    public static Jval of(Object o){
        if(o == null) return Jval.NULL;
        if(o instanceof Jval j) return j;
        if(o instanceof String s) return Jval.valueOf(s);
        if(o instanceof Boolean b) return Jval.valueOf(b.booleanValue());
        if(o instanceof Integer i) return Jval.valueOf(i.intValue());
        if(o instanceof Long l) return Jval.valueOf(l.longValue());
        if(o instanceof Float f) return Jval.valueOf(r2(f));
        if(o instanceof Double d) return Jval.valueOf(r2(d));
        if(o instanceof Number n) return Jval.valueOf(n.doubleValue());
        if(o instanceof Iterable<?> it){
            Jval a = Jval.newArray();
            for(Object e : it) a.add(of(e));
            return a;
        }
        return Jval.valueOf(o.toString());
    }

    /** Object from alternating key, value arguments. Null values and empty strings are skipped (compact output). */
    public static Jval obj(Object... kv){
        Jval o = Jval.newObject();
        for(int i = 0; i + 1 < kv.length; i += 2){
            Object v = kv[i + 1];
            if(v == null) continue;
            if(v instanceof String s && s.isEmpty()) continue;
            o.add((String)kv[i], of(v));
        }
        return o;
    }

    public static Jval arr(Object... items){
        Jval a = Jval.newArray();
        for(Object i : items) a.add(of(i));
        return a;
    }

    public static Jval arr(Iterable<?> items){
        Jval a = Jval.newArray();
        for(Object i : items) a.add(of(i));
        return a;
    }

    public static Jval strs(Seq<String> items){
        Jval a = Jval.newArray();
        for(String i : items) a.add(i);
        return a;
    }

    // ---- reading

    public static boolean has(Jval o, String k){
        return o != null && o.isObject() && o.has(k) && !o.get(k).isNull();
    }

    public static Jval get(Jval o, String k){
        return has(o, k) ? o.get(k) : null;
    }

    public static String str(Jval o, String k, String def){
        Jval v = get(o, k);
        if(v == null) return def;
        if(v.isString()) return v.asString();
        if(v.isNumber() || v.isBoolean()) return Jformat(v);
        return def;
    }

    private static String Jformat(Jval v){
        return v.toString(Jval.Jformat.plain);
    }

    public static int integer(Jval o, String k, int def){
        Jval v = get(o, k);
        if(v == null || !v.isNumber()) return def;
        return (int)Math.round(v.asDouble());
    }

    public static double num(Jval o, String k, double def){
        Jval v = get(o, k);
        if(v == null || !v.isNumber()) return def;
        return v.asDouble();
    }

    public static boolean bool(Jval o, String k, boolean def){
        Jval v = get(o, k);
        if(v == null) return def;
        if(v.isBoolean()) return v.asBool();
        return def;
    }
}
