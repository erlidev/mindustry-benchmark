package mdb.worker.spectate;

import arc.struct.*;
import arc.util.*;
import mindustry.game.*;
import mindustry.gen.*;
import mindustry.ui.*;

import static mindustry.Vars.*;

/**
 * The spectator controls, built from classic server-driven menus ({@code Call.menu}, {@code ui/Menus.java:111-120}) and chat commands.
 * One menu id serves every panel: the server remembers per player what each button of the open panel does. The main panel is a
 * remote control (it is shown again after each press; Close hides it): speed, pause, seek by turns, waves and events, the timeline
 * panel (percent, waves), the events list, camera, episode list. Controls are shared by everyone on the mirror.
 */
public class MirrorMenus{
    /** A panel under construction: rows of labelled actions. */
    static class Panel{
        String title = "Replay", message = "";
        final Seq<Seq<String>> rows = new Seq<>();
        final Seq<Runnable> acts = new Seq<>();

        Panel row(){
            rows.add(new Seq<String>());
            return this;
        }

        Panel button(String label, Runnable act){
            if(rows.isEmpty()) row();
            rows.peek().add(label);
            acts.add(act);
            return this;
        }
    }

    final Mirror m;
    final MirrorHud hud;
    final int menuId;
    final IntMap<Seq<Runnable>> open = new IntMap<>();
    /** Players whose controls are shown again once their client confirmed the next world load. */
    final IntSet reopenAfterLoad = new IntSet();

    MirrorMenus(Mirror m, MirrorHud hud){
        this.m = m;
        this.hud = hud;
        menuId = Menus.registerMenu(this::chose);
        var cmds = netServer.clientCommands;
        for(String name : new String[]{"menu", "m", "controls"}){
            cmds.<Player>register(name, "Open the replay controls (speed, seek, waves, events).", (a, p) -> main(p));
        }
        cmds.<Player>register("speed", "<1|2|4|8>", "Set the replay speed for everyone.", (a, p) -> {
            double v = Strings.parseDouble(a[0], 0);
            if(v == 1 || v == 2 || v == 4 || v == 8) m.setSpeed(v, p.plainName());
            else p.sendMessage("[scarlet]speed must be 1, 2, 4 or 8");
        });
        cmds.<Player>register("pause", "Pause or resume the replay for everyone.", (a, p) -> m.setPaused(!m.paused, p.plainName()));
        cmds.<Player>register("live", "Jump to the live edge of the game.", (a, p) -> m.requestLive(p.plainName()));
        cmds.<Player>register("seek", "<turn|tTICK|wWAVE|PERCENT%|+N|-N|start|live>", "Go to a turn (42), tick (t9000), wave (w6), percent (50%), relative turns (+5, -5), the start or the live edge.",
            (a, p) -> seek(p, a[0]));
        cmds.<Player>register("next", "[wave|event|core|loss]", "Go to the next wave or event.", (a, p) -> step(p, true, a.length > 0 ? a[0] : "event"));
        cmds.<Player>register("prev", "[wave|event|core|loss]", "Go to the previous wave or event.", (a, p) -> step(p, false, a.length > 0 ? a[0] : "event"));
        cmds.<Player>register("follow", "Toggle the follow-the-agent camera for yourself.", (a, p) -> toggleFollow(p));
        cmds.<Player>register("labels", "Toggle the labels on build plans and unit targets (for everyone).", (a, p) -> toggleLabels(p));
        cmds.<Player>register("lobby", "Return to the episode list.", (a, p) -> hud.backToLobby(p));
        arc.Events.on(EventType.PlayerConnectionConfirmed.class, e -> {
            if(reopenAfterLoad.remove(e.player.id)) main(e.player);
        });
    }

    /** A seek that sends no new world (already there): show the controls to those waiting for one. */
    void flushReopen(){
        for(Player p : SpectatorNet.spectators()) if(reopenAfterLoad.remove(p.id)) main(p);
    }

    // ------------------------------------------------------------------ commands

