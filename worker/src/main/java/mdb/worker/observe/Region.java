package mdb.worker.observe;

import arc.math.*;
import arc.struct.*;
import arc.util.serialization.*;
import mdb.worker.*;
import mindustry.content.*;
import mindustry.game.*;
import mindustry.type.*;
import mindustry.world.*;

import static mindustry.Vars.*;

/**
 * {@code observe_region}: a character grid per layer plus a legend, rows listed top (highest y) first so the text reads
 * like the map. A layer is run-length encoded ("c30" = 30 times c) when that is much shorter. The block layer marks
 * every tile of a building's footprint; static walls collapse to '#'; replaceable props (boulders) read as empty.
 * {@code find_ores}: clusters of ore tiles.
 */
final class Region{
    private Region(){}

    static final int MAX_SIDE = 64;
    private static final String POOL = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ";

    static Jval observe(Params p){
        int x = (int)p.integer("x", 0), y = (int)p.integer("y", 0), w = (int)p.integer("w", 16), h = (int)p.integer("h", 16);
        if(w < 1 || h < 1 || w > MAX_SIDE || h > MAX_SIDE){
            throw RpcException.invalidParams("region must be 1.." + MAX_SIDE + " tiles per side (got " + w + "x" + h + "); make several calls for larger areas");
        }
        if(x < 0 || y < 0 || x >= world.width() || y >= world.height()){
            throw RpcException.app("out_of_bounds", "region origin (" + x + "," + y + ") is outside the map (" + world.width() + "x" + world.height() + ")");
        }
        w = Math.min(w, world.width() - x);
        h = Math.min(h, world.height() - y);
        Seq<String> layers = new Seq<>();
        Jval lj = p.raw("layers");
        if(lj == null) layers.addAll("floor", "ore", "block", "team");
        else{
            if(!lj.isArray()) throw RpcException.invalidParams("'layers' must be an array of: floor, ore, block, team");
            for(Jval l : lj.asArray()){
                String s = l.asString();
                if(!Seq.with("floor", "ore", "block", "team").contains(s)) throw RpcException.invalidParams("unknown layer '" + s + "'; valid: floor, ore, block, team");
                layers.add(s);
            }
        }
        Jval out = Jx.obj("x", x, "y", y, "w", w, "h", h);
        Jval enc = Jval.newObject();
        for(String layer : layers){
            String[][] names = new String[h][w];
            for(int row = 0; row < h; row++){
                int ty = y + h - 1 - row;
                for(int col = 0; col < w; col++){
                    Tile t = world.tile(x + col, ty);
                    names[row][col] = name(layer, t);
                }
            }
            encode(out, enc, layer, names, w, h);
        }
        if(enc.asObject().size > 0) out.add("enc", enc);
        out.put("note", "rows run from y=" + (y + h - 1) + " (first) down to y=" + y + "; columns from x=" + x + " to x=" + (x + w - 1)
            + "; '.' is the empty/default entry; RLE layers write char+count (e.g. a12 = 12 x 'a')");
        return out;
    }

    private static String name(String layer, Tile t){
        switch(layer){
            case "floor":
                return t.floor().name;
            case "ore": {
                if(t.overlay() != Blocks.air && t.overlay().asFloor().itemDrop != null) return t.overlay().asFloor().itemDrop.name;
                Item wd = t.wallDrop();
                return wd == null ? null : wd.name + "-wall";
            }
            case "block": {
                Block b = t.block();
                if(b == Blocks.air || (b.alwaysReplace && !b.isStatic())) return null;
                if(b.isStatic()) return "wall";
                return b.name;
            }
            case "team": {
                if(t.build == null) return null;
                return t.team().name;
            }
        }
        return null;
    }

    private static void encode(Jval out, Jval enc, String layer, String[][] names, int w, int h){
        // choose '.' = most common entry (floor) or null (other layers)
        ObjectIntMap<String> freq = new ObjectIntMap<>();
        for(String[] row : names) for(String n : row) freq.increment(n == null ? "" : n, 0, 1);
        String dot = "";
        if(layer.equals("floor")){
            int best = -1;
            for(var e : freq) if(e.value > best || (e.value == best && e.key.compareTo(dot) < 0)){
                best = e.value;
                dot = e.key;
            }
        }
        Seq<String> kinds = new Seq<>();
        for(var e : freq) if(!e.key.equals(dot) && !e.key.isEmpty()) kinds.add(e.key);
        kinds.sort((a, b) -> {
            int c = Integer.compare(freq.get(b, 0), freq.get(a, 0));
            return c != 0 ? c : a.compareTo(b);
        });
        ObjectMap<String, Character> chars = new ObjectMap<>();
        Jval legend = Jval.newObject();
        if(layer.equals("floor")) legend.put(".", dot);
        else if(layer.equals("block")) legend.put(".", "empty");
        else legend.put(".", "none");
        int next = 0;
        for(String k : kinds){
            char c;
            if(k.equals("wall")) c = '#';
            else{
                c = POOL.charAt(next % POOL.length());
                next++;
            }
            chars.put(k, c);
            legend.put(String.valueOf(c), k);
        }
        String[] raw = new String[h];
        int rawLen = 0, rleLen = 0;
        String[] rle = new String[h];
        for(int row = 0; row < h; row++){
            StringBuilder sb = new StringBuilder(), rb = new StringBuilder();
            char prev = 0;
            int run = 0;
            for(int col = 0; col < w; col++){
                String n = names[row][col];
                char c = n == null || n.equals(dot) ? '.' : chars.get(n, '?');
                sb.append(c);
                if(c == prev) run++;
                else{
                    if(run > 0) rb.append(prev).append(run > 1 ? Integer.toString(run) : "");
                    prev = c;
                    run = 1;
                }
            }
            if(run > 0) rb.append(prev).append(run > 1 ? Integer.toString(run) : "");
            raw[row] = sb.toString();
            rle[row] = rb.toString();
            rawLen += raw[row].length();
            rleLen += rle[row].length();
        }
        boolean useRle = rleLen * 10 < rawLen * 6;
        Jval rows = Jval.newArray();
        for(int row = 0; row < h; row++) rows.add(useRle ? rle[row] : raw[row]);
        Jval l = Jval.newObject();
        l.add("legend", legend);
        l.add("rows", rows);
        out.add(layer, l);
        if(useRle) enc.put(layer, "rle");
    }

