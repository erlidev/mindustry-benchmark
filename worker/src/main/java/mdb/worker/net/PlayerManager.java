package mdb.worker.net;

import arc.*;
import arc.math.*;
import arc.math.geom.*;
import arc.struct.*;
import arc.util.*;
import mdb.worker.*;
import mdb.worker.actions.*;
import mindustry.core.*;
import mindustry.game.*;
import mindustry.gen.*;
import mindustry.world.blocks.storage.CoreBlock;
import mindustry.world.blocks.storage.CoreBlock.*;
import mindustry.net.*;
import mindustry.net.Administration.*;

import java.io.*;

import static mindustry.Vars.*;

/**
 * Agent slots as real server-side players (spec "Player representation"). A slot is created the way
 * {@code NetServer} admits a joiner (core/NetServer.java:291-318, connectConfirm at :999-1028) with an explicit team,
 * a distinct uuid, and a {@link LoopbackConnection}. {@code Vars.net} is switched to "hosting" (the stub provider opens
 * no socket) so {@code net.server()} is true and the {@code InputHandler} validation branches run.
 */
public class PlayerManager{
    /** One agent slot. */
    public static final class Slot{
        public final int id;
        public final Team team;
        public final String name;
        public final String uuid;
        public final Player player;
        /** World-unit move target set by move_unit; consumed in {@link #beforeTick()}. */
        public final Vec2 moveTarget = new Vec2();
        public boolean moving;
        /** True when the slot took over an existing unit (after a restore) instead of spawning one. */
        public boolean adopted;
        /** Hand transfers waiting for their turn (range, item deposit cooldown); run by {@link Transfers#tick}. */
        public final Queue<Transfers.Transfer> transfers = new Queue<>();
        /** Game tick of the last item deposit by this slot (itemDepositCooldown is enforced in game time). */
        public long lastDepositTick = Long.MIN_VALUE / 2;

        Slot(int id, Team team, String name, String uuid, Player player){
            this.id = id;
            this.team = team;
            this.name = name;
            this.uuid = uuid;
            this.player = player;
        }

        public boolean alive(){
            return player.isAdded() && player.unit() != null && player.unit().isValid();
        }
    }

    private final IntMap<Slot> slots = new IntMap<>();
    private boolean prepared;
    private final Vec2 tmp = new Vec2();

    public Seq<Slot> all(){
        Seq<Slot> out = new Seq<>();
        for(Slot s : slots.values()) out.add(s);
        out.sort((a, b) -> Integer.compare(a.id, b.id));
        return out;
    }

    /** Forget every slot (the world was replaced by load/restore, which removes the player entities). */
    public void reset(){
        slots.clear();
    }

    public Slot get(int id){
        Slot s = slots.get(id);
        if(s != null && !s.player.isAdded()){
            slots.remove(id);
            return null;
        }
        return s;
    }

    public Slot require(int id){
        Slot s = get(id);
        if(s == null) throw RpcException.app("no_player", "no player in slot " + id + "; call add_player(slot, team, name) first");
        return s;
    }

    /** Switch the engine into "hosting" mode and neutralise the anti-spam filters. Idempotent. */
    private void prepareServer(){
        if(!prepared || !net.server()){
            try{
                if(!net.server()) net.host(0);
            }catch(IOException e){
                throw RpcException.app("internal_error", "could not enable stub hosting: " + e.getMessage());
            }
            // Turn budgets replace the built-in anti-spam: agents legitimately act many times per paused turn.
            netServer.admins.actionFilters.clear();
            netServer.admins.chatFilters.clear();
            Administration.Config.antiSpam.set(false);
            // Entity/block snapshots only serve remote clients; the loopback connections ignore them.
            Administration.Config.snapshotInterval.set(Integer.MAX_VALUE);
            Core.settings.put("blocksync", false);
            prepared = true;
        }
        netServer.assigner = (player, players) -> {
            for(Slot s : slots.values()) if(s.player == player) return s.team;
            return state.rules.defaultTeam;
        };
    }

    /** Create the player for a slot, spawn its unit from the best core of the team. Replaces an existing slot. */
    public Slot add(int id, Team team, String name){
        Slot old = slots.get(id);
        if(old != null){
            if(old.player.isAdded()) old.player.remove();
            slots.remove(id);
        }
        if(team.cores().isEmpty()){
            throw RpcException.app("no_core", "team " + team.name + " has no core to spawn a player from");
        }
        prepareServer();
        String uuid = String.format("mdb-slot-%04d", id);
        LoopbackConnection con = new LoopbackConnection("slot-" + id, uuid);
        Player player = Player.create();
        player.con = con;
        con.player = player;
        player.name = name;
        player.locale = "en";
        player.admin = false;
        player.color.set(0xffd37fff);
        player.team(team);
        Slot slot = new Slot(id, team, name, uuid, player);
        slots.put(id, slot);
        player.add();
        // After a snapshot restore the saved player units come back as AI-controlled core units (the save holds no
        // Player entities). Adopt the oldest such unit instead of spawning a second one, so a restored slot keeps its unit.
        Unit orphan = null;
        CoreBuild best = team.core();
        if(best != null){
            for(Unit u : Groups.unit){
                if(u.team == team && !u.isPlayer() && u.type == ((CoreBlock)best.block).unitType && (orphan == null || u.id < orphan.id)) orphan = u;
            }
        }
        if(orphan != null){
            player.unit(orphan);
            player.set(orphan);
            slot.adopted = true;
            return slot;
        }
        // connectConfirm: instantly respawn, even when the game is "paused" between steps.
        player.deathTimer = 60f; // Player.deathDelay
        player.update();
        if(player.unit() == null || !player.unit().isValid()){
            slots.remove(id);
            player.remove();
            throw RpcException.app("spawn_failed", "the core did not spawn a unit for the player");
        }
        return slot;
    }

    /**
     * Called once before every tick: drives move_unit targets. A remote player's unit is not moved by its velocity on the
     * server; {@code NetServer.clientSnapshot} applies the position the client reports (core/NetServer.java:846-875).
     * The slot plays the client: it reports a position one step (the unit's normal speed) closer to the target.
     */
    public void beforeTick(){
        if(slots.isEmpty()) return;
        for(Slot s : slots.values()){
            Transfers.tick(s);
            if(!s.moving) continue;
            Unit u = s.player.unit();
            if(u == null || !u.isValid()){
                s.moving = false;
                continue;
            }
            float dst = u.dst(s.moveTarget);
            float step = Math.min(u.speed(), dst);
            if(step <= 0.001f){
                s.moving = false;
                continue;
            }
            tmp.set(s.moveTarget).sub(u.x, u.y).setLength(step);
            if(u.isFlying()) u.trns(tmp.x, tmp.y);
            else u.move(tmp.x, tmp.y);
            u.vel.set(tmp);
            if(!u.type.omniMovement) u.rotation = Angles.moveToward(u.rotation, tmp.angle(), u.type.rotateSpeed * Time.delta);
            if(dst - step < 0.5f){
                s.moving = false;
                u.vel.setZero();
            }
            // A remote player's unit is interpolated toward the last synced position (wall-clock based). Snapping the
            // interpolator to the new position makes that a no-op, so movement does not depend on real time.
            u.snapInterpolation();
        }
    }

    /** Unit-ids of slot units, for alerts: the player's unit changes on respawn. */
    public boolean isSlotUnit(Unit u){
        for(Slot s : slots.values()) if(s.player.unit() == u) return true;
        return false;
    }
}
