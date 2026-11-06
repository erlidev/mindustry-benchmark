package mdb.worker.render;

import arc.struct.*;
import mdb.worker.*;
import mdb.worker.actions.*;
import mindustry.ai.*;
import mindustry.content.*;
import mindustry.game.*;
import mindustry.gen.*;
import mindustry.type.*;
import mindustry.world.*;
import mindustry.world.blocks.storage.*;

import java.util.*;

import static mindustry.Vars.*;

/**
 * Turns highlight specs into marker layers. A spec is a block name (every such building in view), a unit name, an item (its
 * ore tiles), "x,y" (a tile), or a keyword: enemies, units, enemy_units, own_units, buildings, enemy_buildings, own_buildings,
 * cores, damaged, spawns, path, plans.
 */
final class Highlights{
    private Highlights(){}

    static final String[] KEYWORDS = {"enemies", "units", "enemy_units", "own_units", "buildings", "enemy_buildings", "own_buildings", "cores", "damaged", "spawns", "path", "plans"};

    /** A build plan to show (also a highlight target for "plans"). */
    static final class PlanInfo{
        Block block;
        int x, y, rotation;
        boolean breaking, pending;
    }

    static final class Ctx{
        int x0, y0, w, h;
        Team viewer;
        List<PlanInfo> plans = new ArrayList<>();
        final List<String> notes = new ArrayList<>();

        boolean inView(float tx, float ty, float pad){
            return tx >= x0 - 0.5f - pad && tx <= x0 + w - 0.5f + pad && ty >= y0 - 0.5f - pad && ty <= y0 + h - 0.5f + pad;
        }
    }

    static boolean hostile(Ctx c, Team t){
        return t != c.viewer && t != Team.derelict;
    }

    /** Resolves one spec; returns null (and adds a note) when it is not understood. */
    static Annotate.Layer resolve(String raw, Ctx c){
        String spec = raw.trim();
        String key = spec.toLowerCase(Locale.ROOT).replace(' ', '_').replace('-', '_');
        Annotate.Layer l = new Annotate.Layer();
        l.label = spec;
        switch(key){
            case "enemies" -> {
                buildings(c, l, b -> hostile(c, b.team));
                units(c, l, u -> hostile(c, u.team));
            }
            case "units" -> units(c, l, u -> true);
            case "enemy_units" -> units(c, l, u -> hostile(c, u.team));
            case "own_units" -> units(c, l, u -> u.team == c.viewer);
            case "buildings" -> buildings(c, l, b -> true);
            case "enemy_buildings" -> buildings(c, l, b -> hostile(c, b.team));
            case "own_buildings" -> buildings(c, l, b -> b.team == c.viewer);
            case "cores" -> buildings(c, l, b -> b instanceof CoreBlock.CoreBuild);
            case "damaged" -> buildings(c, l, b -> b.health < b.maxHealth - 0.5f);
            case "spawns" -> spawns(c, l);
            case "path" -> paths(c, l);
            case "plans" -> {
                l.label = "plans";
                for(PlanInfo p : c.plans){
                    float s = p.block.size * tilesize;
                    float off = p.block.offset;
                    l.markers.add(Annotate.Marker.rect(p.x * tilesize + off, p.y * tilesize + off, s, s));
                }
            }
            default -> {
                int[] pt = point(spec);
                if(pt != null){
                    l.label = "tile " + pt[0] + "," + pt[1];
                    l.markers.add(Annotate.Marker.cross(pt[0] * tilesize, pt[1] * tilesize));
                    return l;
                }
                // an exact item name means its ore ("copper", not the "ore-copper" block whose English name is also "Copper")
                Item exact = content.item(key.startsWith("ore:") ? key.substring(4).replace('_', '-') : key.replace('_', '-'));
                if(exact != null){
                    l.label = exact.name + " ore";
                    ore(c, l, exact);
                    return l;
                }
                Block block = lookup(() -> Names.block(spec));
                if(block != null){
                    l.label = block.name;
                    buildings(c, l, b -> b.block == block);
                    return l;
                }
                UnitType type = lookup(() -> Names.unit(spec));
                if(type != null){
                    l.label = type.name;
                    units(c, l, u -> u.type == type);
                    return l;
                }
                String ore = key.startsWith("ore:") ? spec.substring(4) : spec;
                Item item = lookup(() -> Names.item(ore));
                if(item != null){
                    l.label = item.name + " ore";
                    ore(c, l, item);
                    return l;
                }
                String why = "";
                try{
                    Names.block(spec);
                }catch(ActionError e){
                    why = " (" + e.getMessage() + ")";
                }
                c.notes.add("unknown highlight '" + raw + "'" + why + "; use a block, unit or item name, \"x,y\", or one of " + String.join(", ", KEYWORDS));
                return null;
            }
        }
        return l;
    }

    private interface Supplier<T>{ T get() throws ActionError; }

    private static <T> T lookup(Supplier<T> s){
        try{
            return s.get();
        }catch(ActionError e){
            return null;
        }
    }

    private static int[] point(String s){
        String[] p = s.split("[,\\s]+");
        if(p.length != 2) return null;
        try{
            return new int[]{Integer.parseInt(p[0].replaceAll("[()\\[\\]]", "")), Integer.parseInt(p[1].replaceAll("[()\\[\\]]", ""))};
        }catch(NumberFormatException e){
            return null;
        }
    }

