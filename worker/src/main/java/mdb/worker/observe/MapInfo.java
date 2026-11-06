package mdb.worker.observe;

import arc.graphics.*;
import arc.struct.*;
import arc.util.serialization.*;
import mdb.worker.*;
import mindustry.entities.units.*;
import mindustry.game.*;
import mindustry.game.Teams.*;
import mindustry.gen.*;
import mindustry.io.*;

import static mindustry.Vars.*;

/** get_map_info and the minimap. */
final class MapInfo{
    private MapInfo(){}

    static Jval info(Engine engine, int cols, boolean overview){
        Jval o = Jx.obj("width", world.width(), "height", world.height(), "mode", engine.modeName);
        if(state.map != null){
            if(state.map.file != null) o.put("id", state.map.file.nameWithoutExtension());
            Jval ut = Jval.newObject();
            ut.put("name", Digest.cap(state.map.name(), 500));
            String desc = state.map.description();
            if(desc != null && !desc.isEmpty()) ut.put("description", Digest.cap(desc, 500));
            String author = state.map.author();
            if(author != null && !author.isEmpty()) ut.put("author", Digest.cap(author, 500));
            o.add("untrusted_text", ut);
        }
        o.add("spawns", Waves.spawns());
        Jval approach = Terrain.approach();
        for(var e : approach.asObject()) o.add(e.key, e.value);
        Jval cores = Jval.newArray();
        Seq<TeamData> teams = new Seq<>(state.teams.getActive());
        teams.sort((a, b) -> Integer.compare(a.team.id, b.team.id));
        for(TeamData td : teams){
            Seq<mindustry.world.blocks.storage.CoreBlock.CoreBuild> sorted = new Seq<>(td.cores);
            sorted.sort((a, b) -> Integer.compare(a.pos(), b.pos()));
            for(var c : sorted) cores.add(Jx.obj("team", td.team.name, "x", c.tileX(), "y", c.tileY(), "block", c.block.name));
        }
        o.add("cores", cores);
        if(state.rules.limitMapArea){
            o.add("playable_area", Jx.obj("x", state.rules.limitX, "y", state.rules.limitY, "w", state.rules.limitWidth, "h", state.rules.limitHeight));
        }
        o.put("default_team", state.rules.defaultTeam.name);
        o.put("wave_team", state.rules.waveTeam.name);
        o.put("waves", state.rules.waves);
        if(state.rules.winWave > 0) o.put("win_wave", state.rules.winWave);
        if(state.rules.attackMode) o.put("attack_mode", true);
        if(state.rules.lighting) o.put("lighting", true); // darkened map (ambient light); tiles are still all visible: fog is off
        if(overview) o.add("overview", Terrain.overview(cols, approach));
        return o;
    }

    static Jval minimap(Params p){
        int scale = (int)p.integer("scale", 1);
        if(scale < 1 || scale > 4) throw RpcException.invalidParams("scale must be 1..4 (pixels per tile)");
        boolean units = p.bool("units", true);
        Pixmap pm = MapIO.generatePreview(world.tiles);
        try{
            if(units){
                for(Unit u : Groups.unit){
                    int px = u.tileX(), py = pm.height - 1 - u.tileY();
                    if(px < 0 || py < 0 || px >= pm.width || py >= pm.height) continue;
                    pm.set(px, py, u.isPlayer() ? 0xffffffff : u.team.color.rgba());
                }
            }
            Pixmap out = pm;
            if(scale > 1){
                out = new Pixmap(pm.width * scale, pm.height * scale);
                for(int x = 0; x < out.width; x++) for(int y = 0; y < out.height; y++) out.set(x, y, pm.get(x / scale, y / scale));
            }
            byte[] png;
            try{
                png = PixmapIO.writePngBytes(out);
            }catch(java.io.IOException e){
                throw RpcException.app("internal_error", "png encoding failed: " + e.getMessage());
            }finally{
                if(out != pm) out.dispose();
            }
            return Jx.obj("width", world.width() * scale, "height", world.height() * scale, "scale", scale,
                "png", java.util.Base64.getEncoder().encodeToString(png), "note", "north is up; 1 pixel per tile at scale 1; buildings use team colours, units are drawn on top (player units white)");
        }finally{
            pm.dispose();
        }
    }
}
