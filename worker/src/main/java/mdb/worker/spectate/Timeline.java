package mdb.worker.spectate;

import arc.struct.*;
import arc.util.serialization.*;

/**
 * What happened when, for navigation: waves, core damage, losses and the end, read from the {@code wait} results in the
 * episode's transcript (the events the agent was told about, with exact ticks). Grows as the live transcript grows.
 */
public class Timeline{
    public static final int WAVE = 1, CORE = 2, LOSS = 4, END = 8, ANY = 15, NOT_WAVE = CORE | LOSS | END;
    /** Seeks land this many ticks before an event, so the viewer sees it happen. */
    public static final long LEAD = 120;
    /** Events of the same kind closer than this are one cluster (a core under fire reports a hit every turn). */
    static final long CLUSTER = 600;

    public static class Event{
        public long tick;
        public int kind, wave;
        public String label;

        public long landing(){
            return Math.max(0, tick - LEAD);
        }
    }

    public final Seq<Event> events = new Seq<>();
    public int maxWave;
    private final IntSet waveSeen = new IntSet();
    private final IntMap<Event> lastOfKind = new IntMap<>();
    private int lastDigestWave = 1;

    public Timeline(){
        waveSeen.add(1);
        put(WAVE, 0, 1, "wave 1 (start)");
        maxWave = 1;
    }

    /** One transcript line (any tool); only {@code wait} results carry events. */
    public void add(Jval line){
        Jval res = line.get("result");
        if(res == null || !res.isObject() || !"wait".equals(EpisodeLog.str(line, "tool", ""))) return;
        long tickAfter = (long)EpisodeLog.num(line, "tick_after", EpisodeLog.num(res, "tick", 0));
        Jval evs = res.get("events");
        if(evs != null && evs.isArray()){
            for(Jval e : evs.asArray()) addEvent(e);
        }
        int wave = (int)EpisodeLog.num(res, "wave", lastDigestWave);
        if(wave > lastDigestWave){
            lastDigestWave = wave;
            if(waveSeen.add(wave)) put(WAVE, tickAfter, wave, "wave " + wave); // no wave_spawned event reported: turn granularity
            maxWave = Math.max(maxWave, wave);
        }
    }

    private void addEvent(Jval e){
        String type = EpisodeLog.str(e, "type", "");
        long tick = (long)EpisodeLog.num(e, "tick", 0);
        switch(type){
            case "wave_spawned" -> {
                int w = (int)EpisodeLog.num(e, "wave", 0);
                if(w > 0 && waveSeen.add(w)){
                    put(WAVE, tick, w, "wave " + w);
                    maxWave = Math.max(maxWave, w);
                    lastDigestWave = Math.max(lastDigestWave, w);
                }
            }
            case "core_damaged" -> put(CORE, tick, 0, "core hit, " + Math.round(EpisodeLog.num(e, "hp", 0) * 100) + "% left");
            case "core_destroyed" -> put(END, tick, 0, "core destroyed");
            case "enemy_core_destroyed" -> put(END, tick, 0, "enemy core destroyed");
            case "game_over" -> put(END, tick, 0, "game over (" + (e.has("won") && e.get("won").isBoolean() && e.get("won").asBool() ? "won" : "lost") + ")");
            case "building_destroyed" -> put(LOSS, tick, 0, "lost " + (int)Math.max(1, EpisodeLog.num(e, "n", 1)) + " " + MirrorHud.esc(EpisodeLog.str(e, "block", "building"), 20));
            case "unit_lost" -> put(LOSS, tick, 0, "lost " + MirrorHud.esc(EpisodeLog.str(e, "unit", "unit"), 20));
            default -> {}
        }
    }

    private void put(int kind, long tick, int wave, String label){
        if(kind == CORE || kind == LOSS){
            Event last = lastOfKind.get(kind);
            if(last != null && tick - last.tick >= 0 && tick - last.tick < CLUSTER) return;
        }
        Event ev = new Event();
        ev.kind = kind;
        ev.tick = tick;
        ev.wave = wave;
        ev.label = label;
        // transcript order is chronological per kind; keep the list sorted by tick
        int i = events.size;
        while(i > 0 && events.get(i - 1).tick > tick) i--;
        events.insert(i, ev);
        lastOfKind.put(kind, ev);
    }

    /** First event of the given kinds whose landing point is after {@code tick}. */
    public Event next(long tick, int kinds){
        for(Event e : events) if((e.kind & kinds) != 0 && e.landing() > tick) return e;
        return null;
    }

    /** Last event of the given kinds whose landing point is before {@code tick} (with a little slack, so repeated presses walk back). */
    public Event prev(long tick, int kinds){
        for(int i = events.size - 1; i >= 0; i--){
            Event e = events.get(i);
            if((e.kind & kinds) != 0 && e.landing() < tick - 30) return e;
        }
        return null;
    }

    public Event wave(int n){
        for(Event e : events) if(e.kind == WAVE && e.wave == n) return e;
        return null;
    }

    /** Wave events in order. */
    public Seq<Event> waves(){
        return events.select(e -> e.kind == WAVE);
    }

    /** ASCII progress bar: done part, playhead, rest; {@code |} marks a wave, {@code !} a core hit or the end. Colour markup is included. */
    public String bar(long tick, long total, int width){
        total = Math.max(total, 1);
        char[] cells = new char[width];
        for(int i = 0; i < width; i++) cells[i] = '-';
        for(Event e : events){
            int c = (int)Math.min(width - 1, e.tick * width / total);
            if(e.kind == WAVE && cells[c] == '-') cells[c] = '|';
            else if((e.kind == CORE || e.kind == END) && cells[c] != '!') cells[c] = '!';
        }
        int head = (int)Math.min(width - 1, tick * width / total);
        StringBuilder sb = new StringBuilder();
        String last = "";
        for(int i = 0; i < width; i++){
            char ch = cells[i];
            String col = i == head ? "[white]" : ch == '!' ? "[scarlet]" : ch == '|' ? "[yellow]" : i < head ? "[accent]" : "[gray]";
            if(i == head) ch = '>';
            else if(ch == '-' && i < head) ch = '=';
            if(!col.equals(last)){
                sb.append(col);
                last = col;
            }
            sb.append(ch);
        }
        return sb.append("[]").toString();
    }
}
