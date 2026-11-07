package mdb.worker.campaign;

import arc.*;
import arc.files.*;
import arc.struct.*;
import arc.util.*;
import arc.util.serialization.*;
import mdb.worker.*;
import mdb.worker.net.PlayerManager.*;
import mindustry.content.*;
import mindustry.content.TechTree.*;
import mindustry.core.GameState.*;
import mindustry.game.*;
import mindustry.game.EventType.*;
import mindustry.game.Saves.*;
import mindustry.game.Teams.*;
import mindustry.gen.*;
import mindustry.io.*;
import mindustry.io.SaveIO.*;
import mindustry.world.*;
import mindustry.type.*;
import mindustry.world.*;
import mindustry.world.blocks.storage.*;
import mindustry.world.blocks.storage.CoreBlock.*;

import java.lang.reflect.*;
import java.util.regex.*;

import static mindustry.Vars.*;

/**
 * Headless re-implementation of the client-only campaign code (spec "Campaign mode"): sector saves, entering and
 * launching to sectors, automatic unlocks, capture and loss handling. Ports of {@code Control.playSector},
 * {@code Control.playNewSector}, {@code Control.checkAutoUnlocks}, {@code Saves.saveSector} and the core-item unlock in
 * {@code Control.update}; every deviation from the desktop game is noted at the place it happens.
 */
public final class Campaign{
    private Campaign(){}

    private static final Pattern SAVE_NAME = Pattern.compile("sector-([a-z]+)-(\\d+)\\.msav");

    public static Engine engine;
    public static boolean enabled;
    /** Stand-in for {@code Control.saves}: {@code Saves} needs Core.assets and the renderer, so it is allocated without running its constructor. */
    private static Saves saves;
    private static Sector pendingCapture, pendingLoss;
    /** Counters and last sector of capture / loss events, read by {@code StepConditions} (a wait always stops on them). */
    public static int captureSerial, lossSerial;
    public static String lastCaptured, lastLost;
    /** TEST-ONLY ({@code debug_capture {in}}): capture the played sector at this tick. */
    public static long debugCaptureTick = -1;
    /** Sectors whose core was destroyed while we were playing them (also persisted in settings as {@code mdb-lost-<planet>-<id>}). */
    public static final Seq<Sector> lost = new Seq<>();

    /** Slot of a headless sector save: loading and saving skip the preview rendering the stock slot does. */
    static final class HeadlessSlot extends SaveSlot{
        HeadlessSlot(Saves outer, Fi file){
            outer.super(file);
        }

        @Override
        public void save(){
            file.parent().mkdirs();
            SaveIO.save(file);
            meta = SaveIO.getMeta(file);
        }

        @Override
        public void delete(){
            if(SaveIO.backupFileFor(file).exists()) SaveIO.backupFileFor(file).delete();
            file.delete();
        }
    }

    // ------------------------------------------------------------------ init

    public static void init(Engine e){
        engine = e;
        enabled = true;
        try{
            Field uf = Class.forName("sun.misc.Unsafe").getDeclaredField("theUnsafe");
            uf.setAccessible(true);
            Object unsafe = uf.get(null);
            saves = (Saves)unsafe.getClass().getMethod("allocateInstance", Class.class).invoke(unsafe, Saves.class);
            Field sf = Saves.class.getDeclaredField("saves");
            sf.setAccessible(true);
            sf.set(saves, new Seq<SaveSlot>());
        }catch(ReflectiveOperationException ex){
            throw new IllegalStateException("cannot create the headless save manager", ex);
        }

        loadSaves();
        for(Planet p : content.planets()){
            if(p.sectors.size > 0 && p.generator != null) p.updateBaseCoverage();
        }
        pinRules(Planets.serpulo);
        checkAutoUnlocks();

        Events.on(UnlockEvent.class, ev -> checkAutoUnlocks());
        Events.on(SectorCaptureEvent.class, ev -> {
            pendingCapture = ev.sector;
            captureSerial++;
            lastCaptured = sectorName(ev.sector);
        });
        Events.on(GameOverEvent.class, ev -> {
            if(state.isCampaign() && state.getSector() != null){
                pendingLoss = state.getSector();
                lossSerial++;
                lastLost = sectorName(state.getSector());
            }
        });
        Events.run(Trigger.update, Campaign::onUpdate);
    }

