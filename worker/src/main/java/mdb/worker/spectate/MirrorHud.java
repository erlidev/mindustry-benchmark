package mdb.worker.spectate;

import arc.struct.*;
import arc.util.*;
import arc.util.serialization.*;
import mdb.worker.*;
import mdb.worker.net.PlayerManager.*;
import mindustry.ai.types.*;
import mindustry.entities.units.*;
import mindustry.game.*;
import mindustry.gen.*;
import mindustry.type.*;

import static mindustry.Vars.*;

/**
 * Everything a spectator sees on a mirror besides the world itself, built from the server-driven UI the v160.7 client renders
 * (spec "In-game UI"): a classic menu for the shared playback controls ({@code ui/Menus.java:111-120}), chat commands that do the
 * same, HUD text ({@code Menus.setHudText}), world labels ({@code Menus.label}) and camera control ({@code NetClient.setCameraPosition}).
 * Text that came from the agent (tool arguments, team chat) is untrusted: markup is escaped, length capped, and it is shown quoted.
 */
public class MirrorHud{
    static final int MAX_LABELS = 16, MAX_CALLS_SHOWN = 2, MAX_PLAN_LABELS = 6;
    static final long HUD_MS = 250, LABEL_MS = 500, CAMERA_MS = 33;

    /** A compacted transcript line. */
    static class ToolCall{
        long tick;
        String tool, summary, error, chat;
    }

    final Mirror m;
    final Seq<ToolCall> calls = new Seq<>();
    final IntSet freeCamera = new IntSet();
    final MirrorMenus menus;
    /** Labels on pending build plans / command targets (the stock client already draws the builder's active plan and beam). */
    boolean labelsOn = true;
    long lastHud, lastLabel, lastCamera;
    final IntSet shownLabels = new IntSet();

    public MirrorHud(Mirror m){
        this.m = m;
        menus = new MirrorMenus(m, this);
    }

    String lobbyHost(){ return m.lobbyHost; }
    int lobbyPort(){ return m.lobbyPort; }

    void backToLobby(Player p){
        if(lobbyPort() <= 0 || p.con == null){
            p.sendMessage("[lightgray]This replay was not started from a lobby.");
            return;
        }
        Call.connect(p.con, lobbyHost(), lobbyPort());
    }

    void welcome(Player p){
        Call.infoToast(p.con, "[accent]Spectating " + esc(m.log.scenarioId(), 50) + "\n[lightgray]/menu: speed, seek, waves, events, camera", 8f);
        menus.main(p);
    }

    void broadcast(String text){
        Call.sendMessage(text);
    }

    // ------------------------------------------------------------------ status

    /** LIVE (caught up with a running episode), BEHIND LIVE (running, trailing), REPLAY (finished episode) or END. */
    String badge(){
        long lag = m.liveTick - m.tick;
        if(m.log.finished()) return m.state == Mirror.State.ended ? "[accent]REPLAY - end[]" : "[accent]REPLAY[]";
        if(lag <= 120) return "[green]LIVE[]";
        return "[orange]BEHIND LIVE " + MirrorMenus.clock(lag) + "[]";
    }

    String speedText(){
        return m.paused ? "[orange]paused[]" : m.state == Mirror.State.waiting ? "waiting for the game" : m.speedLabel();
    }

    /** The block of text at the top of the menus. */
    String statusBlock(Player p){
        JvalBudgets b = new JvalBudgets(m.log.episode.get("budgets"));
        StringBuilder sb = new StringBuilder();
        sb.append(badge()).append("  [accent]").append(esc(m.log.scenarioId(), 40)).append("[]\n");
        sb.append("[lightgray]").append(esc(m.log.agent(), 40)).append("[]\n");
        sb.append("turn ").append(m.turnsDone);
        if(m.liveTurn > 0) sb.append('/').append(m.liveTurn);
        sb.append("  time ").append(MirrorMenus.clock(m.tick)).append('/').append(MirrorMenus.clock(m.liveTick));
        sb.append("  wave ").append(state.wave);
        if(state.rules.winWave > 0) sb.append('/').append(state.rules.winWave);
        sb.append("\nspeed ").append(speedText()).append("  ").append(SpectatorNet.spectators().size).append(" watching\n");
        sb.append(m.timeline.bar(m.tick, Math.max(m.liveTick, 1), 36));
        if(!m.exactTimeline) sb.append("\n[lightgray]approximate branch (loaded from a keyframe); re-syncs at the next one[]");
        return sb.toString();
    }

