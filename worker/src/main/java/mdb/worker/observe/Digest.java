package mdb.worker.observe;

import arc.*;
import arc.struct.*;
import arc.util.serialization.*;
import mdb.worker.*;
import mdb.worker.net.PlayerManager.*;
import mindustry.entities.*;
import mindustry.entities.units.*;
import mindustry.game.*;
import mindustry.game.MapObjectives.*;
import mindustry.gen.*;
import mindustry.world.blocks.power.*;
import mindustry.world.blocks.storage.CoreBlock.*;

import static mindustry.Vars.*;

/**
 * Status digest data (spec "Observation tools"): tick, wave and countdown, enemies, next waves, cores, power, units and
 * cap, the slot's unit and build queue, running objectives, new messages. "Alerts since the last turn" are the events of
 * the last {@code step}; item rates are the API's job (it differences successive digests).
 */
final class Digest{
    private Digest(){}

    static Jval digest(Params p){
        Team team = Common.team(p);
        Slot slot = Common.slot(p);
        int waves = (int)p.integer("waves", 3);
        Jval o = Jx.obj("tick", (long)state.tick + Engine.tickOffset, "wave", state.wave, "enemies", state.enemies,
            "game_over", state.gameOver ? true : null);
        if(state.gameOver && EventLog.lastWinner != null){
            o.put("winner", EventLog.lastWinner.name);
            o.put("won", EventLog.lastWinner == team);
        }
        if(state.rules.waves){
            if(state.rules.waveTimer) o.put("wave_in", Jx.r2(state.wavetime / 60f));
            if(state.rules.waitEnemies && state.enemies > 0) o.put("waiting_for_enemies", true);
            if(state.rules.winWave > 0) o.put("win_wave", state.rules.winWave);
            if(waves > 0) o.add("next_waves", Waves.digest(waves));
        }

        // cores
        Jval cores = Jval.newArray();
        int cap = 0;
        for(CoreBuild c : team.cores()){
            cores.add(Jx.obj("x", c.tileX(), "y", c.tileY(), "block", c.block.name, "hp", Common.hp(c), "health", (double)Math.round(c.health)));
            cap = Math.max(cap, c.storageCapacity);
        }
        o.add("cores", cores);
        if(!team.cores().isEmpty()){
            o.add("items", Common.items(team.core().items));
            o.put("item_cap", cap);
        }

        // power
        Jval power = Jval.newArray();
        Seq<PowerGraph> graphs = new Seq<>();
        for(var u : Groups.powerGraph){
            PowerGraph g = u.graph();
            if(g != null && !g.all.isEmpty() && g.all.first().team == team && (g.producers.size > 0 || g.consumers.size > 0 || g.batteries.size > 0)) graphs.add(g);
        }
        graphs.sort((a, b) -> Integer.compare(a.getID(), b.getID()));
        for(PowerGraph g : graphs){
            float needed = g.getLastPowerNeeded() * 60f, produced = g.getLastPowerProduced() * 60f;
            Building first = g.all.first();
            power.add(Jx.obj("x", first.tileX(), "y", first.tileY(), "n", g.all.size, "prod", produced, "need", needed,
                "stored", g.getLastPowerStored(), "cap", g.getLastCapacity(), "bal", g.getPowerBalance() * 60f));
        }
        if(power.asArray().size > 0) o.add("power", power);

        // units
        ObjectIntMap<String> counts = new ObjectIntMap<>();
        for(Unit u : team.data().units) counts.increment(u.type.name, 0, 1);
        Seq<String> keys = new Seq<>();
        for(var e : counts) keys.add(e.key);
        keys.sort();
        Jval units = Jval.newObject();
        for(String k : keys) units.put(k, counts.get(k, 0));
        o.add("units", units);
        o.put("unit_cap", Units.getCap(team));

        // slot unit and build queue
        if(slot != null){
            Unit u = slot.player.unit();
            Jval me = Jval.newObject();
            if(u != null && u.isValid()){
                me.put("x", Common.t1(u.x / tilesize));
                me.put("y", Common.t1(u.y / tilesize));
                me.put("hp", Jx.r2(u.health / u.maxHealth));
                me.put("id", u.id);
                if(u.stack.amount > 0) me.add("carry", Jx.obj("item", u.item().name, "n", u.stack.amount));
                if(slot.moving) me.add("moving_to", Jx.obj("x", Common.t1(slot.moveTarget.x / tilesize), "y", Common.t1(slot.moveTarget.y / tilesize)));
                Jval queue = Jval.newArray();
                int i = 0;
                for(BuildPlan bp : u.plans()){
                    if(i++ >= 10) break;
                    queue.add(Jx.obj("block", bp.breaking ? "deconstruct" : bp.block.name, "x", bp.x, "y", bp.y, "progress", Jx.r2(bp.progress), "stuck", bp.stuck ? true : null));
                }
                me.put("queue_n", u.plans().size);
                if(queue.asArray().size > 0) me.add("queue", queue);
            }else{
                me.put("dead", true);
            }
            o.add("me", me);
        }

        // objectives (map-maker text is untrusted): what is active now, with progress text and marker positions
        Jval objs = objectives();
        if(objs.asArray().size > 0) o.add("objectives", objs);

        // facts for a stuck agent (empty when nothing is wrong) and cumulative items delivered into the core by blocks
        Jval issues = Issues.compute(team, slot);
        if(issues.asObject().size > 0) o.add("issues", issues);
        Jval delivered = Jval.newObject();
        for(var e : state.stats.coreItemCount) if(e.value > 0) delivered.put(e.key.name, e.value);
        if(delivered.asObject().size > 0) o.add("delivered", delivered);

        // team messages since a tick
        long since = p.integer("messages_since", Long.MAX_VALUE);
        if(since != Long.MAX_VALUE){
            Jval msgs = Jval.newArray();
            for(var m : GameplayMethods.messages.all){
                if(m.tick < since) continue;
                msgs.add(Jx.obj("tick", m.tick, "from", m.name, "slot", m.slot, "kind", m.kind.equals("chat") ? null : m.kind,
                    "x", m.kind.equals("ping") ? m.x : null, "y", m.kind.equals("ping") ? m.y : null, "untrusted_text", cap(m.text, 150)));
            }
            if(msgs.asArray().size > 0) o.add("messages", msgs);
        }
        return o;
    }

