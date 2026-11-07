package mdb.worker;

import arc.*;
import arc.struct.*;
import arc.util.serialization.*;
import mindustry.ai.types.*;
import mindustry.entities.units.*;
import mindustry.game.*;
import mindustry.game.EventType.*;
import mindustry.gen.*;
import mindustry.world.*;
import mindustry.world.blocks.ConstructBlock.*;
import mindustry.world.blocks.storage.CoreBlock;
import mindustry.world.blocks.storage.CoreBlock.*;

import static mindustry.Vars.*;

/**
 * Collects game events while {@code step} runs and renders them as a compact, aggregated list (spec "Timing model":
 * type, tick, position, entity). Listeners are installed once per JVM and only record while a step is active.
 *
 * <p>Aggregation: destroyed buildings group by block, lost units by type, damaged buildings by building (worst hp
 * fraction wins, capped at 10), cores individually, build completions by block. Everything else is one entry per
 * occurrence. The total list is capped; the number dropped is reported.
 */
public final class EventLog{
    private EventLog(){}

    public static final int MAX_EVENTS = 40, MAX_DAMAGED = 10;

    private static boolean installed, active;
    private static Team team = Team.sharded;

    // per-step aggregates
    private static final OrderedMap<String, Jval> destroyed = new OrderedMap<>();
    private static final OrderedMap<String, Jval> lostUnits = new OrderedMap<>();
    private static final IntMap<Jval> damaged = new IntMap<>();
    private static final OrderedMap<String, Jval> coreHits = new OrderedMap<>();
    private static final ObjectIntMap<String> built = new ObjectIntMap<>(), removed = new ObjectIntMap<>();
    private static final Seq<Jval> singles = new Seq<>();
    private static int kills;
    private static long firstBuiltTick = -1;

    // per-tick flags read by StepConditions
    public static int destroyedThisTick, unitsLostThisTick, wavesThisTick, damagedThisTick;
    public static boolean coreDestroyedThisTick;
    /** hp fraction of the most damaged building hit this tick (1 when none). */
    public static float worstDamagedFraction = 1f;
    public static Team winner;
    /** Winner of the last game over (persists across steps; cleared when the world is replaced). */
    public static Team lastWinner;
    public static boolean gameOverSeen;

    private static final IntFloatMap coreHealth = new IntFloatMap();