    // ------------------------------------------------------------------ transcript

    void transcriptPoll(Seq<Jval> lines){
        for(Jval j : lines){
            if(!j.has("tool")) continue;
            ToolCall c = new ToolCall();
            c.tick = (long)EpisodeLog.num(j, "tick", 0);
            c.tool = EpisodeLog.str(j, "tool", "?");
            Jval err = j.get("error");
            if(err != null && !err.isNull()) c.error = err.isObject() ? EpisodeLog.str(err, "code", "error") : "error";
            Jval args = j.get("args");
            c.summary = summarize(c.tool, args);
            if(c.tool.equals("team_chat") && args != null && args.isObject()) c.chat = EpisodeLog.str(args, "text", EpisodeLog.str(args, "message", ""));
            calls.add(c);
        }
    }

    /** {@code build block=mechanical-drill x=23 y=40}: scalar arguments only, at most four, each capped. */
    static String summarize(String tool, Jval args){
        StringBuilder sb = new StringBuilder(tool);
        if(args == null || !args.isObject()) return sb.toString();
        int n = 0;
        for(var e : args.asObject()){
            Jval v = e.value;
            if(n >= 4 || v == null || v.isNull() || v.isObject() || v.isArray()) continue;
            if(v.isString() && v.asString().length() > 28) continue;
            sb.append(' ').append(esc(e.key, 16)).append('=').append(esc(v.isString() ? v.asString() : v.toString(Jval.Jformat.plain), 28));
            n++;
        }
        return sb.toString();
    }

    /** Escapes Mindustry colour markup and caps the length: untrusted text must not restyle the HUD. */
    static String esc(String s, int max){
        if(s == null) return "";
        String t = s.replace("\n", " ").replace("\r", " ");
        if(t.length() > max) t = t.substring(0, max) + "...";
        return t.replace("[", "[[");
    }

    // ------------------------------------------------------------------ periodic output

    void update(long now){
        if(SpectatorNet.spectators().isEmpty()) return;
        if(now - lastHud >= HUD_MS){
            lastHud = now;
            Call.setHudText(hudText());
        }
        if(labelsOn && now - lastLabel >= LABEL_MS){
            lastLabel = now;
            labels();
        }
        if(now - lastCamera >= CAMERA_MS){
            lastCamera = now;
            camera();
        }
    }

    Slot agent(){
        for(Slot s : GameplayMethods.players.all()) if(s.alive()) return s;
        return null;
    }

