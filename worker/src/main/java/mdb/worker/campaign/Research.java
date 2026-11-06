package mdb.worker.campaign;

import arc.struct.*;
import arc.util.serialization.*;
import mdb.worker.*;
import mindustry.content.*;
import mindustry.content.TechTree.*;
import mindustry.ctype.*;
import mindustry.game.EventType.*;
import mindustry.type.*;
import arc.util.Nullable;

import static mindustry.Vars.*;

/**
 * Research spending: a port of {@code ResearchDialog} ({@code rebuildItems}, {@code canSpend}, {@code spend}, {@code unlock},
 * ui/dialogs/ResearchDialog.java:212-299,551-625). The pool is every sector with a base that is not frozen (the played
 * sector counts its core items); costs are paid proportionally from the other sectors first and from the played sector
 * last; a partial payment stays in settings ({@code req-<node>-<item>}).
 *
 * <p>Deviation: the engine keeps the per-sector item caches in an {@code ObjectMap<Sector, ItemSeq>} whose iteration order
 * follows identity hash codes (different per JVM); here sectors are visited in id order so replays are exact.
 */
public final class Research{
    private Research(){}

    public static Seq<TechNode> serpuloNodes(){
        Seq<TechNode> out = new Seq<>();
        if(Planets.serpulo.techTree != null) Planets.serpulo.techTree.each(out::add);
        return out;
    }

    public static @Nullable TechNode find(String name){
        for(TechNode n : serpuloNodes()){
            if(n.content.name.equals(name)) return n;
        }
        return null;
    }

    /** Sectors that contribute items to research. */
    static Seq<Sector> pool(){
        Seq<Sector> out = new Seq<>();
        for(Sector s : Planets.serpulo.sectors){
            if(s.hasBase() && !s.isFrozen()) out.add(s);
        }
        return out;
    }

    /** Pooled item amounts (negative amounts count as 0, like the dialog). */
    public static ItemSeq pooled(){
        ItemSeq total = new ItemSeq();
        for(Sector s : pool()){
            s.items().each((item, amount) -> total.add(item, Math.max(amount, 0)));
        }
        return total;
    }

    /** Names of the researchable nodes whose remaining cost the pool covers completely (the {@code research_affordable} wait condition). */
    public static java.util.Set<String> affordableNodes(){
        java.util.Set<String> out = new java.util.TreeSet<>();
        ItemSeq pooled = pooled();
        for(TechNode n : serpuloNodes()){
            if(n.requirements.length == 0 || !researchable(n)) continue;
            boolean ok = true;
            for(int i = 0; i < n.requirements.length && ok; i++){
                ok = pooled.get(n.requirements[i].item) >= n.requirements[i].amount - n.finishedRequirements[i].amount;
            }
            if(ok) out.add(n.content.name);
        }
        return out;
    }

    /** Dialog rule {@code selectable}: already unlocked or every objective complete. */
    public static boolean selectable(TechNode node){
        return node.content.unlockedHost() || !node.objectives.contains(o -> !o.complete());
    }

    public static boolean parentUnlocked(TechNode node){
        return node.parent == null || node.parent.content.unlockedHost();
    }

    public static Seq<String> missingObjectives(TechNode node){
        Seq<String> out = new Seq<>();
        for(var o : node.objectives) if(!o.complete()) out.add(o.toString());
        return out;
    }

    public static boolean researchable(TechNode node){
        return !node.content.unlockedHost() && parentUnlocked(node) && selectable(node);
    }

    /** Removes {@code amount} of {@code item} from the pool the way {@code ResearchDialog.rebuildItems} does. */
    private static void removeFromPool(Item item, int amount, ObjectMap<Sector, ItemSeq> cache, Seq<Sector> order, ItemSeq pooled, Sector cur){
        double percentage = (double)amount / Math.max(pooled.get(item) - (cur != null && cache.get(cur) != null ? cache.get(cur).get(item) : 0), 1);
        int[] counter = {amount};
        for(Sector sector : order){
            ItemSeq seq = cache.get(sector);
            if(counter[0] == 0 || sector == cur) continue;
            int available = seq.get(item);
            if(available <= 0) continue;
            int toRemove = Math.min(counter[0], Math.min((int)Math.ceil(percentage * available), available));
            sector.removeItem(item, toRemove);
            seq.remove(item, toRemove);
            counter[0] -= toRemove;
        }
        if(counter[0] > 0 && cur != null){
            ItemSeq seq = cache.get(cur);
            if(seq != null){
                int toRemove = Math.min(seq.get(item), counter[0]);
                cur.removeItem(item, toRemove);
                seq.remove(item, toRemove);
                counter[0] -= toRemove;
            }
        }
        pooled.add(item, -amount);
    }

    public static final class Result{
        public final ObjectIntMap<Item> spent = new ObjectIntMap<>();
        public boolean unlocked;
    }

    /**
     * {@code ResearchDialog.canSpend} + {@code spend}. Throws {@code not_researchable} / {@code insufficient_resources}.
     */
    public static Result research(TechNode node){
        UnlockableContent c = node.content;
        if(c.unlockedHost()) throw RpcException.app("already_researched", c.name + " is already researched");
        if(!parentUnlocked(node)) throw RpcException.app("not_researchable", c.name + " needs " + node.parent.content.name + " researched first");
        if(!selectable(node)) throw RpcException.app("not_researchable", c.name + " needs: " + String.join("; ", missingObjectives(node)));

        ItemSeq pooled = pooled();
        boolean any = node.requirements.length == 0;
        for(int i = 0; i < node.requirements.length && !any; i++){
            if(node.finishedRequirements[i].amount < node.requirements[i].amount && pooled.has(node.requirements[i].item)) any = true;
        }
        if(!any){
            Seq<String> need = new Seq<>();
            for(int i = 0; i < node.requirements.length; i++){
                int left = node.requirements[i].amount - node.finishedRequirements[i].amount;
                if(left > 0) need.add(left + " " + node.requirements[i].item.name + " (pool has " + pooled.get(node.requirements[i].item) + ")");
            }
            throw RpcException.app("insufficient_resources", "nothing to spend on " + c.name + ": still needs " + String.join(", ", need));
        }

        Seq<Sector> order = pool();
        ObjectMap<Sector, ItemSeq> cache = new ObjectMap<>();
        for(Sector s : order) cache.put(s, s.items());
        Sector cur = Campaign.currentSector();
        Result res = new Result();
        boolean complete = true;
        for(int i = 0; i < node.requirements.length; i++){
            ItemStack req = node.requirements[i];
            ItemStack done = node.finishedRequirements[i];
            int used = Math.max(Math.min(req.amount - done.amount, pooled.get(req.item)), 0);
            if(used > 0) removeFromPool(req.item, used, cache, order, pooled, cur);
            done.amount += used;
            if(used > 0) res.spent.put(req.item, used);
            if(done.amount < req.amount) complete = false;
        }
        if(complete){
            unlock(node);
            res.unlocked = true;
        }
        node.save();
        return res;
    }

    /** {@code ResearchDialog.unlock}: unlocks the content and, as in multiplayer, its ancestors. */
    static void unlock(TechNode node){
        node.content.unlock();
        for(TechNode p = node.parent; p != null; p = p.parent) p.content.unlock();
        arc.Events.fire(new ResearchEvent(node.content));
        Campaign.checkAutoUnlocks();
    }
}