    // ------------------------------------------------------------------ find_ores

    static Jval findOres(Params p){
        String itemName = p.str("item", null);
        Item filter = null;
        if(itemName != null){
            try{
                filter = Names.item(itemName);
            }catch(mdb.worker.actions.ActionError e){
                throw RpcException.app(e.code, e.getMessage());
            }
        }
        boolean includeFloor = p.bool("include_floor", filter != null && filter.name.equals("sand") || filter != null && filter.name.equals("scrap"));
        int[] near = Common.point(p, "near");
        double radius = p.has("radius") ? p.integer("radius", 0) : Double.MAX_VALUE;
        int limit = Common.limit(p, 12, 50);
        int w = world.width(), h = world.height();
        // item per tile (null = none); wall ores flagged
        Item[] drop = new Item[w * h];
        boolean[] wall = new boolean[w * h];
        for(int i = 0; i < w * h; i++){
            Tile t = world.tiles.geti(i);
            Item it = null;
            if(t.overlay() != Blocks.air && t.overlay().asFloor().itemDrop != null && t.block() == Blocks.air) it = t.overlay().asFloor().itemDrop;
            else if(includeFloor && t.block() == Blocks.air && t.floor().itemDrop != null) it = t.floor().itemDrop;
            if(it == null){
                Item wd = t.wallDrop();
                if(wd != null){
                    it = wd;
                    wall[i] = true;
                }
            }
            if(it != null && (filter == null || it == filter)) drop[i] = it;
        }
        boolean[] seen = new boolean[w * h];
        Seq<Jval> clusters = new Seq<>();
        IntSeq stack = new IntSeq();
        for(int i = 0; i < w * h; i++){
            if(drop[i] == null || seen[i]) continue;
            Item it = drop[i];
            boolean isWall = wall[i];
            int n = 0, free = 0, minx = w, miny = h, maxx = 0, maxy = 0;
            long sx = 0, sy = 0;
            IntSeq members = new IntSeq();
            stack.clear();
            stack.add(i);
            seen[i] = true;
            while(stack.size > 0){
                int c = stack.pop();
                int cx = c % w, cy = c / w;
                n++;
                members.add(c);
                if(world.tiles.geti(c).block() == Blocks.air) free++;
                sx += cx;
                sy += cy;
                minx = Math.min(minx, cx);
                maxx = Math.max(maxx, cx);
                miny = Math.min(miny, cy);
                maxy = Math.max(maxy, cy);
                for(int d = 0; d < 8; d++){
                    int nx = cx + (d < 4 ? Geometry_d4x[d] : Geometry_d8x[d - 4]), ny = cy + (d < 4 ? Geometry_d4y[d] : Geometry_d8y[d - 4]);
                    if(nx < 0 || ny < 0 || nx >= w || ny >= h) continue;
                    int ni = nx + ny * w;
                    if(seen[ni] || drop[ni] != it || wall[ni] != isWall) continue;
                    seen[ni] = true;
                    stack.add(ni);
                }
            }
            // representative tile: member nearest to the centroid (or to `near`)
            float cxm = sx / (float)n, cym = sy / (float)n;
            float tx = near != null ? near[0] : cxm, ty = near != null ? near[1] : cym;
            int rep = members.get(0);
            float best = Float.MAX_VALUE;
            for(int k = 0; k < members.size; k++){
                int m = members.get(k);
                float d = Common.dist(m % w, m / w, tx, ty);
                if(d < best){
                    best = d;
                    rep = m;
                }
            }
            float dist = near == null ? 0 : best;
            if(near != null && dist > radius) continue;
            clusters.add(Jx.obj("item", it.name, "wall", isWall ? true : null, "n", n, "free", free < n ? free : null, "x", rep % w, "y", rep / w,
                "bbox", Jx.arr(minx, miny, maxx, maxy), "dist", near == null ? null : (double)Math.round(dist)));
        }
        final boolean byDist = near != null;
        clusters.sort((a, b) -> byDist ? Double.compare(a.getDouble("dist", 0), b.getDouble("dist", 0)) : Integer.compare(b.getInt("n", 0), a.getInt("n", 0)));
        int total = clusters.size;
        if(clusters.size > limit) clusters.truncate(limit);
        return Jx.obj("clusters", clusters, "total", total, "sorted_by", byDist ? "distance" : "size",
            "hint", clusters.isEmpty() ? "no matching ore found" + (filter == null ? "" : " for " + filter.name) + "; sand/scrap come from floors (pass include_floor)" : null);
    }

    private static final int[] Geometry_d4x = {1, 0, -1, 0}, Geometry_d4y = {0, 1, 0, -1};
    private static final int[] Geometry_d8x = {1, -1, -1, 1}, Geometry_d8y = {1, 1, -1, -1};
}