    /** Compact: it sits at the top centre under the wave bar of the stock client, over the map. */
    String hudText(){
        JvalBudgets b = new JvalBudgets(m.log.episode.get("budgets"));
        StringBuilder sb = new StringBuilder();
        sb.append(badge()).append("  [accent]").append(esc(m.log.scenarioId(), 32)).append("[] [lightgray]").append(esc(m.log.agent(), 26)).append("[]\n");
        sb.append("turn ").append(m.turnsDone);
        if(b.maxTurns > 0) sb.append('/').append(b.maxTurns);
        sb.append("  ").append(MirrorMenus.clock(m.tick));
        sb.append("  wave ").append(state.wave);
        if(state.rules.winWave > 0) sb.append('/').append(state.rules.winWave);
        sb.append("  ").append(speedText());
        if(!m.exactTimeline) sb.append(" [lightgray]~[]");
        sb.append('\n').append(m.timeline.bar(m.tick, Math.max(m.liveTick, 1), 36)).append('\n');
        Slot s = agent();
        Team team = s != null ? s.team : state.rules.defaultTeam;
        var core = team.core();
        if(core != null){
            int shown = 0;
            for(Item it : content.items()){
                int amt = core.items.get(it);
                if(amt > 0 && shown++ < 5) sb.append(it.name).append(' ').append(amt).append("  ");
            }
            if(shown > 0) sb.append('\n');
        }
        int shown = 0;
        String lastChat = null;
        for(int i = calls.size - 1; i >= 0 && (shown < MAX_CALLS_SHOWN || lastChat == null); i--){
            ToolCall c = calls.get(i);
            if(c.tick > m.tick) continue;
            if(c.chat != null){
                if(lastChat == null) lastChat = c.chat;
                continue;
            }
            if(shown < MAX_CALLS_SHOWN){
                sb.append("[lightgray]> []").append(c.summary);
                if(c.error != null) sb.append(" [scarlet]").append(esc(c.error, 24)).append("[]");
                sb.append('\n');
                shown++;
            }
            if(i < calls.size - 200) break; // do not scan the whole history for a chat line
        }
        if(lastChat != null) sb.append("[lightgray]says:[] \"").append(esc(lastChat, 80)).append("\"\n");
        return sb.toString();
    }

    static class JvalBudgets{
        int maxTurns, maxCalls, maxTicks;

        JvalBudgets(Jval b){
            maxTurns = (int)EpisodeLog.num(b, "max_turns", 0);
            maxCalls = (int)EpisodeLog.num(b, "max_tool_calls", 0);
            maxTicks = (int)EpisodeLog.num(b, "max_ticks", 0);
        }
    }

    /** Labels on the agent's pending build plans and on the targets of commanded units. */
    void labels(){
        IntSet now = new IntSet();
        int n = 0;
        int flags = WorldLabel.flagBackground | WorldLabel.flagOutline | WorldLabel.flagAutoscale;
        for(Slot s : GameplayMethods.players.all()){
            Unit u = s.player.unit();
            if(u == null || !u.isValid()) continue;
            for(BuildPlan plan : u.plans){
                if(n >= MAX_PLAN_LABELS) break;
                String name = plan.block == null ? "?" : plan.block.name;
                int id = 0x10000000 | (plan.x * 997 + plan.y) & 0x0fffffff;
                String text = plan.breaking ? "[scarlet]x " + name : "[accent]+ " + name;
                float off = plan.block == null ? 4 : plan.block.size * tilesize / 2f + 5;
                Call.labelReliable(text, id, 1.2f, plan.drawx(), plan.drawy() + off, flags);
                now.add(id);
                n++;
            }
        }
        Seq<Teamc> seen = new Seq<>();
        for(Unit u : Groups.unit){
            if(n >= MAX_LABELS) break;
            if(u.team == SpectatorNet.TEAM || !(u.controller() instanceof CommandAI ai) || ai.targetPos == null) continue;
            int tx = Math.round(ai.targetPos.x / tilesize), ty = Math.round(ai.targetPos.y / tilesize);
            int id = 0x20000000 | (tx * 997 + ty) & 0x0fffffff;
            if(now.contains(id)) continue;
            Call.labelReliable("[cyan]> " + u.type.name, id, 1.2f, tx * tilesize, ty * tilesize + 6, flags);
            now.add(id);
            n++;
        }
        shownLabels.clear();
        shownLabels.addAll(now);
    }

    void camera(){
        Slot s = agent();
        if(s == null) return;
        Unit u = s.player.unit();
        float x, y;
        if(u != null && u.isValid()){
            x = u.x;
            y = u.y;
        }else{
            var core = s.team.core();
            if(core == null) return;
            x = core.x;
            y = core.y;
        }
        for(Player p : SpectatorNet.spectators()){
            if(p.con == null || !p.con.hasConnected || !p.isAdded() || freeCamera.contains(p.id)) continue;
            Call.setCameraPosition(p.con, x, y);
        }
    }
}
