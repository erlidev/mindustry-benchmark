package mdb.worker.render;

import arc.*;
import arc.files.*;
import arc.graphics.*;
import arc.graphics.g2d.*;
import arc.graphics.g2d.TextureAtlas.*;
import arc.graphics.g2d.TextureAtlas.TextureAtlasData.*;
import arc.struct.*;
import arc.util.*;

import mindustry.*;
import mindustry.content.*;
import mindustry.core.*;
import mindustry.gen.*;
import mindustry.graphics.*;
import mindustry.world.*;
import mindustry.world.blocks.environment.*;

import java.io.*;
import java.lang.reflect.*;

import static mindustry.Vars.*;

/**
 * One-time setup of the render worker: installs the packed game atlas as {@code Core.atlas} (page textures are
 * {@link SoftTexture}s, no OpenGL) and loads every content type's regions ({@code content.load()}), exactly what
 * {@code ClientLauncher} does on the desktop client.
 */
final class RenderSetup{
    private RenderSetup(){}

    private static boolean ready;
    static long loadMs;

    /** The directory holding sprites.aatls and sprites*.png, or null. */
    static Fi findSprites(){
        String[] candidates = {
            System.getProperty("mdb.sprites"),
            System.getenv("MDB_SPRITES"),
            "engine/dist/assets/sprites",
            "third_party/mindustry/core/assets/sprites",
        };
        for(String c : candidates){
            if(c == null || c.isEmpty()) continue;
            Fi f = new Fi(new File(c).getAbsoluteFile());
            if(f.child("sprites.aatls").exists()) return f;
        }
        // relative to the worker jar (<repo>/worker/build/libs/mdb-worker.jar)
        try{
            File jar = new File(RenderSetup.class.getProtectionDomain().getCodeSource().getLocation().toURI());
            File dir = jar.getParentFile();
            for(int i = 0; i < 5 && dir != null; i++, dir = dir.getParentFile()){
                for(String rel : new String[]{"engine/dist/assets/sprites", "third_party/mindustry/core/assets/sprites"}){
                    Fi f = new Fi(new File(dir, rel));
                    if(f.child("sprites.aatls").exists()) return f;
                }
            }
        }catch(Exception ignored){
        }
        return null;
    }

    /**
     * The client creates the cache layers (CacheLayer.init(), in Vars.loadAsync) before the content, so blocks pick them up in their
     * field initialisers. A headless JVM creates the content first and every block has {@code cacheLayer == null}; give each the
     * layer its constructor in Blocks.java chose.
     */
    private static void fixCacheLayers(){
        CacheLayer.init();
        for(Block b : content.blocks()){
            if(b.cacheLayer != null) continue;
            b.cacheLayer = layerOf(b);
        }
        for(Block b : content.blocks()){
            if(b instanceof ShallowLiquid sl && sl.liquidBase != null) b.cacheLayer = sl.liquidBase.cacheLayer; // mirrors ShallowLiquid.init
        }
    }

    private static CacheLayer layerOf(Block b){
        if(b instanceof StaticWall || b instanceof Cliff) return CacheLayer.walls;
        if(b == Blocks.deepwater || b == Blocks.water || b == Blocks.taintedWater || b == Blocks.deepTaintedWater) return CacheLayer.water;
        if(b == Blocks.tar) return CacheLayer.tar;
        if(b == Blocks.cryofluid) return CacheLayer.cryofluid;
        if(b == Blocks.slag) return CacheLayer.slag;
        if(b == Blocks.space) return CacheLayer.space;
        if(b == Blocks.mud) return CacheLayer.mud;
        if(b == Blocks.arkyciteFloor) return CacheLayer.arkycite;
        return CacheLayer.normal;
    }

    /**
     * Block and unit draw code reads {@code Vars.renderer} (animateShields, blocks.cracks, fluidFrames, lights ...), {@code Vars.player}
     * and the shaders' uniforms. Build the real {@link Renderer} over {@link NoGL}, then drop the event listeners it registered
     * (its WorldLoadEvent handlers would re-cache the whole floor on every restore).
     */
    @SuppressWarnings("unchecked")
    private static void installRenderer(Fi spritesDir){
        NoGL.install();
        Fi shaders = spritesDir.parent().child("shaders");
        if(shaders.exists()){
            for(Fi f : shaders.list()) tree.addFile("shaders/" + f.name(), f);
        }
        try{
            Field ev = Events.class.getDeclaredField("events");
            ev.setAccessible(true);
            ObjectMap<Object, Seq<arc.func.Cons<?>>> map = (ObjectMap<Object, Seq<arc.func.Cons<?>>>)ev.get(null);
            ObjectIntMap<Object> before = new ObjectIntMap<>();
            for(var e : map) before.put(e.key, e.value.size);
            if(Core.assets == null) Core.assets = new arc.assets.AssetManager(); // Shaders.init() queues the noise textures; never updated
            Vars.renderer = new Renderer();
            for(var e : map){
                if(before.containsKey(e.key)) e.value.truncate(before.get(e.key, 0));
                else e.value.clear();
            }
        }catch(ReflectiveOperationException e){
            throw new IllegalStateException(e);
        }
        Vars.renderer.loadFluidFrames();
        // BlockRenderer fills these on ClientLoadEvent
        var cracks = Vars.renderer.blocks.cracks = new TextureRegion[BlockRenderer.maxCrackSize][BlockRenderer.crackRegions];
        for(int size = 1; size <= BlockRenderer.maxCrackSize; size++){
            for(int i = 0; i < BlockRenderer.crackRegions; i++) cracks[size - 1][i] = Core.atlas.find("cracks-" + size + "-" + i);
        }
        Vars.player = Player.create();
        Vars.player.team(state.rules.defaultTeam);
    }

    @SuppressWarnings("unchecked")
    static synchronized void init(){
        if(ready) return;
        long t0 = System.nanoTime();
        Fi dir = findSprites();
        if(dir == null) throw new IllegalStateException("sprites.aatls not found; run engine/scripts/build-engine.sh (or set -Dmdb.sprites=DIR)");
        try{
            TextureAtlasData data = new TextureAtlasData(dir.child("sprites.aatls"), dir, false);
            Field pagesField = TextureAtlasData.class.getDeclaredField("pages");
            pagesField.setAccessible(true);
            Seq<AtlasPage> pages = (Seq<AtlasPage>)pagesField.get(data);
            for(int i = 0; i < pages.size; i++){
                AtlasPage page = pages.get(i);
                page.texture = new SoftTexture(page.textureFile, page.width, page.height, i);
            }
            Core.atlas = new TextureAtlas(data);
        }catch(ReflectiveOperationException e){
            throw new IllegalStateException(e);
        }
        Core.camera = new Camera();
        Core.batch = new SoftBatch(1, 1, 0, 0, 1, 0);
        installRenderer(dir);
        Draw.scl = 1f / Core.atlas.find("scale_marker").width; // Control.java:330: sprite pixels -> world units
        content.load();
        fixCacheLayers();
        ready = true;
        loadMs = (System.nanoTime() - t0) / 1_000_000;
        Log.info("render: atlas @ regions, content.load() in @ms", Core.atlas.getRegions().size, loadMs);
    }
}
