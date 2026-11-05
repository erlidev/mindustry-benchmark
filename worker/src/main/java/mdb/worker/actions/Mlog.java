package mdb.worker.actions;

import arc.struct.*;
import arc.util.serialization.*;
import mdb.worker.*;
import mindustry.gen.*;
import mindustry.logic.*;
import mindustry.logic.LExecutor.*;
import mindustry.world.blocks.logic.LogicBlock.*;

import java.nio.charset.*;
import java.util.regex.*;

import static mindustry.Vars.*;

/**
 * The mlog validation pipeline (spec "Mindustry Logic"): parse with line-numbered errors, reject over-long programs,
 * report statements that silently become {@code noop}, canonicalise, compress and enforce the 16,000 byte limit.
 */
public final class Mlog{
    private Mlog(){}

    public static final int MAX_STATEMENTS = 1000, MAX_COMPRESSED = 16_000, MAX_BYTES = 100 * 1024;
    private static final Pattern JUMP_LABEL = Pattern.compile("Undefined jump location: \"([^\"]*)\"");

    public static final class Validation{
        public final Jval errors = Jval.newArray();
        public final Jval warnings = Jval.newArray();
        public String canonical;
        public byte[] compressed;
        public int statements;

        public boolean ok(){
            return errors.asArray().size == 0;
        }

        public Jval toJson(boolean includeCanonical){
            Jval o = Jval.newObject();
            o.put("ok", ok());
            if(errors.asArray().size > 0) o.add("errors", errors);
            if(warnings.asArray().size > 0) o.add("warnings", warnings);
            o.put("statements", statements);
            if(compressed != null) o.put("bytes", compressed.length);
            if(includeCanonical && canonical != null && ok()) o.put("canonical", canonical);
            return o;
        }
    }

    private static void issue(Jval list, int line, String code, String msg){
        list.add(Jx.obj("line", line > 0 ? line : null, "code", code, "msg", msg));
    }

    /** Validate (no world effect). {@code links} are encoded into the compressed size check (may be empty). */
    public static Validation validate(String code, Seq<LogicLink> links){
        Validation v = new Validation();
        if(code == null) code = "";
        if(code.getBytes(StandardCharsets.UTF_8).length > MAX_BYTES){
            issue(v.errors, 0, "too_large", "code is larger than " + MAX_BYTES + " bytes");
            return v;
        }
        String[] srcLines = code.replace('\r', '\n').split("\n", -1);
        MdbLogicProbe.Parsed parsed = MdbLogicProbe.parse(code);
        if(parsed.error != null){
            int line = parsed.errorLine;
            String msg = parsed.error.startsWith("Invalid code. ") ? parsed.error.substring("Invalid code. ".length()) : parsed.error;
            Matcher m = JUMP_LABEL.matcher(msg);
            if(m.find()){
                Pattern p = Pattern.compile("^\\s*jump\\s+" + Pattern.quote(m.group(1)) + "(\\s|$|;|#)");
                for(int i = 0; i < srcLines.length; i++){
                    if(p.matcher(srcLines[i]).find()){
                        line = i + 1;
                        break;
                    }
                }
            }
            issue(v.errors, line, "syntax", msg);
            return v;
        }
        if(parsed.overLimit){
            issue(v.errors, 0, "too_many_statements", "more than " + MAX_STATEMENTS + " statements; the engine silently drops everything after the " + MAX_STATEMENTS + "th");
            return v;
        }
        v.statements = parsed.statements.size;
        for(int i = 0; i < parsed.statements.size; i++){
            if(MdbLogicProbe.isInvalid(parsed.statements.get(i))){
                int line = parsed.lines.get(i);
                String text = line >= 1 && line <= srcLines.length ? srcLines[line - 1].trim() : "";
                if(text.length() > 60) text = text.substring(0, 60) + "...";
                String first = text.isEmpty() ? "" : text.split("[\\s;#]+")[0];
                issue(v.warnings, line, "noop", "'" + text + "' is not a valid instruction here (unknown, malformed or world-processor-only"
                    + (first.isEmpty() ? "" : "; first word '" + first + "'") + "); the engine runs it as noop");
            }
        }
        v.canonical = MdbLogicProbe.write(parsed.statements);
        v.compressed = compress(v.canonical, links == null ? new Seq<>() : links);
        if(v.compressed.length > MAX_COMPRESSED){
            issue(v.errors, 0, "too_large", "compressed program is " + v.compressed.length + " bytes; the limit is " + MAX_COMPRESSED);
        }
        return v;
    }

    private static byte[] compress(String code, Seq<LogicLink> links){
        return mindustry.world.blocks.logic.LogicBlock.compress(code, links);
    }

    /** Unique link variable names for a list of buildings, in order (e.g. cell1, cell2, switch1). */
    public static Seq<LogicLink> makeLinks(Seq<Building> targets, int originX, int originY){
        Seq<LogicLink> out = new Seq<>();
        ObjectIntMap<String> counts = new ObjectIntMap<>();
        for(Building b : targets){
            String base = mindustry.world.blocks.logic.LogicBlock.getLinkName(b.block);
            int n = counts.get(base, 0) + 1;
            counts.put(base, n);
            out.add(new LogicLink(b.tileX() - originX, b.tileY() - originY, base + n, true));
        }
        return out;
    }

    // ------------------------------------------------------------------ read_processor

    public static String show(LVar v){
        if(v.isobj){
            Object o = v.objval;
            if(o == null) return "null";
            if(o instanceof String s) return "\"" + (s.length() > 60 ? s.substring(0, 60) + "..." : s) + "\"";
            if(o instanceof Building b) return b.block.name + "@" + b.tileX() + "," + b.tileY();
            if(o instanceof Unit u) return u.type.name + "#" + u.id;
            if(o instanceof mindustry.ctype.MappableContent c) return c.name;
            if(o instanceof mindustry.game.Team t) return t.name;
            return o.toString();
        }
        double d = v.numval;
        if(d == Math.rint(d) && Math.abs(d) < 1e15) return Long.toString((long)d);
        return Double.toString(Jx.r2(d));
    }

    public static Jval read(LogicBuild b){
        LExecutor ex = b.executor;
        Jval o = Jval.newObject();
        o.put("block", b.block.name);
        o.put("x", b.tileX());
        o.put("y", b.tileY());
        o.put("team", b.team.name);
        o.put("counter", (int)ex.counter.numval);
        o.put("ipt", b.ipt);
        o.put("enabled", b.enabled);
        o.put("statements", ex.instructions.length);
        Object unit = ex.unit.objval;
        if(unit instanceof Unit u && ex.unit.isobj) o.put("unit", u.type.name + "#" + u.id);
        Jval vars = Jval.newObject();
        int n = 0;
        for(LVar var : ex.vars){
            if(var.constant || var.name == null || var.name.startsWith("@") || var.name.startsWith("___")) continue;
            if(n++ >= 60){
                o.put("vars_truncated", true);
                break;
            }
            vars.put(var.name, show(var));
        }
        o.add("vars", vars);
        if(ex.textBuffer.length() > 0) o.put("text", ex.textBuffer.toString());
        Jval links = Jval.newArray();
        for(LogicLink l : b.links){
            Building tb = world.build(l.x, l.y);
            links.add(Jx.obj("name", l.name, "x", l.x, "y", l.y, "block", tb == null ? null : tb.block.name, "valid", l.valid));
        }
        if(links.asArray().size > 0) o.add("links", links);
        o.put("code", b.code);
        return o;
    }
}
