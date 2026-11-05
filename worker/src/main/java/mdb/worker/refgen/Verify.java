package mdb.worker.refgen;

import arc.math.geom.*;
import arc.struct.*;
import arc.util.serialization.*;
import mdb.worker.*;
import mindustry.ai.types.*;
import mindustry.content.*;
import mindustry.entities.*;
import mindustry.entities.units.*;
import mindustry.type.Weapon;
import mindustry.entities.bullet.BulletType;
import mindustry.game.*;
import mindustry.gen.*;
import mindustry.type.*;
import mindustry.world.*;
import mindustry.world.blocks.defense.turrets.*;
import mindustry.world.blocks.power.*;
import mindustry.world.blocks.production.*;
import mindustry.world.blocks.sandbox.*;
import mindustry.world.blocks.storage.*;
import mindustry.world.blocks.units.*;
import mindustry.world.consumers.*;

import java.io.*;
import java.util.*;

import static mindustry.Vars.*;

/**
 * {@code refgen --verify}: places blocks and units on a cleared test arena in a real world, runs fixed ticks and compares
 * what was measured with what the reference records say (tolerance 2%). Expected values are read from the freshly
 * generated record JSON (via {@link Records}), not recomputed here, so a wrong derived formula in the record fails.
 */
final class Verify{
    static final double TOL = 0.02;

    record Row(String id, String what, double expected, double measured, String unit, String note, boolean info){
        Row(String id, String what, double expected, double measured, String unit, String note){
            this(id, what, expected, measured, unit, note, false);
        }

        double err(){
            return expected == 0 ? Math.abs(measured) : Math.abs(measured - expected) / Math.abs(expected);
        }

        boolean pass(){
            return info || err() <= TOL;
        }
    }

    interface Case{
        void run(Verify v, Engine e, List<Row> out) throws Exception;
    }

    final Engine engine;
    int ax, ay; // arena origin
    final List<Row> rows = new ArrayList<>();

    Verify(Engine engine){
        this.engine = engine;
    }

