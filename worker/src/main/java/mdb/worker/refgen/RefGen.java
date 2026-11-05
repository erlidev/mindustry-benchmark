package mdb.worker.refgen;

import arc.*;
import arc.files.*;
import arc.struct.*;
import arc.util.*;
import arc.util.serialization.*;
import mdb.worker.*;
import mindustry.content.*;
import mindustry.content.TechTree.*;
import mindustry.ctype.*;
import mindustry.gen.*;
import mindustry.core.Version;
import mindustry.logic.*;
import mindustry.type.*;
import mindustry.world.meta.*;

import java.io.*;
import java.lang.reflect.*;
import java.nio.charset.*;
import java.security.*;
import java.util.*;

import static mindustry.Vars.*;

/**
 * Reference generator (spec: "Content records and the generator").
 *
 * <pre>
 * java -cp mdb-worker.jar:mindustry-server.jar:assets mdb.worker.refgen.RefGen --out reference [--data-dir DIR]
 * java -cp ... mdb.worker.refgen.RefGen --verify [--out reference] [--only name,name]
 * </pre>
 *
 * Boots exactly as the worker does (English bundle before content creation), walks every content type and writes
 * {@code content.jsonl}, {@code techtree.json}, {@code hints.json}, {@code mlog.json}, {@code coverage.json} and
 * {@code refgen.json} (engine versions and hashes; the Python builder merges it into {@code manifest.json}).
 */
public final class RefGen{
    public static void main(String[] args) throws Exception{
        PrintStream out = new PrintStream(new FileOutputStream(FileDescriptor.out), false, StandardCharsets.UTF_8);
        System.setOut(System.err);
        String outDir = "reference", dataDir = null, only = null;
        boolean verify = false;
        for(int i = 0; i < args.length; i++){
            switch(args[i]){
                case "--out" -> outDir = args[++i];
                case "--data-dir" -> dataDir = args[++i];
                case "--verify" -> verify = true;
                case "--only" -> only = args[++i];
                default -> {
                    System.err.println("usage: RefGen --out DIR [--verify] [--only a,b] [--data-dir DIR]");
                    System.exit(2);
                }
            }
        }
        Log.level = Log.LogLevel.warn;
        Log.useColors = false;
        Log.logger = (lvl, text) -> System.err.println("[" + lvl.name().toUpperCase() + "] " + Log.removeColors(text));
        if(dataDir == null) dataDir = java.nio.file.Files.createTempDirectory("refgen").toString();

        Engine engine = new Engine(new Fi(new File(dataDir).getAbsoluteFile()));
        engine.boot();
        try{
            if(verify){
                boolean ok = Verify.run(engine, new File(outDir), only == null ? null : Set.of(only.split(",")), out);
                out.flush();
                System.exit(ok ? 0 : 1);
            }
            generate(engine, new File(outDir), out);
        }finally{
            out.flush();
        }
        System.exit(0);
    }

    // ------------------------------------------------------------------ generation

