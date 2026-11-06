package mdb.worker;

import arc.struct.*;
import arc.util.serialization.*;
import mdb.worker.actions.*;
import mdb.worker.net.*;
import mdb.worker.net.PlayerManager.*;
import mindustry.game.*;
import mindustry.gen.*;
import mindustry.logic.*;
import mindustry.world.blocks.logic.LogicBlock.*;

import static mindustry.Vars.*;

/**
 * Gameplay RPC: players, actions, mlog. Observation queries are registered by {@code mdb.worker.observe.QueryMethods}.
 * Holds the per-JVM gameplay state (slots, message log).
 */
public final class GameplayMethods{
    private GameplayMethods(){}

    public static final PlayerManager players = new PlayerManager();
    public static final MessageLog messages = new MessageLog();
    public static final Actions actions = new Actions(players, messages);

    /** Called whenever the world is replaced (load / restore): slots refer to removed entities. */
    public static void worldReplaced(){
        players.reset();
        messages.clear();
        EventLog.lastWinner = null;
    }

    public static void register(Rpc rpc, Engine engine){
        engine.beforeTick = players::beforeTick;
        EventLog.install();
        mdb.worker.observe.QueryMethods.register(rpc, engine);

        rpc.register("add_player", p -> {
            engine.requireGame();
            int slot = (int)p.integer("slot", 0);
            Team team = teamParam(p, "team", state.rules.defaultTeam);
            String name = p.str("name", "agent" + slot);
            Slot s = players.add(slot, team, name);
            return slotJson(s);
        });

        rpc.register("players", p -> {
            engine.requireGame();
            Jval a = Jval.newArray();
            for(Slot s : players.all()) a.add(slotJson(s));
            return Jx.obj("players", a);
        });

        // Hand transfers run during the advance (Transfers); the service keeps a wait going until the queue is empty or clears it.
        rpc.register("transfers_pending", p -> {
            engine.requireGame();
            return Jx.obj("n", Transfers.pending(players.require((int)p.integer("slot", 0))));
        });
        rpc.register("transfers_clear", p -> {
            engine.requireGame();
            return Jx.obj("n", Transfers.clear(players.require((int)p.integer("slot", 0)), p.str("why", "the wait ended first")));
        });

        rpc.register("validate_actions", p -> runActions(engine, p, false));
        rpc.register("apply_actions", p -> runActions(engine, p, true));

        if(Boolean.getBoolean("mdb.debug.rpc")){
            // TEST-ONLY (same switch as DebugMethods): kill a slot's unit to exercise respawn.
            rpc.register("debug_kill_player", p -> {
                engine.requireGame();
                Slot s = players.require((int)p.integer("slot", 0));
                if(s.player.unit() != null) s.player.unit().kill();
                return Jx.obj("killed", true);
            });
        }

        rpc.register("validate_mlog", p -> {
            String code = p.requireStr("code");
            return Mlog.validate(code, new Seq<>()).toJson(p.bool("canonical", true));
        });

        rpc.register("read_processor", p -> {
            engine.requireGame();
            int x = (int)p.integer("x", Integer.MIN_VALUE), y = (int)p.integer("y", Integer.MIN_VALUE);
            if(x == Integer.MIN_VALUE || y == Integer.MIN_VALUE) throw RpcException.invalidParams("missing x and y");
            Building b = world.build(x, y);
            if(b == null) throw RpcException.app("no_building", "no building at (" + x + "," + y + ")");
            if(!(b instanceof LogicBuild lb)) throw RpcException.app("not_a_processor", b.block.name + " at (" + x + "," + y + ") is not a processor");
            return Mlog.read(lb);
        });
    }

    static Team teamParam(Params p, String key, Team def){
        String t = p.str(key, null);
        if(t == null) return def;
        try{
            return Names.team(t);
        }catch(ActionError e){
            throw RpcException.invalidParams(e.getMessage());
        }
    }

    static Jval slotJson(Slot s){
        Unit u = s.player.unit();
        return Jx.obj("slot", s.id, "team", s.team.name, "name", s.name, "uuid", s.uuid,
            "unit", u == null ? null : u.type.name, "unit_id", u == null ? null : u.id,
            "x", u == null ? null : (double)u.tileX(), "y", u == null ? null : (double)u.tileY());
    }

    private static Jval runActions(Engine engine, Params p, boolean apply){
        engine.requireGame();
        int slot = (int)p.integer("slot", 0);
        Slot s = players.require(slot);
        Jval actionsJ = p.raw("actions");
        if(actionsJ == null) throw RpcException.invalidParams("missing 'actions' (array of action objects)");
        if(actionsJ.isArray() && actionsJ.asArray().size > 1000) throw RpcException.invalidParams("at most 1000 actions per call");
        return actions.run(s, actionsJ, p.object("opts"), apply);
    }
}