    void toggleFollow(Player p){
        boolean free = !hud.freeCamera.remove(p.id);
        if(free) hud.freeCamera.add(p.id);
        p.sendMessage(free ? "[accent]Free camera. /follow follows the agent again." : "[accent]Following the agent.");
    }

    void toggleLabels(Player p){
        hud.labelsOn = !hud.labelsOn;
        Call.sendMessage("[accent]" + p.plainName() + " turned the plan labels " + (hud.labelsOn ? "on" : "off"));
    }

    void seek(Player p, String arg){
        String who = p.plainName();
        String a = arg.trim().toLowerCase();
        try{
            if(a.equals("live") || a.equals("end")) m.requestLive(who);
            else if(a.equals("start") || a.equals("restart")) m.requestSeekTick(0, who);
            else if(a.endsWith("%")){
                double pct = Math.max(0, Math.min(100, Strings.parseDouble(a.substring(0, a.length() - 1), -1)));
                if(pct < 0) throw new NumberFormatException();
                m.requestSeekTick((long)(m.liveTick * pct / 100.0), who);
            }else if(a.startsWith("t")) m.requestSeekTick(Long.parseLong(a.substring(1)), who);
            else if(a.startsWith("w")){
                Timeline.Event e = m.timeline.wave(Integer.parseInt(a.substring(1)));
                if(e == null) p.sendMessage("[scarlet]No wave " + MirrorHud.esc(a.substring(1), 8) + " in the log (yet). Last wave seen: " + m.timeline.maxWave);
                else m.requestSeekTick(e.landing(), who);
            }else if(a.startsWith("+") || a.startsWith("-")){
                int d = Integer.parseInt(a.substring(1));
                m.requestSeekTurn(Math.max(0, m.turnsDone + (a.startsWith("+") ? d : -d)), who);
            }else m.requestSeekTurn(Integer.parseInt(a), who);
        }catch(NumberFormatException e){
            p.sendMessage("[scarlet]Usage: /seek <turn | tTICK | wWAVE | PERCENT% | +N | -N | start | live>");
        }
    }

    static int kinds(String name){
        return switch(name.toLowerCase()){
            case "wave", "waves" -> Timeline.WAVE;
            case "core" -> Timeline.CORE;
            case "loss", "lost", "destroyed" -> Timeline.LOSS;
            case "all", "any" -> Timeline.ANY;
            default -> Timeline.NOT_WAVE;
        };
    }

    /** Next/previous wave or event; says what it did (or why not) to the requester. */
    void step(Player p, boolean forward, String kind){
        int k = kinds(kind);
        long at = m.tick;
        Timeline.Event e = forward ? m.timeline.next(at, k) : m.timeline.prev(at, k);
        if(e == null){
            p.sendMessage("[lightgray]No " + (forward ? "next " : "previous ") + (k == Timeline.WAVE ? "wave" : "event") + " in the log" + (forward && !m.log.finished() ? " yet." : "."));
            return;
        }
        Call.sendMessage("[accent]" + p.plainName() + "[] -> " + e.label + " (" + clock(e.tick) + ")");
        m.requestSeekTick(e.landing(), p.plainName());
    }

    static String clock(long tick){
        long s = tick / 60;
        return (s / 60) + ":" + (s % 60 < 10 ? "0" : "") + (s % 60);
    }

    // ------------------------------------------------------------------ panels

    void show(Player p, Panel panel){
        if(p.con == null || !p.con.isConnected()) return;
        String[][] opts = new String[panel.rows.size][];
        for(int i = 0; i < opts.length; i++) opts[i] = panel.rows.get(i).toArray(String.class);
        open.put(p.id, panel.acts);
        Call.menu(p.con, menuId, panel.title, panel.message, opts);
    }

    void chose(Player p, int option){
        Seq<Runnable> acts = open.remove(p.id);
        if(acts == null || option < 0 || option >= acts.size) return;
        try{
            acts.get(option).run();
        }catch(Throwable t){
            Log.err("menu action failed", t);
        }
    }

    /** Runs {@code act}, then shows the main panel again: right away, or after the reload when the action reloads the world. */
    private Runnable then(Player p, Runnable act, boolean reloads){
        return () -> {
            act.run();
            if(reloads && m.pendingSeek != null) reopenAfterLoad.add(p.id); // shown again once this client loaded the new world
            else main(p);
        };
    }

