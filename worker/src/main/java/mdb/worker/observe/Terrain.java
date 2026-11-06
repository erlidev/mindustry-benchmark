package mdb.worker.observe;

import arc.math.*;
import arc.math.geom.*;
import arc.struct.*;
import arc.util.serialization.*;
import mdb.worker.*;
import mindustry.ai.*;
import mindustry.game.*;
import mindustry.gen.*;
import mindustry.type.*;
import mindustry.world.*;
import mindustry.world.blocks.storage.*;

import java.util.*;

import static mindustry.Vars.*;

/**
 * Where enemies come from and how the map looks (get_map_info): ground and air spawn points, the ground units' route to the
 * core from the engine's own path costs, travel-time estimates, and a downsampled ASCII overview. Pure reads: nothing here
 * creates flow fields or touches simulation state, so asking never changes an episode.
 */
final class Terrain{
    private Terrain(){}

    private static final int IMPASSABLE = -1;
    /** Full ground routes of the last {@link #approach()} call, drawn on the overview (waypoints alone would cut corners through rock). */
    private static final Seq<Seq<int[]>> lastPaths = new Seq<>();

    // ------------------------------------------------------------------ spawns and routes

    /** Flying units' spawn positions in tiles, same rule as {@code WaveSpawner.eachFlyerSpawn} (ai/WaveSpawner.java:176-199). */
    static Seq<Vec2> airSpawns(){
        Seq<Vec2> out = new Seq<>();
        for(Tile tile : spawner.getSpawns()){
            if(!state.rules.airUseSpawns){
                float angle = Angles.angle(world.width() / 2f, world.height() / 2f, tile.x, tile.y);
                float trns = Math.max(world.width(), world.height()) * Mathf.sqrt2 * tilesize;
                float x = Mathf.clamp(world.width() * tilesize / 2f + Angles.trnsx(angle, trns), 0f, world.width() * tilesize);
                float y = Mathf.clamp(world.height() * tilesize / 2f + Angles.trnsy(angle, trns), 0f, world.height() * tilesize);
                out.add(new Vec2(x / tilesize, y / tilesize));
            }else{
                out.add(new Vec2(tile.x, tile.y));
            }
        }
        if(state.rules.wavesSpawnAtCores && state.rules.attackMode && state.teams.isActive(state.rules.waveTeam)){
            for(Building core : state.rules.waveTeam.data().cores) out.add(new Vec2(core.tileX(), core.tileY()));
        }
        return out;
    }

    /** Unit types in the wave list: ground-walking and flying, in order of first appearance. */
    private static void waveTypes(Seq<UnitType> ground, Seq<UnitType> air){
        for(SpawnGroup g : state.rules.spawns){
            if(g.type == null) continue;
            if(g.type.flying){
                if(!air.contains(g.type)) air.add(g.type);
            }else if(!g.type.naval && !g.type.allowLegStep && !ground.contains(g.type)){
                ground.add(g.type);
            }
        }
    }

    /** Dijkstra from the cores outward with the engine's ground cost (Pathfinder.costGround, 4-neighbour like the flow field); weights are -1 where unreachable. */
    private static int[] weights(Team waveTeam){
        int w = world.width(), h = world.height();
        int[] dist = new int[w * h];
        Arrays.fill(dist, IMPASSABLE);
        PriorityQueue<long[]> pq = new PriorityQueue<>((a, b) -> Long.compare(a[0], b[0]));
        for(Team t : Team.all){
            if(t == waveTeam || t == Team.derelict || !t.active()) continue;
            for(Building c : t.data().cores){
                int p = c.tile.array();
                dist[p] = 0;
                pq.add(new long[]{0, p});
            }
        }
        Pathfinder.PathCost cost = Pathfinder.costTypes.get(Pathfinder.costGround);
        while(!pq.isEmpty()){
            long[] cur = pq.poll();
            int pos = (int)cur[1], d = (int)cur[0];
            if(d > dist[pos]) continue;
            int x = pos % w, y = pos / w;
            for(Point2 dp : Geometry.d4){
                int nx = x + dp.x, ny = y + dp.y;
                if(nx < 0 || ny < 0 || nx >= w || ny >= h) continue;
                int np = nx + ny * w;
                int c = cost.getCost(waveTeam.id, pathfinder.get(nx, ny));
                if(c == IMPASSABLE) continue;
                int nd = d + c;
                if(dist[np] == IMPASSABLE || nd < dist[np]){
                    dist[np] = nd;
                    pq.add(new long[]{nd, np});
                }
            }
        }
        return dist;
    }

