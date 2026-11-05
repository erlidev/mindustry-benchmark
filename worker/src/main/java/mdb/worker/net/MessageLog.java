package mdb.worker.net;

import arc.struct.*;
import mdb.worker.net.PlayerManager.*;

import static mindustry.Vars.*;

/** Team chat and pings, kept so the digest can report "team messages" since the last turn. */
public class MessageLog{
    public static final class Msg{
        public final long tick;
        public final int slot;
        public final String name, text, kind;
        public final int x, y;

        Msg(long tick, int slot, String name, String text, String kind, int x, int y){
            this.tick = tick;
            this.slot = slot;
            this.name = name;
            this.text = text;
            this.kind = kind;
            this.x = x;
            this.y = y;
        }
    }

    public final Seq<Msg> all = new Seq<>();
    private static final int CAP = 200;

    public void add(Slot s, String text){
        push(new Msg((long)state.tick, s.id, s.name, text, "chat", 0, 0));
    }

    public void ping(Slot s, int x, int y, String text){
        push(new Msg((long)state.tick, s.id, s.name, text == null ? "" : text, "ping", x, y));
    }

    private void push(Msg m){
        all.add(m);
        if(all.size > CAP) all.remove(0);
    }

    public void clear(){
        all.clear();
    }
}