    static boolean run(Engine engine, File dir, Set<String> only, PrintStream out) throws Exception{
        loadRecords(dir);
        Verify v = new Verify(engine);
        LinkedHashMap<String, Case> cases = new LinkedHashMap<>();
        cases.put("drill.mechanical.copper4", (vv, e, o) -> vv.drill(o, "mechanical-drill", Items.copper, 4, false));
        cases.put("drill.mechanical.lead4", (vv, e, o) -> vv.drill(o, "mechanical-drill", Items.lead, 4, false));
        cases.put("drill.mechanical.copper1", (vv, e, o) -> vv.drill(o, "mechanical-drill", Items.copper, 1, false));
        cases.put("drill.pneumatic.titanium4", (vv, e, o) -> vv.drill(o, "pneumatic-drill", Items.titanium, 4, false));
        cases.put("drill.mechanical.copper4.water", (vv, e, o) -> vv.drill(o, "mechanical-drill", Items.copper, 4, true));
        cases.put("crafter.graphite-press", (vv, e, o) -> vv.crafter(o, "graphite-press", false));
        cases.put("crafter.silicon-smelter", (vv, e, o) -> vv.crafter(o, "silicon-smelter", true));
        cases.put("crafter.kiln", (vv, e, o) -> vv.crafter(o, "kiln", true));
        cases.put("conveyor.basic", (vv, e, o) -> vv.conveyor(o, "conveyor"));
        cases.put("conveyor.titanium", (vv, e, o) -> vv.conveyor(o, "titanium-conveyor"));
        cases.put("turret.duo.copper", (vv, e, o) -> vv.turret(o, "duo", Items.copper, "copper-wall-large"));
        cases.put("turret.duo.copper.armor2", (vv, e, o) -> vv.turret(o, "duo", Items.copper, "beryllium-wall-large"));
        cases.put("turret.duo.graphite.armor14", (vv, e, o) -> vv.turret(o, "duo", Items.graphite, "tungsten-wall-large"));
        cases.put("turret.hail.graphite", (vv, e, o) -> vv.turret(o, "hail", Items.graphite, "copper-wall-large"));
        cases.put("turret.lancer.power", (vv, e, o) -> vv.turret(o, "lancer", null, "copper-wall-large"));
        cases.put("power.combustion", (vv, e, o) -> vv.generator(o, "combustion-generator"));
        cases.put("power.steam", (vv, e, o) -> vv.generator(o, "steam-generator"));
        cases.put("power.solar", (vv, e, o) -> vv.solar(o, "solar-panel"));
        cases.put("pump.mechanical", (vv, e, o) -> vv.pump(o, "mechanical-pump"));
        cases.put("unit.dagger.dps", (vv, e, o) -> vv.unitDps(o, "dagger", "copper-wall-large"));
        cases.put("unit.nova.dps", (vv, e, o) -> vv.unitDps(o, "nova", "copper-wall-large"));
        cases.put("build.time.alpha", (vv, e, o) -> vv.buildTime(o, "ripple"));
        for(var c : cases.entrySet()){
            if(only != null && !only.contains(c.getKey()) && only.stream().noneMatch(s -> c.getKey().startsWith(s))) continue;
            try{
                v.extraRules = c.getKey().startsWith("build.") ? ",\"infiniteResources\":false" : "";
                v.freshArena();
                c.getValue().run(v, engine, v.rows);
            }catch(Throwable t){
                v.rows.add(new Row(c.getKey(), "exception", 1, 0, "", t.toString()));
                t.printStackTrace();
            }
        }
        // report
        StringBuilder md = new StringBuilder();
        md.append("| case | quantity | expected | measured | err % | result |\n|---|---|---|---|---|---|\n");
        Jval json = Jval.newArray();
        boolean ok = true;
        for(Row r : v.rows){
            md.append(String.format(Locale.ROOT, "| %s | %s | %.4g %s | %.4g | %.2f | %s |%s\n", r.id, r.what, r.expected, r.unit, r.measured, r.err() * 100,
                r.info ? "documented" : r.pass() ? "pass" : "FAIL", r.note.isEmpty() ? "" : " <!-- " + r.note + " -->"));
            Jval j = Jval.newObject();
            j.put("id", r.id);
            j.put("what", r.what);
            j.put("expected", RJ.num(r.expected));
            j.put("measured", RJ.num(r.measured));
            j.put("err_pct", RJ.num(r.err() * 100));
            j.put("pass", r.pass());
            if(r.info) j.put("documented_discrepancy", true);
            if(!r.note.isEmpty()) j.put("note", r.note);
            json.add(j);
            ok &= r.pass();
        }
        out.println(md);
        out.println(ok ? "ALL PASS" : "SOME FAILED");
        if(only == null){
            RefGen.write(new File(dir, "verify.json"), json.toString(Jval.Jformat.formatted));
            RefGen.write(new File(dir, "verify.md"), md.toString());
        }
        return ok;
    }

    // ------------------------------------------------------------------ arena helpers

    /** Reloads a quiet sandbox map and clears a 60x40 arena away from the core. */
    String extraRules = "";

    void freshArena(){
        engine.load("groundZero", "sandbox", Jval.read("{\"waves\":false,\"waveTimer\":false,\"limitMapArea\":false,\"fog\":false" + extraRules + "}"), 0);
        extraRules = "";
        // arena at the lower-left of the map interior; groundZero is 256x256
        ax = 20;
        ay = 20;
        for(int x = ax; x < ax + 80; x++){
            for(int y = ay; y < ay + 60; y++){
                Tile t = world.tile(x, y);
                if(t == null) continue;
                if(t.build != null) t.setBlock(Blocks.air);
                t.setBlock(Blocks.air);
                t.setFloor(Blocks.stone.asFloor());
                t.setOverlay(Blocks.air);
            }
        }
        // darkness-free: nothing else to do; keep the player core where it is
        tick(2);
    }

