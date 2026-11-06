package mdb.worker.spectate;

import arc.files.*;
import arc.struct.*;
import arc.util.*;
import arc.util.serialization.*;

import java.io.*;
import java.nio.charset.*;

/**
 * Read side of an episode's run directory ({@code runs/<episode>/}): {@code episode.json}, the streaming files
 * {@code actions.jsonl} / {@code keyframes.jsonl} / {@code transcript.jsonl} and {@code metrics.json}. The live service
 * appends to the JSONL files as the episode runs, so a {@link Tail} reads whatever complete lines exist and remembers its
 * offset; the mirror never writes here and never talks to the live worker (spec "Live spectating").
 */
public class EpisodeLog{
    public final Fi dir;
    public final Jval episode;
    public final Tail actions, keyframes, transcript;

    public EpisodeLog(Fi dir){
        this.dir = dir;
        this.episode = readJson(dir.child("episode.json"));
        if(episode == null) throw new IllegalArgumentException("no readable episode.json in " + dir.path());
        actions = new Tail(dir.child("actions.jsonl").file());
        keyframes = new Tail(dir.child("keyframes.jsonl").file());
        transcript = new Tail(dir.child("transcript.jsonl").file());
    }

    public static Jval readJson(Fi f){
        try{
            if(!f.exists()) return null;
            return Jval.read(f.readString("UTF-8"));
        }catch(Throwable t){
            return null; // half-written by the live service: the caller retries
        }
    }

    public String id(){
        return str(episode, "id", dir.name());
    }

    public Jval scenario(){
        return episode.get("scenario");
    }

    public String scenarioId(){
        return str(scenario(), "id", "?");
    }

    public long seed(){
        return (long)num(episode, "seed", 0);
    }

    /** Free-text label for the agent that plays: model, bot or harness name from {@code episode.json}. */
    public String agent(){
        for(String k : new String[]{"model", "bot", "harness"}){
            String v = str(episode, k, null);
            if(v != null && !v.isEmpty()) return v;
        }
        return "unknown";
    }

    public boolean finished(){
        return dir.child("metrics.json").exists();
    }

    public Jval metrics(){
        return readJson(dir.child("metrics.json"));
    }

    public String initialHash(){
        return str(episode, "initial_state_hash", null);
    }

    /** One line of {@code actions.jsonl}: the actions applied at {@code applyTick} and the step chunks that followed. */
    public static class Row{
        public int turn, slot;
        public long applyTick, tickAfter;
        public Jval actions;
        public int[] steps;
        public String reason;
    }

    public static Row parseRow(Jval j){
        Row r = new Row();
        r.turn = (int)num(j, "turn", 0);
        r.slot = (int)num(j, "slot", 0);
        r.applyTick = (long)num(j, "apply_tick", num(j, "tick", 0));
        r.tickAfter = (long)num(j, "tick_after", r.applyTick);
        Jval sub = j.get("submitted");
        r.actions = sub != null && sub.isArray() ? sub : j.get("actions");
        Jval st = j.get("steps");
        if(st != null && st.isArray() && st.asArray().size > 0){
            r.steps = new int[st.asArray().size];
            for(int i = 0; i < r.steps.length; i++) r.steps[i] = (int)Math.round(st.asArray().get(i).asDouble());
        }else{
            r.steps = new int[]{(int)num(j, "advanced", 0)};
        }
        r.reason = str(j, "reason", "");
        return r;
    }

    public static class Keyframe{
        public int turn;
        public long tick;
        public String file, hash;
    }

    public static Keyframe parseKeyframe(Jval j){
        Keyframe k = new Keyframe();
        k.turn = (int)num(j, "turn", 0);
        k.tick = (long)num(j, "tick", 0);
        k.file = str(j, "file", "");
        k.hash = str(j, "state_hash", "");
        return k;
    }

    public static String str(Jval o, String k, String def){
        if(o == null || !o.isObject() || !o.has(k)) return def;
        Jval v = o.get(k);
        if(v == null || v.isNull()) return def;
        return v.isString() ? v.asString() : v.toString(Jval.Jformat.plain);
    }

    public static double num(Jval o, String k, double def){
        if(o == null || !o.isObject() || !o.has(k)) return def;
        Jval v = o.get(k);
        return v != null && v.isNumber() ? v.asDouble() : def;
    }

    /** Incremental reader of a growing JSONL file: returns complete new lines only. */
    public static class Tail{
        private final File file;
        private long offset;
        private final ByteArrayOutputStream partial = new ByteArrayOutputStream();

        public Tail(File file){
            this.file = file;
        }

        public Seq<Jval> poll(){
            Seq<Jval> out = new Seq<>();
            if(!file.exists()) return out;
            try(RandomAccessFile raf = new RandomAccessFile(file, "r")){
                long len = raf.length();
                if(len < offset){ // truncated or replaced: start over
                    offset = 0;
                    partial.reset();
                }
                if(len == offset) return out;
                byte[] buf = new byte[(int)Math.min(len - offset, 1 << 22)];
                raf.seek(offset);
                int n = raf.read(buf);
                if(n <= 0) return out;
                offset += n;
                for(int i = 0; i < n; i++){
                    if(buf[i] == '\n'){
                        String line = partial.toString(StandardCharsets.UTF_8);
                        partial.reset();
                        if(!line.isBlank()){
                            try{
                                out.add(Jval.read(line));
                            }catch(Throwable t){
                                Log.warn("skipping unreadable line in @: @", file.getName(), t.getMessage());
                            }
                        }
                    }else{
                        partial.write(buf[i]);
                    }
                }
            }catch(IOException e){
                Log.warn("could not read @: @", file, e.getMessage());
            }
            return out;
        }
    }
}
