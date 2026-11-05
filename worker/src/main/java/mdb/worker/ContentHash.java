package mdb.worker;

import arc.graphics.*;
import arc.struct.*;
import mindustry.*;
import mindustry.ctype.*;
import mindustry.type.*;

import java.lang.reflect.*;
import java.util.*;

/**
 * SHA-256 over every piece of loaded content: type, id, name and a reflective dump of its stat fields
 * (primitives, strings, enums, references to other content by name, item/liquid stacks, colours, and nested
 * {@code mindustry.*} objects such as bullet types, up to a small depth). Everything is sorted by (type, id) and
 * fields by name, so the digest is stable across JVM runs. A modified engine/content set changes the hash.
 *
 * <p>Fields that are runtime state rather than definition are skipped via {@link #SKIP}.
 */
public final class ContentHash{
    private static final int MAX_DEPTH = 4;
    /** Field names that hold runtime/UI state, not definitions. */
    private static final Set<String> SKIP = Set.of("unlocked", "minfo", "stats", "uiIcon", "fullIcon", "iconId", "lastConfig",
        "localizedName", "description", "details", "emoji", "integerId", "mapColor");

    private static final boolean DEBUG = System.getProperty("mdb.debug.contenthash") != null;

    private ContentHash(){}

    public static String compute(){
        Hasher h = new Hasher();
        for(ContentType type : ContentType.all){
            Seq<Content> list = Vars.content.getBy(type);
            h.str("type:" + type.name()).i32(list.size);
            Content[] sorted = list.toArray(Content.class);
            Arrays.sort(sorted, Comparator.comparingInt((Content c) -> c.id));
            for(Content c : sorted){
                if(DEBUG){
                    Hasher d = new Hasher();
                    dump(d, c, 0, Collections.newSetFromMap(new IdentityHashMap<>()));
                    System.err.println("[contenthash] " + type.name() + " " + (c instanceof MappableContent m ? m.name : c.id) + " " + d.hex().substring(0, 12));
                }
                h.i32(c.id);
                h.str(c instanceof MappableContent m ? m.name : c.getClass().getName());
                h.str(c.getClass().getName());
                dump(h, c, 0, Collections.newSetFromMap(new IdentityHashMap<>()));
            }
        }
        return h.hex();
    }

    private static void dump(Hasher h, Object o, int depth, Set<Object> seen){
        if(o == null){ h.i8(0); return; }
        if(o instanceof Content c){ h.i8(1).str(c instanceof MappableContent m ? m.name : String.valueOf(c.id)); if(depth > 0) return; }
        if(o instanceof Color c){ h.i8(2).i32(c.rgba8888()); return; }
        if(o instanceof ItemStack s){ h.i8(3).str(s.item == null ? null : s.item.name).i32(s.amount); return; }
        if(o instanceof LiquidStack s){ h.i8(4).str(s.liquid == null ? null : s.liquid.name).f32(s.amount); return; }
        if(depth > MAX_DEPTH || !seen.add(o)){ h.i8(5); return; }

        Class<?> cls = o.getClass();
        List<Field> fields = new ArrayList<>();
        for(Class<?> k = cls; k != null && k != Object.class; k = k.getSuperclass()){
            if(!k.getName().startsWith("mindustry.")) break;
            for(Field f : k.getDeclaredFields()){
                int m = f.getModifiers();
                if(Modifier.isStatic(m) || Modifier.isTransient(m) || f.isSynthetic() || SKIP.contains(f.getName())) continue;
                fields.add(f);
            }
        }
        fields.sort(Comparator.comparing((Field f) -> f.getName()).thenComparing(f -> f.getDeclaringClass().getName()));
        h.i8(6).str(cls.getName()).i32(fields.size());
        for(Field f : fields){
            Object v;
            try{
                f.setAccessible(true);
                v = f.get(o);
            }catch(ReflectiveOperationException | RuntimeException e){
                h.str(f.getName()).i8(7);
                continue;
            }
            h.str(f.getName());
            value(h, v, depth + 1, seen);
        }
    }

    private static void value(Hasher h, Object v, int depth, Set<Object> seen){
        if(v == null) h.i8(0);
        else if(v instanceof Boolean b) h.i8(10).bool(b);
        else if(v instanceof Integer i) h.i8(11).i32(i);
        else if(v instanceof Long l) h.i8(12).i64(l);
        else if(v instanceof Short s) h.i8(11).i32(s);
        else if(v instanceof Byte s) h.i8(11).i32(s);
        else if(v instanceof Character s) h.i8(11).i32(s);
        else if(v instanceof Float f) h.i8(13).f32(f);
        else if(v instanceof Double d) h.i8(14).f64(d);
        else if(v instanceof String s) h.i8(15).str(s);
        else if(v instanceof Enum<?> e) h.i8(16).str(e.getDeclaringClass().getName() + "." + e.name());
        else if(v instanceof Content || v instanceof Color || v instanceof ItemStack || v instanceof LiquidStack) dump(h, v, depth, seen);
        else if(v.getClass().isArray()){
            int n = Array.getLength(v);
            h.i8(17).i32(n);
            for(int i = 0; i < n; i++) value(h, Array.get(v, i), depth + 1, seen);
        }else if(v instanceof Seq<?> s){
            h.i8(18).i32(s.size);
            for(Object x : s) value(h, x, depth + 1, seen);
        }else if(v.getClass().getName().startsWith("mindustry.") && !v.getClass().isSynthetic() && !v.getClass().getName().contains("$$Lambda")
            && !(v instanceof mindustry.entities.Effect)){
            dump(h, v, depth, seen);
        }else{
            h.i8(19); // lambdas, arc objects (regions, funcs, maps): not definition data
        }
    }
}