    /** Fixed benchmark campaign rules (spec): difficulty normal, sector invasions off, no fog. */
    public static void pinRules(Planet planet){
        planet.campaignRules.difficulty = Difficulty.normal;
        planet.campaignRules.sectorInvasion = false;
        planet.campaignRules.fog = false;
        planet.campaignRules.legacyLaunchPads = false;
        planet.saveRules();
    }

    /** Port of {@code Saves.load}'s sector assignment (the remap logic only exists for pre-v7 saves). */
    private static void loadSaves(){
        saveDirectory.mkdirs();
        for(Fi f : saveDirectory.list()){
            Matcher m = SAVE_NAME.matcher(f.name());
            if(!m.matches() || !SaveIO.isSaveValid(f)) continue;
            Planet planet = content.getByName(mindustry.ctype.ContentType.planet, m.group(1));
            int id = Integer.parseInt(m.group(2));
            if(planet == null || id >= planet.sectors.size) continue;
            Sector sector = planet.sectors.get(id);
            HeadlessSlot slot = new HeadlessSlot(saves, f);
            slot.meta = SaveIO.getMeta(f);
            sector.save = slot;
        }
        for(Planet p : content.planets()){
            for(Sector s : p.sectors){
                if(Core.settings.getInt("mdb-lost-" + p.name + "-" + s.id, 0) > 0) lost.add(s);
            }
        }
    }

    /** Preset name when the sector has one, else its id. */
    public static String sectorName(Sector s){
        return s.preset != null ? s.preset.name : String.valueOf(s.id);
    }

    public static Fi sectorFile(Sector s){
        return saveDirectory.child("sector-" + s.planet.name + "-" + s.id + "." + saveExtension);
    }

    /** Port of {@code Saves.saveSector}; only the sector being played can be saved (the save serialises the live world). */
    public static void saveSector(Sector sector){
        if(state.rules.sector != sector || !engine.hasGame()) return;
        if(sector.save == null){
            sector.save = new HeadlessSlot(saves, sectorFile(sector));
        }
        sector.save.setName(sector.save.file.nameWithoutExtension());
        sector.save.setAutosave(true);
        sector.save.save();
        Core.settings.put("last-sector-save", sector.save.getName());
    }

    /** Writes the current sector and the settings file so that the data directory is a complete checkpoint. */
    public static void flush(){
        settle();
        Sector cur = currentSector();
        if(cur != null) saveSector(cur);
        Core.settings.forceSave();
    }

    public static @Nullable Sector currentSector(){
        return engine != null && engine.hasGame() && state.isCampaign() ? state.rules.sector : null;
    }

    // ------------------------------------------------------------------ per-tick hooks

    private static void onUpdate(){
        if(!state.isGame() || !state.isCampaign()) return;
        //unlock core items (Control.update:350-358)
        CoreBuild core = state.rules.defaultTeam.core();
        if(core != null) core.items.each((i, a) -> i.unlock());

        if(debugCaptureTick >= 0 && state.tick >= debugCaptureTick){
            debugCaptureTick = -1;
            mindustry.core.Logic.sectorCapture();
        }
        settle();
        if(state.updateId % 60 == 0) checkAutoUnlocks();
    }

    /** Runs the work queued by capture / loss events (they fire inside {@code Logic.update}; the world is saved once that frame is done). */
    public static void settle(){
        if(pendingCapture != null){
            Sector s = pendingCapture;
            pendingCapture = null;
            //Logic.sectorCapture skips the save when headless (core/Logic.java:421-423); do it one frame later, after it set waves=false etc.
            saveSector(s);
            checkAutoUnlocks();
        }
        if(pendingLoss != null){
            Sector s = pendingLoss;
            pendingLoss = null;
            //SectorLoseEvent is never fired by v160.7; the worker fires it when the core of the played sector is destroyed.
            if(!lost.contains(s)) lost.add(s);
            Core.settings.put("mdb-lost-" + s.planet.name + "-" + s.id, Core.settings.getInt("mdb-lost-" + s.planet.name + "-" + s.id, 0) + 1);
            saveSector(s);
            Events.fire(new SectorLoseEvent(s));
        }
    }