    static final int MAX_OBJECTIVES = 4, MAX_MARKERS = 3;

    /** Active (qualified, visible) map objectives of the current world: type, text with progress, details, markers with tile positions. */
    static Jval objectives(){
        Jval objs = Jval.newArray();
        int k = 0;
        for(MapObjective obj : state.rules.objectives.all){
            if(!obj.qualified() || obj.hidden) continue;
            if(k++ >= MAX_OBJECTIVES) break;
            Jval jo = Jx.obj("type", obj.getClass().getSimpleName().replace("Objective", ""));
            String text = clean(obj.text()), details = clean(obj.details());
            String both = text == null ? details : details == null ? text : text + "\n" + details;
            if(both != null) jo.put("untrusted_text", cap(both, 450));
            Jval marks = Jval.newArray();
            for(ObjectiveMarker m : obj.markers){
                if(!(m instanceof PosMarker pm) || marks.asArray().size >= MAX_MARKERS) continue;
                String mt = m instanceof ShapeTextMarker st ? st.text : m instanceof TextMarker tm ? tm.text : null;
                if(mt != null && mt.startsWith("@") && Core.bundle != null) mt = Core.bundle.get(mt.substring(1), mt);
                mt = clean(mt);
                marks.add(Jx.obj("kind", m.getClass().getSimpleName().replace("Marker", "").toLowerCase(), "x", Math.round(pm.pos.x / tilesize), "y", Math.round(pm.pos.y / tilesize),
                    "untrusted_text", mt == null ? null : cap(mt, 120)));
            }
            if(marks.asArray().size > 0) jo.add("markers", marks);
            objs.add(jo);
        }
        return objs;
    }

    /** Strips Mindustry colour tags ([accent], [], [#ff0000]) and icon glyphs from map text; null when nothing is left. */
    static String clean(String s){
        if(s == null) return null;
        s = s.replaceAll("\\[[#a-zA-Z0-9]{0,12}\\]", "").replaceAll("[\\uE000-\\uF8FF]", "").replaceAll("[ \\t]*\\n[ \\t]*", "\n").trim();
        return s.isEmpty() ? null : s;
    }

    static String cap(String s, int n){
        return s.length() > n ? s.substring(0, n) : s;
    }
}