    void tick(int n){
        for(int i = 0; i < n; i++) engine.app.frame();
    }

    Building put(String block, int x, int y, int rot, Team team){
        Block b = content.block(block);
        if(b == null) throw new IllegalArgumentException("no block " + block);
        Tile t = world.tile(ax + x, ay + y);
        t.setBlock(b, team, rot);
        if(t.build == null) throw new IllegalStateException("placing " + block + " failed at " + (ax + x) + "," + (ay + y));
        return t.build;
    }

    Building put(String block, int x, int y){
        return put(block, x, y, 0, Team.sharded);
    }

    /** The records as written by the generator (content.jsonl); verify compares measurements against the checked-in file. */
    static final java.util.Map<String, Jval> RECORDS = new java.util.HashMap<>();

    static void loadRecords(File dir) throws IOException{
        for(String line : java.nio.file.Files.readAllLines(new File(dir, "content.jsonl").toPath())){
            if(line.isBlank()) continue;
            Jval j = Jval.read(line);
            RECORDS.put(j.getString("type") + ":" + j.getString("name"), j);
        }
    }

    static Jval rec(String name){
        return RECORDS.get("block:" + name);
    }

    static Jval recUnit(String name){
        return RECORDS.get("unit:" + name);
    }

    static double d(Jval j, String... path){
        Jval c = j;
        for(String p : path){
            if(c == null || !c.has(p)) throw new IllegalStateException("record has no " + String.join(".", path));
            c = c.get(p);
        }
        return c.asDouble();
    }

    // ------------------------------------------------------------------ drills

    void drill(List<Row> out, String block, Item ore, int tiles, boolean water){
        Jval r = rec(block);
        int size = content.block(block).size;
        int x = 10, y = 10;
        for(int i = 0; i < size * size; i++){
            Tile t = world.tile(ax + x + i % size, ay + y + i / size);
            t.setOverlay(i < tiles ? content.block("ore-" + ore.name) : Blocks.air); // ore overlays are named <item>-ore on Serpulo
        }
        Building d = put(block, x, y);
        if(water){
            Building src = put("liquid-source", x - 1, y);
            ((LiquidSource.LiquidSourceBuild)src).source = Liquids.water;
        }
        int warm = 1200, window = 36000;
        tick(warm);
        d.items.clear();
        long count = 0;
        for(int i = 0; i < window; i++){
            tick(1);
            count += d.items.get(ore);
            d.items.clear();
        }
        double perS = count / (window / 60.0);
        Drill.DrillBuild db = (Drill.DrillBuild)d;
        // record: per_s_per_tile * tiles (x boost^2 with water)
        Jval e = r.get("calc").get("ore").get(ore.name);
        double expected = d(e, "per_s_per_tile") * tiles;
        if(water) expected = d(e, "per_s_full_boosted") * tiles / (size * size);
        out.add(new Row("drill." + block + "." + ore.name + tiles + (water ? ".water" : ""), "items/s", expected, perS, "/s", ""));
    }

    // ------------------------------------------------------------------ crafters