    /** Port of {@code Control.checkAutoUnlocks}: unlocks everything with no requirements, an unlocked parent and complete objectives. */
    public static void checkAutoUnlocks(){
        boolean again = true;
        while(again){
            again = false;
            for(TechNode node : TechTree.all){
                if(!node.content.unlocked() && (node.parent == null || node.parent.content.unlocked()) && node.requirements.length == 0 && !node.objectives.contains(o -> !o.complete())){
                    node.content.unlock(); //fires UnlockEvent, which re-enters here; the loop makes the cascade independent of event order
                    again = true;
                }
            }
        }
    }

    // ------------------------------------------------------------------ entering sectors

    /** Result of {@link #enterSector}: whether a save was continued or a new sector was generated. */
    public static final class Entered{
        public boolean fromSave;
        public Sector sector;
    }

    /**
     * Port of {@code Control.playSector} / {@code playNewSector}. Deviation: a sector whose core was destroyed
     * (a save without a core) is regenerated like a new sector instead of re-populating it with derelict copies of the old base.
     */
    public static Entered enterSector(Sector sector, @Nullable Sector origin, long seed){
        settle();
        Sector cur = currentSector();
        long campaignTick = Engine.tickOffset + (engine.hasGame() ? (long)state.tick : 0);
        if(cur != null) saveSector(cur);
        Seq<Slot> slots = GameplayMethods_players();

        if(sector.preset != null) sector.preset.quietUnlock();
        sector.planet.setLastSector(sector);
        pinRules(sector.planet);

        engine.resetForNewWorld();
        Determinism_reseed(seed * 1_000_003L + sector.id);
        Entered out = new Entered();
        out.sector = sector;

        if(sector.save != null && sector.info.hasCore){
            try{
                SaveIO.load(sector.save.file, world.makeSectorContext(sector));
                sector.save.meta = SaveIO.getMeta(sector.save.file);
                state.rules.sector = sector;
                state.rules.cloudColor = sector.planet.landCloudColor;
                if(state.rules.defaultTeam.cores().isEmpty()) throw new SaveException(new RuntimeException("save has no core"));
                Events.fire(new RulesLoadEvent(state.rules, true));
                state.set(State.playing);
                Time.clear(); // pending Time.run tasks are not part of the save (as in Engine.restore)
                out.fromSave = true;
            }catch(Throwable t){
                Log.err("could not load the save of @: @; regenerating", sector, Strings.getSimpleMessage(t));
                sector.save.delete();
                sector.save = null;
                engine.resetForNewWorld();
                Determinism_reseed(seed * 1_000_003L + sector.id);
            }
        }
        if(!out.fromSave){
            world.loadSector(sector, new WorldParams());
            state.rules.sector = sector;
            sector.info.origin = origin;
            sector.info.destination = origin;
            sector.info.attempts++;
            Events.fire(new RulesLoadEvent(state.rules));
            logic.play();
            saveSector(sector);
            Events.fire(new SectorLaunchEvent(sector));
            state.set(State.playing);
        }
        Engine.tickOffset = campaignTick - (long)state.tick;
        ScoreStats.reset();
        GameplayMethods_replaced();
        for(Slot s : slots){
            try{
                GameplayMethods_add(s);
            }catch(RpcException e){
                Log.warn("slot @ not re-added after entering @: @", s.id, sector, e.getMessage());
            }
        }
        checkAutoUnlocks();
        return out;
    }

    // thin wrappers so the (package-private) gameplay hooks stay in one place
    private static Seq<Slot> GameplayMethods_players(){
        return mdb.worker.GameplayMethods.players.all();
    }

    private static void GameplayMethods_replaced(){
        mdb.worker.GameplayMethods.worldReplaced();
    }

    private static void GameplayMethods_add(Slot s){
        mdb.worker.GameplayMethods.players.add(s.id, s.team, s.name);
    }

    private static void Determinism_reseed(long seed){
        mindustry.game.Determinism.reseed(seed);
    }
}