    public static void install(){
        if(installed) return;
        installed = true;
        Events.on(BlockDestroyEvent.class, e -> {
            if(!active || e.tile == null || e.tile.build == null) return;
            Building b = e.tile.build;
            String block = b.block.name;
            if(b.block instanceof CoreBlock && b.team != team){
                singles.add(Jx.obj("type", "enemy_core_destroyed", "tick", (long)state.tick, "x", b.tileX(), "y", b.tileY(), "team", b.team.name));
                return;
            }
            if(b.team != team) return;
            destroyedThisTick++;
            if(b.block instanceof CoreBlock){
                coreDestroyedThisTick = true;
                singles.add(Jx.obj("type", "core_destroyed", "tick", (long)state.tick, "x", b.tileX(), "y", b.tileY()));
                return;
            }
            Jval agg = destroyed.get(block);
            if(agg == null){
                agg = Jx.obj("type", "building_destroyed", "tick", (long)state.tick, "block", block, "n", 0, "x", b.tileX(), "y", b.tileY());
                destroyed.put(block, agg);
            }
            agg.put("n", agg.getInt("n", 0) + 1);
            agg.put("last_tick", (long)state.tick);
            Jval at = agg.get("at");
            if(at == null) agg.add("at", at = Jval.newArray());
            if(at.asArray().size < 5) at.add(Jx.arr(b.tileX(), b.tileY()));
        });
        Events.on(UnitDestroyEvent.class, e -> {
            if(!active || e.unit == null) return;
            Unit u = e.unit;
            if(u.team == team){
                unitsLostThisTick++;
                String key = u.type.name;
                Jval agg = lostUnits.get(key);
                if(agg == null){
                    agg = Jx.obj("type", "unit_lost", "tick", (long)state.tick, "unit", key, "n", 0, "x", u.tileX(), "y", u.tileY());
                    lostUnits.put(key, agg);
                }
                agg.put("n", agg.getInt("n", 0) + 1);
                agg.put("last_tick", (long)state.tick);
                if(u.isPlayer() && agg.getInt("n", 0) == 1) agg.put("player", true);
            }else if(u.team == state.rules.waveTeam || state.rules.defaultTeam == team && u.team != Team.derelict){
                kills++;
            }
        });
        Events.on(WaveEvent.class, e -> {
            if(!active) return;
            wavesThisTick++;
            singles.add(Jx.obj("type", "wave_spawned", "tick", (long)state.tick, "wave", state.wave, "enemies", state.enemies));
        });
        Events.on(GameOverEvent.class, e -> {
            lastWinner = e.winner;
            if(!active) return;
            gameOverSeen = true;
            winner = e.winner;
        });
        Events.on(BuildDamageEvent.class, e -> {
            if(!active || e.build == null || e.build.team != team) return;
            Building b = e.build;
            damagedThisTick++;
            int pos = b.pos();
            Jval agg = damaged.get(pos);
            if(agg == null){
                if(damaged.size >= 100) return;
                agg = Jx.obj("type", "building_damaged", "tick", (long)state.tick, "block", b.block.name, "x", b.tileX(), "y", b.tileY(), "hits", 0);
                damaged.put(pos, agg);
            }
            agg.put("hits", agg.getInt("hits", 0) + 1);
            agg.put("last_tick", (long)state.tick);
        });
        Events.on(BlockBuildEndEvent.class, e -> {
            if(!active || e.team != team || e.tile == null) return;
            String name = e.breaking ? (e.tile.block() == null ? "?" : e.tile.block().name) : e.tile.block().name;
            if(e.breaking) removed.increment(name, 0, 1);
            else built.increment(name, 0, 1);
        });
    }

    public static void start(Team watched){
        install();
        team = watched;
        active = true;
        destroyed.clear();
        lostUnits.clear();
        damaged.clear();
        coreHits.clear();
        built.clear();
        removed.clear();
        singles.clear();
        kills = 0;
        rejectedPlans.clear();
        gameOverSeen = false;
        winner = null;
        coreHealth.clear();
        for(CoreBuild c : watched.cores()) coreHealth.put(c.pos(), c.health);
        resetTick();
    }

    public static void resetTick(){
        destroyedThisTick = unitsLostThisTick = wavesThisTick = damagedThisTick = 0;
        coreDestroyedThisTick = false;
        worstDamagedFraction = 1f;
    }

    /** Polls what events cannot tell us: core health changes and the worst hp fraction among hit buildings. */
    public static int coreDamagedThisTick;

    public static void afterTick(){
        coreDamagedThisTick = 0;
        for(CoreBuild c : team.cores()){
            float prev = coreHealth.get(c.pos(), c.health);
            if(c.health < prev - 0.001f){
                coreDamagedThisTick++;
                String key = c.tileX() + "," + c.tileY();
                Jval agg = coreHits.get(key);
                if(agg == null){
                    agg = Jx.obj("type", "core_damaged", "tick", (long)state.tick, "x", c.tileX(), "y", c.tileY(), "lost", 0.0);
                    coreHits.put(key, agg);
                }
                agg.put("lost", Jx.r2(agg.getDouble("lost", 0) + (prev - c.health)));
                agg.put("last_tick", (long)state.tick);
                agg.put("hp", Jx.r2(c.health / c.maxHealth));
            }
            coreHealth.put(c.pos(), c.health);
        }
        watchLogicBuilders();
        worstDamagedFraction = 1f;
        if(damagedThisTick > 0){
            for(var en : damaged){
                Building b = world.build(en.key);
                if(b == null || b.team != team) continue;
                float f = b.health / b.maxHealth;
                worstDamagedFraction = Math.min(worstDamagedFraction, f);
            }
        }
    }