    /** Tiles of the greedy descent from {@code from}, as the engine's getTargetTile does (8 neighbours, no corner cutting). Null when no route. */
    private static Seq<int[]> walk(int[] dist, Tile from){
        int w = world.width(), h = world.height();
        int x = from.x, y = from.y;
        if(dist[from.array()] == IMPASSABLE){
            // a spawn inside a solid block (units leave an enemy core from beside it): start from the nearest tile that has a route
            int best = IMPASSABLE, bx = -1, by = -1;
            for(int r = 1; r <= 6 && bx < 0; r++){
                for(int dx = -r; dx <= r; dx++){
                    for(int dy = -r; dy <= r; dy++){
                        int nx = from.x + dx, ny = from.y + dy;
                        if(nx < 0 || ny < 0 || nx >= w || ny >= h || Math.max(Math.abs(dx), Math.abs(dy)) != r) continue;
                        int v = dist[nx + ny * w];
                        if(v != IMPASSABLE && (best == IMPASSABLE || v < best)){
                            best = v;
                            bx = nx;
                            by = ny;
                        }
                    }
                }
            }
            if(bx < 0) return null;
            x = bx;
            y = by;
        }
        Seq<int[]> path = new Seq<>();
        path.add(new int[]{x, y});
        for(int guard = 0; guard < w * h; guard++){
            int cur = dist[x + y * w];
            if(cur == 0) return path;
            int bx = -1, by = -1, best = cur;
            for(Point2 dp : Geometry.d8){
                int nx = x + dp.x, ny = y + dp.y;
                if(nx < 0 || ny < 0 || nx >= w || ny >= h) continue;
                int v = dist[nx + ny * w];
                if(v == IMPASSABLE || v >= best) continue;
                if(dp.x != 0 && dp.y != 0 && (dist[(x + dp.x) + y * w] == IMPASSABLE || dist[x + (y + dp.y) * w] == IMPASSABLE)) continue;
                best = v;
                bx = nx;
                by = ny;
            }
            if(bx < 0) return path;
            x = bx;
            y = by;
            path.add(new int[]{x, y});
        }
        return path;
    }

    private static double length(Seq<int[]> path){
        double len = 0;
        for(int i = 1; i < path.size; i++) len += Mathf.dst(path.get(i - 1)[0], path.get(i - 1)[1], path.get(i)[0], path.get(i)[1]);
        return len;
    }

    /** Ramer-Douglas-Peucker over the path, tolerance grown until at most {@code max} points remain. */
    private static Seq<int[]> simplify(Seq<int[]> path, int max){
        float tol = 2f;
        Seq<int[]> out;
        do{
            boolean[] keep = new boolean[path.size];
            keep[0] = keep[path.size - 1] = true;
            rdp(path, 0, path.size - 1, tol, keep);
            out = new Seq<>();
            for(int i = 0; i < path.size; i++) if(keep[i]) out.add(path.get(i));
            tol *= 1.6f;
        }while(out.size > max);
        return out;
    }

    private static void rdp(Seq<int[]> p, int a, int b, float tol, boolean[] keep){
        if(b <= a + 1) return;
        float worst = -1;
        int wi = -1;
        for(int i = a + 1; i < b; i++){
            float d = Intersector.distanceSegmentPoint(p.get(a)[0], p.get(a)[1], p.get(b)[0], p.get(b)[1], p.get(i)[0], p.get(i)[1]);
            if(d > worst){
                worst = d;
                wi = i;
            }
        }
        if(worst > tol){
            keep[wi] = true;
            rdp(p, a, wi, tol, keep);
            rdp(p, wi, b, tol, keep);
        }
    }

    /** Seconds a unit of this type needs for {@code tiles}: speed is world units per tick (UnitType.speed). */
    private static double eta(UnitType t, double tiles){
        return Math.round(tiles * tilesize / Math.max(t.speed, 0.01f) / 60f * 10) / 10.0;
    }