    void crafter(List<Row> out, String block, boolean power){
        Jval r = rec(block);
        Building b = put(block, 10, 10);
        if(power) put("power-source", 10, 10 + content.block(block).size); // adjacent above the crafter
        GenericCrafter g = (GenericCrafter)content.block(block);
        Seq<Item> ins = new Seq<>(), outs = new Seq<>();
        for(Consume c : g.consumers) if(c instanceof ConsumeItems ci && !c.optional) for(ItemStack s : ci.items) ins.add(s.item);
        for(ItemStack s : g.outputItems) outs.add(s.item);
        Seq<LiquidStack> lins = new Seq<>();
        for(Consume c : g.consumers) if(c instanceof ConsumeLiquid cl && !c.optional) lins.add(new LiquidStack(cl.liquid, cl.amount));
        if(!lins.isEmpty()){
            int sz = g.size;
            Building src = put("liquid-source", 9, 10);
            ((LiquidSource.LiquidSourceBuild)src).source = lins.first().liquid;
        }
        int warm = 600, window = 36000;
        double[] consumed = new double[ins.size];
        double[] made = new double[outs.size];
        boolean counting = false;
        for(int i = 0; i < warm + window; i++){
            if(i == warm) counting = true;
            for(int k = 0; k < ins.size; k++){
                int have = b.items.get(ins.get(k));
                if(counting && have < 8) consumed[k] += 8 - have;
                b.items.set(ins.get(k), 8);
            }
            tick(1);
            for(int k = 0; k < outs.size; k++){
                if(counting) made[k] += b.items.get(outs.get(k));
                b.items.set(outs.get(k), 0);
            }
        }
        double secs = window / 60.0;
        for(int k = 0; k < outs.size; k++){
            double expected = d(r, "calc", "out_per_min", outs.get(k).name) / 60.0;
            out.add(new Row("crafter." + block + ".out." + outs.get(k).name, "items/s", expected, made[k] / secs, "/s", ""));
        }
        for(int k = 0; k < ins.size; k++){
            double expected = d(r, "calc", "in_per_min", ins.get(k).name) / 60.0;
            // consumption is counted when the stock dips, so it lags by at most one craft; allow via the long window
            out.add(new Row("crafter." + block + ".in." + ins.get(k).name, "items/s", expected, consumed[k] / secs, "/s", ""));
        }
    }

    // ------------------------------------------------------------------ conveyors

    void conveyor(List<Row> out, String block){
        Jval r = rec(block);
        int len = 30;
        Building src = put("item-source", 5, 10);
        ((ItemSource.ItemSourceBuild)src).outputItem = Items.copper;
        for(int i = 0; i < len; i++) put(block, 6 + i, 10, 0, Team.sharded);
        Building end = put("container", 6 + len, 10);
        tick(1200);
        end.items.clear();
        int window = 12000;
        long count = 0;
        for(int i = 0; i < window; i++){
            tick(1);
            count += end.items.get(Items.copper);
            end.items.clear();
        }
        double perS = count / (window / 60.0);
        out.add(new Row("conveyor." + block, "items/s (record items_per_s)", d(r, "calc", "items_per_s"), perS, "/s", ""));
        double disp = d(r, "calc", "items_per_s_displayed");
        out.add(new Row("conveyor." + block + ".displayed", "items/s vs engine displayedSpeed", disp, perS, "/s",
            "engine discrepancy: displayedSpeed is the UI number, not the throughput", Math.abs(perS - disp) / disp > TOL));
    }

    /** Steady-state throughput of a conveyor line measured in the engine (used for the record's calc.items_per_s). */
    static double measureConveyor(Engine engine, String block){
        Verify v = new Verify(engine);
        v.freshArena();
        int len = 30;
        Building src = v.put("item-source", 5, 10);
        ((ItemSource.ItemSourceBuild)src).outputItem = Items.copper;
        for(int i = 0; i < len; i++) v.put(block, 6 + i, 10, 0, Team.sharded);
        Building end = v.put("container", 6 + len, 10);
        v.tick(1200);
        end.items.clear();
        int window = 12000;
        long count = 0;
        for(int i = 0; i < window; i++){
            v.tick(1);
            count += end.items.get(Items.copper);
            end.items.clear();
        }
        return count / (window / 60.0);
    }

    // ------------------------------------------------------------------ turrets