    // ---- ucontrol build outcomes: the engine drops a rejected plan silently (BuilderComp.updateBuildLogic removes it from the
    // queue within the tick the processor added it). After every tick the plan of each logic-controlled builder that got a command
    // this tick is checked: absent from the queue while the tile holds neither the block nor its construction site = rejected.
    private static final ObjectIntMap<String> rejectedPlans = new ObjectIntMap<>();

    private static void watchLogicBuilders(){
        Groups.unit.each(u -> {
            if(u.team != team || !(u.controller() instanceof LogicAI ai) || u.type.buildSpeed <= 0f) return;
            BuildPlan p = ai.plan;
            if(p.block == null || p.breaking || ai.controlTimer < LogicAI.logicControlTimeout - 1.5f) return;
            if(u.plans.contains(p, true)) return; //still queued (out of range, waiting for items)
            judgePlan(p);
        });
    }

    private static void judgePlan(BuildPlan p){
        Tile t = world.tile(p.x, p.y);
        if(t == null) return;
        if(t.block() == p.block) return; //finished
        if(t.build instanceof ConstructBuild cb && cb.current == p.block) return; //under construction
        String why;
        if(state.rules.isBanned(p.block)) why = "banned";
        else if(!p.block.unlockedNowHost()) why = "not_unlocked";
        else if(!Build.validPlaceIgnoreUnits(p.block, team, p.x, p.y, p.rotation, true, true)) why = "invalid_placement";
        else return; //dropped for another reason (a unit in the way): not a rejection
        String key = p.block.name + "@" + p.x + "," + p.y + ":" + why;
        int n = rejectedPlans.get(key, 0);
        rejectedPlans.put(key, n + 1);
        if(n == 0){
            singles.add(Jx.obj("type", "ucontrol_build_rejected", "tick", (long)state.tick, "block", p.block.name, "x", p.x, "y", p.y, "reason", why));
        }
    }

    /** Add a one-off event (condition-driven events such as enemy_near). */
    public static void add(Jval event){
        singles.add(event);
    }

    public static boolean has(String type){
        for(Jval s : singles) if(type.equals(s.getString("type", ""))) return true;
        return false;
    }

    public static int kills(){
        return kills;
    }

    public static void stop(){
        active = false;
    }

    /** Render the aggregated events, oldest first, capped. */
    public static void flush(Seq<Jval> out, int[] dropped){
        Seq<Jval> all = new Seq<>();
        for(Jval v : destroyed.values()) all.add(v);
        for(Jval v : lostUnits.values()) all.add(v);
        for(Jval v : coreHits.values()) all.add(v);
        // damaged buildings: only those still alive, worst first
        Seq<Jval> dmg = new Seq<>();
        for(var en : damaged){
            Building b = world.build(en.key);
            if(b == null || b.team != team) continue;
            Jval agg = en.value;
            agg.put("hp", Jx.r2(b.health / b.maxHealth));
            dmg.add(agg);
        }
        dmg.sort((a, b) -> Double.compare(a.getDouble("hp", 1), b.getDouble("hp", 1)));
        int more = Math.max(0, dmg.size - MAX_DAMAGED);
        if(dmg.size > MAX_DAMAGED) dmg.truncate(MAX_DAMAGED);
        all.addAll(dmg);
        if(more > 0) dropped[0] += more;
        for(Jval s : singles) all.add(s);
        if(!built.isEmpty()){
            Jval b = Jval.newObject();
            for(var e : built) b.put(e.key, e.value);
            all.add(Jx.obj("type", "built", "tick", (long)state.tick, "blocks", b));
        }
        if(!removed.isEmpty()){
            Jval b = Jval.newObject();
            for(var e : removed) b.put(e.key, e.value);
            all.add(Jx.obj("type", "deconstructed", "tick", (long)state.tick, "blocks", b));
        }
        all.sort((a, b) -> Long.compare(a.getLong("tick", 0), b.getLong("tick", 0)));
        for(Jval e : all){
            if(out.size >= MAX_EVENTS){
                dropped[0]++;
                continue;
            }
            out.add(e);
        }
    }
}
