package mdb.worker.actions;

import mindustry.game.*;
import mindustry.world.*;
import mindustry.world.blocks.production.*;

import static mindustry.Vars.*;

/**
 * Explains why {@code Build.validPlaceIgnoreUnits} refuses a placement. The engine returns only a boolean, so this walks
 * the same checks in the same order (world/Build.java:163-277) and reports the first one that fails. The boolean from
 * the engine stays authoritative: if every check here passes but the engine says no, the reason is {@code blocked}.
 */
public final class PlaceCheck{
    private PlaceCheck(){}

    public static final class Result{
        public final String reason, message;

        Result(String reason, String message){
            this.reason = reason;
            this.message = message;
        }
    }

    /** @return null when the placement is valid (ignoring units standing in the way). */
    public static Result diagnose(Block type, Team team, int x, int y, int rotation){
        if(Build.validPlaceIgnoreUnits(type, team, x, y, rotation, true, true)) return null;

        Tile tile = world.tile(x, y);
        if(tile == null){
            return new Result("out_of_bounds", "(" + x + "," + y + ") is outside the map (" + world.width() + "x" + world.height() + ")");
        }
        if(!type.environmentBuildable()){
            return new Result("wrong_environment", type.name + " cannot be built in this environment");
        }
        if(!state.rules.editor){
            if(state.rules.polygonCoreProtection){
                // reported generically below if it is the cause
            }else if(state.teams.anyEnemyCoresWithinBuildRadius(team, x * tilesize + type.offset, y * tilesize + type.offset)){
                return new Result("enemy_core_radius", "too close to an enemy core (build radius " + (int)(state.rules.enemyCoreBuildRadius / tilesize) + " tiles)");
            }
        }
        if(!type.canPlaceOn(tile, team, rotation)){
            if(type instanceof Drill){
                return new Result("no_ore", type.name + " needs ore (or sand/scrap/etc.) under it; none found at (" + x + "," + y + ")");
            }
            return new Result("cannot_place_on", type.name + " cannot be placed on this floor/terrain at (" + x + "," + y + ")");
        }
        if(type.isFloor()){
            return new Result("same_floor", "tile already has this floor");
        }
        if(!type.ignoreBuildDarkness && world.getDarkness(x, y) >= 3){
            return new Result("darkness", "tile is inside solid rock or outside the playable area" + (state.rules.limitMapArea
                ? " (x " + state.rules.limitX + ".." + (state.rules.limitX + state.rules.limitWidth - 1) + ", y " + state.rules.limitY + ".." + (state.rules.limitY + state.rules.limitHeight - 1) + ")"
                : " (map darkness)"));
        }
        if(!type.requiresWater && !Build.contactsShallows(tile.x, tile.y, type) && !type.placeableLiquid){
            return new Result("deep_water", "needs adjacent shallow ground");
        }
        if(type.isOverPlacementLimit(team)){
            return new Result("block_limit", "block limit of " + state.rules.blockLimits.get(type, 0) + " reached for " + type.name);
        }
        int off = -(type.size - 1) / 2;
        for(int dx = 0; dx < type.size; dx++){
            for(int dy = 0; dy < type.size; dy++){
                int wx = dx + off + tile.x, wy = dy + off + tile.y;
                Tile check = world.tile(wx, wy);
                if(check == null){
                    return new Result("out_of_bounds", "footprint of " + type.name + " leaves the map at (" + wx + "," + wy + ")");
                }
                if(check.floor().isDeep() && !type.floating && !type.requiresWater && !type.placeableLiquid){
                    return new Result("deep_water", "(" + wx + "," + wy + ") is deep water");
                }
                if(!state.rules.derelictRepair && check.team() == Team.derelict && check.build != null){
                    return new Result("derelict", "(" + wx + "," + wy + ") holds a derelict " + check.block().name);
                }
                if(type == check.block() && check.build != null && rotation == check.build.rotation && type.rotate){
                    return new Result("already_built", type.name + " with rotation " + rotation + " already exists at (" + wx + "," + wy + ")");
                }
                if(!check.interactable(team)){
                    return new Result("not_yours", "(" + wx + "," + wy + ") belongs to team " + check.team().name);
                }
                if(!check.floor().placeableOn && !type.ignoreBuildDarkness){
                    return new Result("solid_floor", "(" + wx + "," + wy + ") floor " + check.floor().name + " cannot be built on");
                }
                boolean replaceable = type.canReplace(check.block()) || (check.build != null && check.build.canBeReplaced(type)) || (type == check.block() && team != Team.derelict && check.team() == Team.derelict);
                boolean sameConstruct = check.build instanceof mindustry.world.blocks.ConstructBlock.ConstructBuild cb && cb.current == type && check.centerX() == tile.x && check.centerY() == tile.y;
                if(!(replaceable || sameConstruct) || !type.bounds(tile.x, tile.y, arc.util.Tmp.r1).grow(0.01f).contains(check.block().bounds(check.centerX(), check.centerY(), arc.util.Tmp.r2))){
                    String what = check.block() == mindustry.content.Blocks.air ? "terrain" : check.block().name;
                    if(check.block().isStatic()) return new Result("wall", "(" + wx + "," + wy + ") is a wall (" + what + ")");
                    return new Result("occupied", "(" + wx + "," + wy + ") is occupied by " + what + (check.team() != Team.derelict && check.build != null ? " (team " + check.team().name + ")" : ""));
                }
                if(type.requiresWater && check.floor().liquidDrop != mindustry.content.Liquids.water){
                    return new Result("needs_water", type.name + " must be placed on water");
                }
            }
        }
        if(state.rules.placeRangeCheck && Build.getEnemyOverlap(type, team, x, y) != null){
            return new Result("enemy_nearby", "an enemy building is too close (placeRangeCheck)");
        }
        if(state.rules.polygonCoreProtection){
            return new Result("core_protection", "inside another team's core protection area");
        }
        return new Result("blocked", "the engine refuses this placement");
    }
}