    static void generate(Engine engine, File dir, PrintStream log) throws Exception{
        dir.mkdirs();
        // computeStats on every content once so coverage can read the Stat keys
        Seq<Content> all = new Seq<>();
        ContentType[] order = {ContentType.item, ContentType.liquid, ContentType.status, ContentType.block, ContentType.unit, ContentType.weather,
            ContentType.planet, ContentType.sector, ContentType.unitCommand, ContentType.unitStance, ContentType.team};
        for(mindustry.world.Block b : content.blocks()){
            if(b instanceof mindustry.world.blocks.distribution.Conveyor && b.buildVisibility == BuildVisibility.shown){
                Records.conveyorMeasured.put(b.name, RJ.r(Verify.measureConveyor(engine, b.name)));
            }
        }
        StringBuilder jsonl = new StringBuilder();
        ObjectIntMap<String> counts = new ObjectIntMap<>();
        Jval coverage = Jval.newObject();
        Jval gaps = Jval.newObject();
        int recorded = 0, total = 0, withStats = 0;
        for(ContentType t : order){
            Seq<Content> list = content.getBy(t).copy();
            list.sort((a, b) -> a instanceof MappableContent ma && b instanceof MappableContent mb ? ma.name.compareTo(mb.name) : 0);
            for(Content c : list){
                if(c instanceof MappableContent m && (m.name.startsWith("legacy-") && false)) continue;
                total++;
                Jval r = Records.record(c);
                if(r == null) continue;
                recorded++;
                counts.increment(r.getString("type"), 0, 1);
                jsonl.append(r.toString(Jval.Jformat.plain)).append('\n');
                if(c instanceof UnlockableContent uc){
                    Stats s = uc.computeStats();
                    Jval miss = Coverage.check(uc, r, s);
                    withStats++;
                    if(miss != null) gaps.put(uc.name, miss);
                }
            }
        }
        write(new File(dir, "content.jsonl"), jsonl.toString());
        Jval counts_j = Jval.newObject();
        for(var e : counts) counts_j.put(e.key, e.value);

        coverage.put("content_total", total);
        coverage.put("records", recorded);
        coverage.put("counts", counts_j);
        coverage.put("stats_checked", withStats);
        coverage.put("stat_keys", Coverage.statKeys());
        coverage.put("stat_gaps", gaps);
        write(new File(dir, "coverage.json"), coverage.toString(Jval.Jformat.formatted));

        write(new File(dir, "techtree.json"), techTree().toString(Jval.Jformat.plain));
        write(new File(dir, "hints.json"), hints().toString(Jval.Jformat.formatted));
        write(new File(dir, "mlog.json"), mlog().toString(Jval.Jformat.formatted));

        Jval meta = Jval.newObject();
        meta.put("engine_version", Version.buildString());
        meta.put("build", Version.build);
        meta.put("revision", Version.revision);
        meta.put("engine_content_hash", engine.contentHash);
        for(var e : engine.engineInfo.entrySet()) meta.put("engine_info_" + e.getKey(), String.valueOf(e.getValue()));
        meta.put("records", recorded);
        write(new File(dir, "refgen.json"), meta.toString(Jval.Jformat.formatted));
        log.println("refgen: " + recorded + " records of " + total + " content entries; stat gaps in " + gaps.asObject().size + " entries");
    }

    static void write(File f, String text) throws IOException{
        java.nio.file.Files.writeString(f.toPath(), text, StandardCharsets.UTF_8);
    }

    // ------------------------------------------------------------------ tech tree

    static Jval techTree(){
        Jval nodes = Jval.newArray();
        for(TechNode n : TechTree.all){
            Jval o = Jval.newObject();
            o.put("name", n.content.name);
            o.put("type", n.content.getContentType().name());
            if(n.parent != null) o.put("parent", n.parent.content.name);
            else o.put("root", n.name == null ? n.content.name : n.name);
            o.put("depth", n.depth);
            RJ.put(o, "cost", n.requirements);
            Jval obj = Jval.newArray();
            for(var ob : n.objectives) obj.add(ob.toString());
            RJ.put(o, "objectives", obj);
            if(n.planet != null) o.put("planet", n.planet.name);
            nodes.add(o);
        }
        Jval r = Jval.newObject();
        r.put("nodes", nodes);
        return r;
    }

    // ------------------------------------------------------------------ hints

    static Jval hints(){
        Jval o = Jval.newObject();
        Seq<String> keys = new Seq<>();
        for(var e : Core.bundle.getProperties()){
            if(e.key.startsWith("hint.")) keys.add(e.key);
        }
        keys.sort();
        for(String k : keys) o.put(k, Records.clean(Core.bundle.get(k)));
        return o;
    }

    // ------------------------------------------------------------------ mlog instruction registry