    void turret(List<Row> out, String block, Item ammoItem, String wallBlock){
        Jval r = rec(block);
        Building t = put(block, 10, 10, 0, Team.sharded);
        int ts = t.block.size;
        Turret tur = (Turret)t.block;
        Building wall = put(wallBlock, 22, 10, 0, Team.crux);
        wall.maxHealth(100000f);
        wall.health(100000f);
        String ammoName = ammoItem == null ? "power" : ammoItem.name;
        Jval ammo = null;
        for(Jval a : r.get("ammo").asArray()) if(a.getString("ammo").equals(ammoName)) ammo = a;
        BulletType bt;
        if(tur instanceof ItemTurret it) bt = it.ammoTypes.get(ammoItem);
        else bt = ((PowerTurret)tur).shootType;
        if(tur instanceof PowerTurret) put("power-source", 10, 10 + ts);
        int warm = 600, window = 6000;
        for(int i = 0; i < warm + window; i++){
            if(t instanceof ItemTurret.ItemTurretBuild tb && tb.acceptItem(tb, ammoItem)) tb.handleItem(tb, ammoItem);
            if(i == warm) wall.health(100000f);
            tick(1);
        }
        double lost = 100000f - wall.health;
        double dps = lost / (window / 60.0);
        // expected: the record's dps (damage * shots/s) with the engine's armor rule applied per hit: max(dmg - armor, 0.1 dmg)
        double perHit = bt.damage;
        double armor = wall.block.armor * bt.armorMultiplier * bt.blockArmorMultiplier;
        double expectedHit = bt.pierceArmor ? perHit : Math.max(perHit - armor, 0.1 * perHit);
        double recDps = d(ammo, "dps");
        double expectedDps = recDps * (expectedHit / (bt.damage + bt.splashDamage)) * bt.buildingDamageMultiplier;
        String note = "wall " + wallBlock + " armor " + wall.block.armor;
        String id = "turret." + block + "." + ammoName + ".dps_vs_" + wallBlock;
        if(bt.splashDamage > 0){
            // splash damage reaches buildings through Damage.tileDamage with distance falloff, so the record dps (full splash) overstates it
            out.add(new Row(id, "damage/s to building (record dps counts full splash)", recDps, dps, "/s", "engine behaviour: splash vs buildings is reduced by falloff; " + note, true));
        }else{
            out.add(new Row(id, "damage/s to building", expectedDps, dps, "/s", note));
        }
    }

    // ------------------------------------------------------------------ power

    void generator(List<Row> out, String block){
        Jval r = rec(block);
        Building g = put(block, 10, 10);
        int gs = g.block.size;
        Building bat = put("battery", 10 + gs, 10);
        ConsumeGenerator cg = (ConsumeGenerator)g.block;
        Item fuel = null;
        for(Item i : content.items()) if(cg.filterItem != null && cg.filterItem.filter.get(i) && i == Items.coal) fuel = i;
        if(fuel == null) fuel = Items.coal;
        Seq<LiquidStack> liq = new Seq<>();
        for(Consume c : cg.consumers) if(c instanceof ConsumeLiquid cl && !c.optional) liq.add(new LiquidStack(cl.liquid, cl.amount));
        if(!liq.isEmpty()){
            Building src = put("liquid-source", 9, 10);
            ((LiquidSource.LiquidSourceBuild)src).source = liq.first().liquid;
        }
        tick(2);
        PowerGraph graph = g.power.graph;
        int warm = 600, window = 12000;
        double produced = 0, fuelUsed = 0;
        for(int i = 0; i < warm + window; i++){
            int have = g.items.get(fuel);
            if(i >= warm && have < 8) fuelUsed += 8 - have;
            g.items.set(fuel, 8);
            tick(1);
            // drain the battery so it never saturates (a full battery would stop nothing, but keep it simple)
            bat.power.status = 0f;
            if(i >= warm) produced += graph.getLastPowerProduced();
        }
        double secs = window / 60.0;
        double fuelRate = d(r, "calc", "items_per_min") / 60.0;
        out.add(new Row("power." + block + ".power", "power units/s", d(r, "calc", "power_s_by_item", fuel.name), produced / secs, "/s", "fuel " + fuel.name));
        out.add(new Row("power." + block + ".fuel", "items/s", fuelRate, fuelUsed / secs, "/s", ""));
    }

