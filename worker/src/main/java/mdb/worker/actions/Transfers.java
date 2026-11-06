package mdb.worker.actions;

import arc.math.*;
import arc.util.*;
import arc.util.serialization.*;
import mdb.worker.*;
import mdb.worker.net.PlayerManager.*;
import mindustry.gen.*;
import mindustry.input.*;
import mindustry.net.*;
import mindustry.type.*;
import mindustry.world.*;

import static mindustry.Vars.*;

/**
 * Hand item transfers (transfer_items) at the pace a person has them (human parity, AGENTS.md).
 *
 * <p>A person pays real time for each transfer: the unit has to be within {@code itemTransferRange}
 * (InputHandler.java:507,523), carries one stack of one item up to its capacity, and deposits are limited by
 * {@code rules.itemDepositCooldown} (InputHandler.java:2307-2324; the block's own {@code depositCooldown} overrides it).
 * Paused turns would apply a whole batch at one tick, so applied transfers are queued per slot and executed here, at most
 * one per tick, while the game advances: a deposit waits until the cooldown since the previous deposit has passed, and any
 * transfer waits (up to {@link #RANGE_TIMEOUT} ticks) for the unit to arrive within range. The service keeps the wait going until the queue
 * is empty (or clears it), so no queue state survives a turn.
 */
public final class Transfers{
    private Transfers(){}

    /** Ticks a transfer waits for the unit to come within range before it is dropped. */
    public static final int RANGE_TIMEOUT = 600;

    public static final class Transfer{
        public final boolean give;
        public final int x, y, amount;
        public final Item item;
        int waited;

        public Transfer(boolean give, int x, int y, Item item, int amount){
            this.give = give;
            this.x = x;
            this.y = y;
            this.item = item;
            this.amount = amount;
        }
    }

    /** Game ticks that must pass between two deposits when the second goes into {@code b}. */
    public static int cooldownTicks(Building b){
        float seconds = b != null && b.block.depositCooldown >= 0 ? b.block.depositCooldown : state.rules.itemDepositCooldown;
        return Math.max(0, Mathf.ceil(seconds * 60f - 1e-3f));
    }

    public static int pending(Slot s){
        return s.transfers.size;
    }

    /** Drops the queue; returns how many transfers were dropped. */
    public static int clear(Slot s, String why){
        int n = s.transfers.size;
        while(s.transfers.size > 0){
            Transfer t = s.transfers.removeFirst();
            fail(s, t, "interrupted", why);
        }
        return n;
    }

    private static void fail(Slot s, Transfer t, String code, String msg){
        EventLog.add(Jx.obj("type", "transfer_failed", "tick", (long)state.tick, "mode", t.give ? "give" : "take", "x", t.x, "y", t.y,
            "item", t.give ? null : t.item.name, "code", code, "msg", msg));
    }

    /** Runs before every tick: executes at most one due transfer of the slot. */
    public static void tick(Slot s){
        if(s.transfers.size == 0) return;
        Transfer t = s.transfers.first();
        Unit u = s.player.unit();
        if(u == null || !u.isValid()){
            s.transfers.removeFirst();
            fail(s, t, "unit_dead", "the builder unit died");
            return;
        }
        Building b = world.build(t.x, t.y);
        if(b == null || b.team != s.team){
            s.transfers.removeFirst();
            fail(s, t, "no_building", "no building of yours at (" + t.x + "," + t.y + ")");
            return;
        }
        if(u.dst(b) > itemTransferRange){
            if(++t.waited > RANGE_TIMEOUT){
                s.transfers.removeFirst();
                fail(s, t, "out_of_range", "the unit never came within " + (int)(itemTransferRange / tilesize) + " tiles of the " + b.block.name
                    + " (move_unit nearer, then transfer)");
            }
            return;
        }
        t.waited = 0;
        Player pl = s.player;
        try{
            if(t.give){
                if(state.tick - s.lastDepositTick < cooldownTicks(b)) return; // wait out itemDepositCooldown
                if(u.stack.amount <= 0){
                    s.transfers.removeFirst();
                    fail(s, t, "invalid_transfer", "the unit carries nothing");
                    return;
                }
                if(!b.allowDeposit() || b.items == null){
                    s.transfers.removeFirst();
                    fail(s, t, "invalid_transfer", b.block.name + " does not accept deposits");
                    return;
                }
                Item item = u.item();
                int accepted = b.acceptStack(item, u.stack.amount, u);
                if(accepted <= 0){
                    s.transfers.removeFirst();
                    fail(s, t, "invalid_transfer", b.block.name + " does not accept " + item.name + " right now (full?)");
                    return;
                }
                pl.itemDepositRate = new Ratekeeper(); // the stock limiter is wall-clock based; the game-time cooldown is enforced above
                InputHandler.transferInventory(pl, b);
                s.lastDepositTick = (long)state.tick;
                s.transfers.removeFirst();
                EventLog.add(Jx.obj("type", "transfer", "tick", (long)state.tick, "mode", "give", "item", item.name, "n", accepted, "x", t.x, "y", t.y));
            }else{
                if(b.items == null || !b.items.has(t.item)){
                    s.transfers.removeFirst();
                    fail(s, t, "invalid_transfer", b.block.name + " has no " + t.item.name);
                    return;
                }
                int fit = u.maxAccepted(t.item);
                if(fit <= 0){
                    s.transfers.removeFirst();
                    fail(s, t, "unit_full", "the unit already carries " + (u.stack.amount > 0 ? u.stack.amount + " " + u.item().name : "something else"));
                    return;
                }
                int moved = Math.min(Math.min(fit, t.amount), b.items.get(t.item));
                InputHandler.requestItem(pl, b, t.item, t.amount);
                s.transfers.removeFirst();
                EventLog.add(Jx.obj("type", "transfer", "tick", (long)state.tick, "mode", "take", "item", t.item.name, "n", moved, "x", t.x, "y", t.y));
            }
        }catch(ValidateException e){
            s.transfers.removeFirst();
            fail(s, t, "not_permitted", e.getMessage());
        }
    }
}