    void main(Player p){
        Panel pn = new Panel();
        pn.title = "Replay controls";
        pn.message = hud.statusBlock(p);
        boolean live = !m.log.finished();
        String who = p.plainName();
        pn.row().button(m.paused ? "Resume" : "Pause", then(p, () -> m.setPaused(!m.paused, who), false));
        for(int sp : new int[]{1, 2, 4, 8}){
            pn.button((!m.paused && m.speed == sp ? "[accent]" : "") + sp + "x", then(p, () -> m.setSpeed(sp, who), false));
        }
        pn.row();
        for(int d : new int[]{-10, -1, 1, 10}){
            pn.button((d > 0 ? "+" : "") + d + (Math.abs(d) == 1 ? " turn" : " turns"),
                then(p, () -> m.requestSeekTurn(Math.max(0, m.turnsDone + d), who), true));
        }
        pn.row();
        pn.button("< Wave", then(p, () -> step(p, false, "wave"), true));
        pn.button("Wave >", then(p, () -> step(p, true, "wave"), true));
        pn.button("< Event", then(p, () -> step(p, false, "event"), true));
        pn.button("Event >", then(p, () -> step(p, true, "event"), true));
        pn.row();
        pn.button("Timeline...", () -> timeline(p));
        pn.button(live ? "Jump to live" : "Go to end", then(p, () -> m.requestLive(who), true));
        pn.button("Restart", then(p, () -> m.requestSeekTick(0, who), true));
        pn.row();
        pn.button(hud.freeCamera.contains(p.id) ? "Camera: free" : "Camera: follow agent", then(p, () -> toggleFollow(p), false));
        pn.button(hud.labelsOn ? "Labels: on" : "Labels: off", then(p, () -> toggleLabels(p), false));
        if(m.lobbyPort > 0) pn.button("Episode list", () -> hud.backToLobby(p));
        pn.button("Close", () -> {});
        show(p, pn);
    }

    void timeline(Player p){
        Panel pn = new Panel();
        pn.title = "Timeline";
        String who = p.plainName();
        StringBuilder sb = new StringBuilder(hud.statusBlock(p));
        sb.append("\n\n[lightgray]| wave   ! core hit / end   > you are here[]");
        pn.message = sb.toString();
        pn.row();
        for(int pct : new int[]{0, 25, 50, 75, 100}){
            pn.button(pct + "%", then(p, () -> m.requestSeekTick((long)(m.liveTick * pct / 100.0), who), true));
        }
        Seq<Timeline.Event> waves = m.timeline.waves();
        int n = 0;
        for(Timeline.Event e : waves){
            if(n >= 40) break;
            if(n % 5 == 0) pn.row();
            pn.button("W" + e.wave, then(p, () -> m.requestSeekTick(e.landing(), who), true));
            n++;
        }
        pn.row();
        pn.button("Events...", () -> events(p));
        pn.button("Back", () -> main(p));
        show(p, pn);
    }

    void events(Player p){
        Panel pn = new Panel();
        pn.title = "Events";
        String who = p.plainName();
        pn.message = "[lightgray]Goes to 2 s before the event. Nearest to where you are.[]";
        Seq<Timeline.Event> list = m.timeline.events;
        long at = m.tick;
        int idx = 0;
        while(idx < list.size && list.get(idx).tick < at) idx++;
        int from = Math.max(0, Math.min(idx - 5, list.size - 14)), to = Math.min(list.size, from + 14);
        for(int i = from; i < to; i++){
            Timeline.Event e = list.get(i);
            String col = e.kind == Timeline.WAVE ? "[yellow]" : e.kind == Timeline.LOSS ? "[orange]" : "[scarlet]";
            pn.row().button(col + clock(e.tick) + "[]  " + e.label, then(p, () -> m.requestSeekTick(e.landing(), who), true));
        }
        if(list.isEmpty()) pn.message += "\nNo events logged yet.";
        pn.row().button("Back", () -> timeline(p));
        show(p, pn);
    }
}