    /**
     * {@code {ground: [{from, tiles, eta_s, path}], air: {from, tiles, eta_s}, drop_zone_radius}}: empty when the map has no spawns.
     * The ground route is computed on the current terrain and buildings (enemy ground units path around or through walls the same way).
     */
    static Jval approach(){
        Jval o = Jval.newObject();
        lastPaths.clear();
        if(!state.rules.waves && !state.rules.attackMode) return o;
        Team wave = state.rules.waveTeam;
        Seq<UnitType> ground = new Seq<>(), air = new Seq<>();
        waveTypes(ground, air);
        if(spawner.countSpawns() > 0) o.put("drop_zone_radius", Math.round(state.rules.dropZoneRadius / tilesize * 10) / 10.0);

        Seq<Tile> spawns = new Seq<>(spawner.getSpawns());
        if(state.rules.wavesSpawnAtCores && state.rules.attackMode && state.teams.isActive(wave)){
            for(Building c : wave.data().cores) spawns.add(c.tile);
        }
        if(!spawns.isEmpty() && !ground.isEmpty()){
            int[] dist = weights(wave);
            Jval routes = Jval.newArray();
            for(int i = 0; i < Math.min(3, spawns.size); i++){
                Tile s = spawns.get(i);
                Seq<int[]> path = walk(dist, s);
                Jval r = Jx.obj("from", Jx.arr(s.x, s.y));
                if(path == null || path.size < 2){
                    r.put("blocked", true);
                }else{
                    lastPaths.add(path);
                    double len = length(path);
                    r.put("tiles", Math.round(len));
                    Jval eta = Jval.newObject();
                    for(int k = 0; k < Math.min(4, ground.size); k++) eta.put(ground.get(k).name, eta(ground.get(k), len));
                    r.add("eta_s", eta);
                    Jval wp = Jval.newArray();
                    for(int[] pt : simplify(path, 9)) wp.add(Jx.arr(pt[0], pt[1]));
                    r.add("path", wp);
                }
                routes.add(r);
            }
            o.add("ground", routes);
        }
        if(!air.isEmpty()){
            Seq<Vec2> sp = airSpawns();
            CoreBlock.CoreBuild core = state.rules.defaultTeam.core();
            if(!sp.isEmpty() && core != null){
                Jval list = Jval.newArray();
                for(int i = 0; i < Math.min(3, sp.size); i++){
                    Vec2 v = sp.get(i);
                    double d = Mathf.dst(v.x, v.y, core.tileX(), core.tileY());
                    Jval eta = Jval.newObject();
                    for(int k = 0; k < Math.min(4, air.size); k++) eta.put(air.get(k).name, eta(air.get(k), d));
                    list.add(Jx.obj("from", Jx.arr(Math.round(v.x), Math.round(v.y)), "tiles", Math.round(d), "eta_s", eta));
                }
                o.add("air", list);
            }
        }
        return o;
    }

    // ------------------------------------------------------------------ ASCII overview

    private static char oreChar(Item item){
        return switch(item.name){
            case "copper" -> 'c';
            case "lead" -> 'l';
            case "sand" -> 's';
            case "coal" -> 'k';
            case "titanium" -> 't';
            case "scrap" -> 'x';
            case "thorium" -> 'h';
            default -> 'o';
        };
    }

