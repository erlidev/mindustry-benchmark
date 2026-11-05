package mdb.worker;

import arc.struct.*;
import mindustry.*;
import mindustry.entities.*;
import mindustry.game.*;
import mindustry.game.Teams.*;
import mindustry.gen.*;
import mindustry.type.*;
import mindustry.world.*;
import mindustry.world.modules.*;

import static mindustry.Vars.*;

/**
 * Deterministic digest of the live world: globals (tick, wave, wave countdown, game-over), every tile in index order
 * (floor, overlay, block, team, rotation, and for each building origin its health, rotation, items, liquids, power
 * status), team item totals, units sorted by id, and bullets sorted by id. Floats are hashed by bit pattern, so any
 * divergence, however small, changes the hash. The per-section digests in {@link Result#parts} help locate a divergence.
 */
public final class StateHash{
    private StateHash(){}

    public static final class Result{
        public String total;
        public final OrderedMap<String, String> parts = new OrderedMap<>();
    }

    public static Result compute(){
        Result r = new Result();
        Hasher total = new Hasher();

        Hasher g = new Hasher();
        g.f64(state.tick).i32(state.wave).f32(state.wavetime).bool(state.gameOver).i64(state.updateId);
        g.i32(state.enemies).str(state.map == null ? "" : state.map.name());
        part(r, total, "globals", g);

        Hasher t = new Hasher();
        if(world != null && world.tiles != null){
            int w = world.width(), hgt = world.height();
            t.i32(w).i32(hgt);
            for(int i = 0; i < w * hgt; i++){
                Tile tile = world.tiles.geti(i);
                t.i32(tile.floorID()).i32(tile.overlayID()).i32(tile.blockID()).i8(tile.getTeamID()).i8(tile.build == null ? 0 : 1);
                Building b = tile.build;
                if(b != null && b.tile == tile){
                    t.f32(b.health).i8(b.rotation).bool(b.enabled);
                    items(t, b.items);
                    if(b.liquids != null){
                        for(Liquid l : content.liquids()) t.f32(b.liquids.get(l));
                    }
                    if(b.power != null) t.f32(b.power.status);
                }
            }
        }
        part(r, total, "tiles", t);

        Hasher te = new Hasher();
        for(TeamData td : sortedTeams()){
            te.i32(td.team.id).i32(td.cores.size).i32(td.buildings.size);
            items(te, td.team.items());
        }
        part(r, total, "teams", te);

        Hasher u = new Hasher();
        Seq<Unit> units = Groups.unit.copy(new Seq<>());
        units.sort((a, b) -> Integer.compare(a.id, b.id));
        u.i32(units.size);
        for(Unit unit : units){
            u.i32(unit.id).i32(unit.type.id).i32(unit.team.id).f32(unit.x).f32(unit.y).f32(unit.rotation).f32(unit.health).f32(unit.shield);
            u.f32(unit.elevation).f32(unit.vel.x).f32(unit.vel.y);
            u.i32(unit.stack.item == null ? -1 : unit.stack.item.id).i32(unit.stack.amount);
        }
        part(r, total, "units", u);

        Hasher bu = new Hasher();
        Seq<Bullet> bullets = Groups.bullet.copy(new Seq<>());
        bullets.sort((a, b) -> Integer.compare(a.id, b.id));
        bu.i32(bullets.size);
        for(Bullet b : bullets){
            bu.i32(b.id).i32(b.type.id).i32(b.team.id).f32(b.x).f32(b.y).f32(b.rotation()).f32(b.time);
        }
        part(r, total, "bullets", bu);

        r.total = total.hex();
        return r;
    }

    private static Seq<TeamData> sortedTeams(){
        Seq<TeamData> teams = new Seq<>(state.teams.getActive());
        teams.sort((a, b) -> Integer.compare(a.team.id, b.team.id));
        return teams;
    }

    private static void items(Hasher h, ItemModule m){
        if(m == null){ h.i8(0); return; }
        h.i8(1);
        for(Item item : content.items()) h.i32(m.get(item));
    }

    private static void part(Result r, Hasher total, String name, Hasher part){
        String hex = part.hex();
        r.parts.put(name, hex);
        total.str(name).str(hex);
    }
}