    private static void buildings(Ctx c, Annotate.Layer l, arc.func.Boolf<Building> pred){
        IntSet seen = new IntSet();
        int pad = 9;
        for(int x = Math.max(0, c.x0 - pad); x < Math.min(world.width(), c.x0 + c.w + pad); x++){
            for(int y = Math.max(0, c.y0 - pad); y < Math.min(world.height(), c.y0 + c.h + pad); y++){
                Building b = world.rawTile(x, y).build;
                if(b == null || b.tile != world.rawTile(x, y) || !seen.add(b.id) || !pred.get(b)) continue;
                float half = b.block.size / 2f - 0.5f;
                if(!c.inView(b.tileX() + b.block.offset / tilesize, b.tileY() + b.block.offset / tilesize, half)) continue;
                l.markers.add(Annotate.Marker.rect(b.x, b.y, b.block.size * tilesize, b.block.size * tilesize));
            }
        }
    }

    private static void units(Ctx c, Annotate.Layer l, arc.func.Boolf<Unit> pred){
        for(Unit u : Groups.unit){
            if(!u.isValid() || !pred.get(u)) continue;
            if(!c.inView(u.x / tilesize, u.y / tilesize, 0.5f)) continue;
            l.markers.add(Annotate.Marker.ring(u.x, u.y, Math.max(u.hitSize / 2f, 5f)));
        }
    }

    private static void ore(Ctx c, Annotate.Layer l, Item item){
        for(int x = Math.max(0, c.x0); x < Math.min(world.width(), c.x0 + c.w); x++){
            for(int y = Math.max(0, c.y0); y < Math.min(world.height(), c.y0 + c.h); y++){
                Tile t = world.rawTile(x, y);
                if((t.build == null && t.drop() == item) || t.wallDrop() == item) l.markers.add(Annotate.Marker.tile(x, y));
            }
        }
        l.numbered = false;
    }

    /** Ground spawn tiles, read from the overlays (WaveSpawner's list is only rebuilt on a map load, not on a snapshot restore). */
    static Seq<Tile> spawnTiles(){
        Seq<Tile> out = new Seq<>();
        for(Tile t : world.tiles) if(t.overlay() == Blocks.spawn) out.add(t);
        return out;
    }

    private static void spawns(Ctx c, Annotate.Layer l){
        float r = state.rules.dropZoneRadius;
        for(Tile t : spawnTiles()){
            if(!c.inView(t.x, t.y, r / tilesize)) continue;
            l.markers.add(Annotate.Marker.disc(t.worldx(), t.worldy(), r));
            l.markers.add(Annotate.Marker.cross(t.worldx(), t.worldy()));
        }
    }

    // ---------------------------------------------------------------- ground path spawn -> core (Pathfinder.costGround flow field)

    private static void paths(Ctx c, Annotate.Layer l){
        Team wave = state.rules.waveTeam;
        Seq<Tile> sources = new Seq<>();
        for(Team t : Team.baseTeams){
            if(t == wave) continue;
            for(CoreBlock.CoreBuild core : state.teams.get(t).cores) sources.add(core.tile);
        }
        Seq<Tile> spawnList = spawnTiles();
        if(sources.isEmpty() || spawnList.isEmpty()){
            c.notes.add(spawnList.isEmpty() ? "path: this map has no ground spawn point" : "path: no core to walk to");
            return;
        }

        int w = world.width(), h = world.height();
        int[] dist = new int[w * h];
        Arrays.fill(dist, Integer.MAX_VALUE);
        PriorityQueue<long[]> pq = new PriorityQueue<>((a, b) -> Long.compare(a[0], b[0]));
        for(Tile s : sources){
            for(int dx = -s.block().size / 2; dx <= s.block().size / 2; dx++){
                for(int dy = -s.block().size / 2; dy <= s.block().size / 2; dy++){
                    Tile t = world.tile(s.x + dx, s.y + dy);
                    if(t != null){
                        dist[t.array()] = 0;
                        pq.add(new long[]{0, t.array()});
                    }
                }
            }
        }
        Pathfinder.PathCost cost = Pathfinder.costTypes.get(Pathfinder.costGround);
        int[] d4x = {1, 0, -1, 0}, d4y = {0, 1, 0, -1};
        while(!pq.isEmpty()){
            long[] cur = pq.poll();
            int idx = (int)cur[1];
            if(cur[0] > dist[idx]) continue;
            int cx = idx % w, cy = idx / w;
            for(int i = 0; i < 4; i++){
                int nx = cx + d4x[i], ny = cy + d4y[i];
                if(nx < 0 || ny < 0 || nx >= w || ny >= h) continue;
                Tile nt = world.rawTile(nx, ny);
                int step = cost.getCost(wave.id, pathfinder.packTile(nt));
                if(step < 0) continue;
                long nd = cur[0] + step;
                if(nd < dist[nt.array()]){
                    dist[nt.array()] = (int)nd;
                    pq.add(new long[]{nd, nt.array()});
                }
            }
        }
        for(Tile sp : spawnList){
            if(dist[sp.array()] == Integer.MAX_VALUE){
                c.notes.add("no ground path from spawn " + sp.x + "," + sp.y + " to a core");
                continue;
            }
            FloatSeq pts = new FloatSeq();
            Tile t = sp;
            int guard = w * h;
            while(guard-- > 0){
                pts.add(t.worldx(), t.worldy());
                int best = dist[t.array()];
                if(best == 0) break;
                Tile next = null;
                for(int i = 0; i < 4; i++){
                    Tile n = world.tile(t.x + d4x[i], t.y + d4y[i]);
                    if(n != null && dist[n.array()] < best){
                        best = dist[n.array()];
                        next = n;
                    }
                }
                if(next == null) break;
                t = next;
            }
            if(pts.size >= 4) l.markers.add(Annotate.Marker.line(pts.toArray()));
        }
    }
}