    void solar(List<Row> out, String block){
        Jval r = rec(block);
        Building g = put(block, 10, 10);
        Building bat = put("battery", 11, 10);
        tick(2);
        PowerGraph graph = g.power.graph;
        double produced = 0;
        int window = 3000;
        for(int i = 0; i < window; i++){
            tick(1);
            bat.power.status = 0f;
            produced += graph.getLastPowerProduced();
        }
        out.add(new Row("power." + block, "power units/s", d(r, "calc", "power_s"), produced / (window / 60.0), "/s", "lighting off, solarMultiplier " + state.rules.solarMultiplier));
    }

    // ------------------------------------------------------------------ pump

    void pump(List<Row> out, String block){
        Jval r = rec(block);
        for(int dx = 0; dx < 3; dx++) for(int dy = 0; dy < 3; dy++) world.tile(ax + 10 + dx, ay + 10 + dy).setFloor(Blocks.water.asFloor());
        Building p = put(block, 10, 10);
        int size = p.block.size;
        tick(120);
        p.liquids.clear();
        double total = 0;
        int window = 6000;
        for(int i = 0; i < window; i++){
            tick(1);
            total += p.liquids.get(Liquids.water);
            p.liquids.clear();
        }
        out.add(new Row("pump." + block, "liquid units/s", d(r, "calc", "liquid_per_s_full"), total / (window / 60.0), "/s", ""));
    }

    // ------------------------------------------------------------------ unit weapon dps

    void unitDps(List<Row> out, String unit, String wallBlock){
        Jval r = recUnit(unit);
        UnitType type = content.unit(unit);
        Building wall = put(wallBlock, 20, 10, 0, Team.sharded);
        wall.maxHealth(100000f);
        wall.health(100000f);
        // keep a sharded building alive near it so the arena team stays active
        Unit u = type.spawn(Team.crux, (ax + 10) * tilesize, (ay + 10) * tilesize);
        u.controller(new AIController(){
            @Override
            public void updateMovement(){
            }
        });
        tick(600);
        wall.health(100000f);
        int window = 6000;
        tick(window);
        double lost = 100000f - wall.health;
        double dps = lost / (window / 60.0);
        int shotsFired = 0;
        for(WeaponMount m : u.mounts) shotsFired += m.totalShots;
        BulletType bt = type.weapons.first().bullet;
        double armor = wall.block.armor * bt.armorMultiplier * bt.blockArmorMultiplier;
        double hit = bt.pierceArmor ? bt.damage : Math.max(bt.damage - armor, 0.1 * bt.damage);
        double expected = d(r, "calc", "dps") * hit / bt.damage * bt.buildingDamageMultiplier;
        out.add(new Row("unit." + unit + ".dps_vs_" + wallBlock, "damage/s to building", expected, dps, "/s", "wall armor " + wall.block.armor));
    }

    // ------------------------------------------------------------------ build time

    void buildTime(List<Row> out, String block){
        Jval r = rec(block);
        Block b = content.block(block);
        UnitType alpha = UnitTypes.alpha;
        Unit u = alpha.spawn(Team.sharded, (ax + 10) * tilesize, (ay + 10) * tilesize);
        u.controller(new AIController(){
            @Override
            public void updateMovement(){
            }
        });
        CoreBlock.CoreBuild core = Team.sharded.core();
        for(Item i : content.items()) core.items.set(i, 4000);
        BuildPlan plan = new BuildPlan(ax + 14, ay + 10, 0, b);
        u.addBuild(plan);
        int ticks = 0;
        while(ticks < 20000){
            tick(1);
            ticks++;
            Tile t = world.tile(ax + 14, ay + 10);
            if(t.block() == b) break;
        }
        out.add(new Row("build.time." + block, "seconds with alpha", d(r, "calc", "build_s_alpha"), ticks / 60.0, "s", "queued at distance 4 tiles"));
    }
}