    static Jval mlog(){
        Jval root = Jval.newObject();
        Jval list = Jval.newArray();
        for(arc.func.Prov<LStatement> prov : mindustry.gen.LogicIO.allStatements){
            LStatement st = prov.get();
            Jval o = Jval.newObject();
            StringBuilder sb = new StringBuilder();
            st.write(sb);
            String example = sb.toString();
            String name = example.split(" ")[0];
            o.put("name", name);
            o.put("category", st.category().name);
            o.put("privileged", st.privileged());
            o.put("class", st.getClass().getSimpleName());
            o.put("example", example);
            // field order = token order
            Jval fields = Jval.newArray();
            for(Field f : declaredFields(st.getClass())){
                Jval fo = Jval.newObject();
                fo.put("name", f.getName());
                if(f.getType().isEnum()){
                    Jval opts = Jval.newArray();
                    for(Object c : f.getType().getEnumConstants()) opts.add(c instanceof Enum<?> e ? enumKey(e) : c.toString());
                    fo.put("options", opts);
                }else if(f.getType() == LAccess.class){
                    fo.put("note", "LAccess name");
                }
                try{
                    f.setAccessible(true);
                    Object v = f.get(st);
                    if(v != null && !f.getType().isEnum()) fo.put("default", v.toString());
                }catch(IllegalAccessException ignored){}
                fields.add(fo);
            }
            o.put("fields", fields);
            String key = "lst." + name.toLowerCase(Locale.ROOT);
            // bundle keys are lst.<class-ish name>; try a few
            String desc = null;
            for(String k : new String[]{"lst." + name, "lst." + st.getClass().getSimpleName().replace("Statement", "").toLowerCase(Locale.ROOT),
                "lst." + name.toLowerCase(Locale.ROOT)}){
                if(Core.bundle.has(k)){
                    desc = Records.clean(Core.bundle.get(k));
                    break;
                }
            }
            if(desc != null) o.put("desc", desc);
            list.add(o);
        }
        root.put("statements", list);
        // enum value descriptions: lenum.*
        Jval lenum = Jval.newObject();
        Seq<String> keys = new Seq<>();
        for(var e : Core.bundle.getProperties()) if(e.key.startsWith("lenum.")) keys.add(e.key);
        keys.sort();
        for(String k : keys) lenum.put(k.substring(6), Records.clean(Core.bundle.get(k)));
        root.put("lenum", lenum);
        // sensor / control accessors
        Jval laccess = Jval.newArray();
        for(LAccess a : LAccess.all){
            Jval e = Jval.newObject();
            e.put("name", a.name());
            RJ.put(e, "params", a.params);
            e.put("kind", a.isObj ? "object" : "number");
            laccess.add(e);
        }
        root.put("laccess", laccess);
        return root;
    }

    static String enumKey(Enum<?> e){
        // ConditionOp, LogicOp, etc. expose the mlog token as a field `symbol` or `name`
        for(String f : new String[]{"name", "symbol"}){
            try{
                Field fl = e.getClass().getDeclaredField(f);
                fl.setAccessible(true);
                Object v = fl.get(e);
                if(v instanceof String s && !s.isEmpty() && !f.equals("name")) return e.name() + "(" + s + ")";
            }catch(ReflectiveOperationException ignored){}
        }
        return e.name();
    }

    static List<Field> declaredFields(Class<?> c){
        List<Field> out = new ArrayList<>();
        Deque<Class<?>> chain = new ArrayDeque<>();
        for(Class<?> k = c; k != null && k != LStatement.class && k != Object.class; k = k.getSuperclass()) chain.push(k);
        for(Class<?> k : chain){
            for(Field f : k.getDeclaredFields()){
                int m = f.getModifiers();
                if(Modifier.isStatic(m) || Modifier.isTransient(m) || f.isSynthetic()) continue;
                out.add(f);
            }
        }
        return out;
    }

    static String sha256(byte[] b){
        try{
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(b));
        }catch(NoSuchAlgorithmException e){
            throw new IllegalStateException(e);
        }
    }
}