    /**
     * Downsampled map as text rows (top row = highest y), cropped to the playable area when the map limits it, otherwise
     * to the region that holds cores, spawns and the route plus a margin. Each character is one cell of {@code cell} x {@code cell} tiles.
     * Priority per cell: spawn S, own core C, enemy core E, route +, own building b, enemy building e, ore letter, wall #, deep water ~, floor .
     */
    static Jval overview(int cols, Jval approach){
        int W = world.width(), H = world.height();
        int x0 = 0, y0 = 0, x1 = W - 1, y1 = H - 1;
        if(state.rules.limitMapArea){
            x0 = Math.max(0, state.rules.limitX);
            y0 = Math.max(0, state.rules.limitY);
            x1 = Math.min(W - 1, state.rules.limitX + state.rules.limitWidth - 1);
            y1 = Math.min(H - 1, state.rules.limitY + state.rules.limitHeight - 1);
        }
        // widen to spawns, cores and route points so the picture shows where enemies come from
        Seq<int[]> pois = new Seq<>();
        for(Tile s : spawner.getSpawns()) pois.add(new int[]{s.x, s.y});
        for(Team t : Team.all) if(t.active()) for(Building c : t.data().cores) pois.add(new int[]{c.tileX(), c.tileY()});
        for(Seq<int[]> path : lastPaths) for(int[] pt : path) pois.add(pt);
        for(int[] p : pois){
            x0 = Math.min(x0, p[0] - 4);
            y0 = Math.min(y0, p[1] - 4);
            x1 = Math.max(x1, p[0] + 4);
            y1 = Math.max(y1, p[1] + 4);
        }
        x0 = Math.max(0, x0);
        y0 = Math.max(0, y0);
        x1 = Math.min(W - 1, x1);
        y1 = Math.min(H - 1, y1);
        int rw = x1 - x0 + 1, rh = y1 - y0 + 1;
        int cell = Math.max(1, Mathf.ceil(Math.max(rw, rh) / (float)cols));
        int nc = Mathf.ceil(rw / (float)cell), nr = Mathf.ceil(rh / (float)cell);
        char[][] grid = new char[nr][nc];
        for(int cy = 0; cy < nr; cy++){
            for(int cx = 0; cx < nc; cx++){
                int total = 0, walls = 0, deep = 0, own = 0, enemy = 0;
                ObjectIntMap<Item> ores = new ObjectIntMap<>();
                for(int ty = y0 + cy * cell; ty < Math.min(y1 + 1, y0 + (cy + 1) * cell); ty++){
                    for(int tx = x0 + cx * cell; tx < Math.min(x1 + 1, x0 + (cx + 1) * cell); tx++){
                        Tile t = world.tile(tx, ty);
                        if(t == null) continue;
                        total++;
                        if(t.build != null && !t.block().privileged){ // world processors are map logic, not buildings
                            if(t.team() == state.rules.defaultTeam) own++;
                            else if(t.team() != Team.derelict) enemy++;
                        }
                        if(t.solid() && t.build == null) walls++;
                        else if(t.floor().isDeep()) deep++;
                        Item drop = t.overlay() != mindustry.content.Blocks.air ? t.overlay().asFloor().itemDrop : null;
                        if(drop != null && t.block() == mindustry.content.Blocks.air) ores.increment(drop, 0, 1);
                    }
                }
                char ch = '.';
                if(total == 0) ch = ' ';
                else if(walls * 2 > total) ch = '#';
                else{
                    Item top = null;
                    int topN = 0;
                    for(var e : ores) if(e.value > topN){ top = e.key; topN = e.value; }
                    if(top != null && topN * 4 >= total) ch = oreChar(top);
                    else if(deep * 2 > total) ch = '~';
                }
                if(enemy > 0) ch = 'e';
                if(own > 0) ch = 'b';
                grid[cy][cx] = ch;
            }
        }
        // route, cores and spawns on top
        for(Seq<int[]> path : lastPaths) for(int[] pt : path) mark(grid, x0, y0, cell, pt[0], pt[1], '+', false);
        for(Team t : Team.all){
            if(!t.active() || t == Team.derelict) continue;
            for(Building c : t.data().cores) mark(grid, x0, y0, cell, c.tileX(), c.tileY(), t == state.rules.defaultTeam ? 'C' : 'E', true);
        }
        for(Tile s : spawner.getSpawns()) mark(grid, x0, y0, cell, s.x, s.y, 'S', true);

        Jval rows = Jval.newArray();
        for(int cy = nr - 1; cy >= 0; cy--) rows.add(new String(grid[cy]).replaceAll("\\s+$", ""));
        return Jx.obj("rows", rows, "cell", cell, "x0", x0, "y0", y0, "w", rw, "h", rh,
            "legend", "S spawn, C your core, E enemy core, + enemy ground route, b your building, e enemy building, # rock, ~ deep water, . floor, ores: c copper l lead s sand k coal t titanium x scrap h thorium. Row 1 is the top (highest y); one char = " + cell + "x" + cell + " tiles; column i of a row = x0 + i*cell.");
    }

    private static void mark(char[][] grid, int x0, int y0, int cell, int tx, int ty, char ch, boolean force){
        int cx = (tx - x0) / cell, cy = (ty - y0) / cell;
        if(cy < 0 || cy >= grid.length || cx < 0 || cx >= grid[0].length) return;
        char cur = grid[cy][cx];
        if(force || cur == '.' || cur == '#' || cur == '~' || cur == ' ' || Character.isLowerCase(cur) && cur != 'b' && cur != 'e') grid[cy][cx] = ch;
    }
}
