package mdb.worker;

import arc.func.*;
import arc.struct.*;
import mindustry.ai.*;
import mindustry.ctype.*;
import mindustry.game.*;
import mindustry.type.*;
import mindustry.world.*;
import mdb.worker.actions.*;

import java.util.*;

import static mindustry.Vars.*;

/**
 * Content name resolution: internal names and English names, case-insensitive, with {@code did_you_mean}
 * suggestions on a miss. All lookups throw {@link ActionError} with code {@code unknown_<kind>}.
 */
public final class Names{
    private Names(){}

    private static String norm(String s){
        StringBuilder b = new StringBuilder();
        for(char c : s.trim().toLowerCase(Locale.ROOT).toCharArray()){
            if(c == ' ' || c == '_') b.append('-');
            else if(Character.isLetterOrDigit(c) || c == '-') b.append(c);
        }
        return b.toString();
    }

    private static <T extends MappableContent> T resolve(String kind, Seq<T> all, Func<T, String> english, String input){
        if(input == null || input.isBlank()) throw new ActionError("unknown_" + kind, "missing " + kind + " name");
        String n = norm(input);
        for(T t : all){
            if(norm(t.name).equals(n)) return t;
        }
        for(T t : all){
            String e = english.get(t);
            if(e != null && norm(e).equals(n)) return t;
        }
        // suggestions
        Seq<String> sugg = suggest(all, english, n);
        ActionError err = new ActionError("unknown_" + kind, "no " + kind + " named '" + input + "'" + (sugg.isEmpty() ? "" : "; did you mean " + String.join(", ", sugg) + "?"));
        if(!sugg.isEmpty()) err.with("did_you_mean", Jx.strs(sugg));
        throw err;
    }

    private static <T extends MappableContent> Seq<String> suggest(Seq<T> all, Func<T, String> english, String n){
        Seq<T> sorted = new Seq<>(all);
        ObjectIntMap<T> score = new ObjectIntMap<>();
        for(T t : all){
            String a = norm(t.name), e = english.get(t) == null ? a : norm(english.get(t));
            int d = Math.min(dist(a, n), dist(e, n));
            if(a.contains(n) || n.contains(a) || e.contains(n)) d = Math.min(d, 1);
            score.put(t, d);
        }
        sorted.sort((x, y) -> {
            int c = Integer.compare(score.get(x, 99), score.get(y, 99));
            return c != 0 ? c : x.name.compareTo(y.name);
        });
        Seq<String> out = new Seq<>();
        int limit = Math.max(2, n.length() / 3);
        for(T t : sorted){
            if(out.size >= 5 || score.get(t, 99) > limit) break;
            out.add(t.name);
        }
        return out;
    }

    /** Closest strings to {@code input} from a candidate list (edit distance / substring), best first. */
    public static Seq<String> closest(Iterable<String> candidates, String input){
        String n = input.toLowerCase(Locale.ROOT);
        Seq<String> all = new Seq<>();
        for(String c : candidates) all.add(c);
        ObjectIntMap<String> score = new ObjectIntMap<>();
        for(String c : all){
            String lc = c.toLowerCase(Locale.ROOT);
            int d = dist(lc, n);
            if(lc.contains(n) || n.contains(lc)) d = Math.min(d, 1);
            score.put(c, d);
        }
        all.sort((x, y) -> {
            int cmp = Integer.compare(score.get(x, 99), score.get(y, 99));
            return cmp != 0 ? cmp : x.compareTo(y);
        });
        Seq<String> out = new Seq<>();
        int limit = Math.max(2, n.length() / 3);
        for(String c : all){
            if(out.size >= 5 || score.get(c, 99) > limit) break;
            out.add(c);
        }
        return out;
    }

    private static int dist(String a, String b){
        int[] prev = new int[b.length() + 1], cur = new int[b.length() + 1];
        for(int j = 0; j <= b.length(); j++) prev[j] = j;
        for(int i = 1; i <= a.length(); i++){
            cur[0] = i;
            for(int j = 1; j <= b.length(); j++){
                int c = a.charAt(i - 1) == b.charAt(j - 1) ? 0 : 1;
                cur[j] = Math.min(Math.min(cur[j - 1] + 1, prev[j] + 1), prev[j - 1] + c);
            }
            int[] t = prev; prev = cur; cur = t;
        }
        return prev[b.length()];
    }

    private static String localized(UnlockableContent c){
        return c.localizedName;
    }

    public static Block block(String s){
        return resolve("block", content.blocks(), Names::localized, s);
    }

    public static Item item(String s){
        return resolve("item", content.items(), Names::localized, s);
    }

    public static Liquid liquid(String s){
        return resolve("liquid", content.liquids(), Names::localized, s);
    }

    public static UnitType unit(String s){
        return resolve("unit", content.units(), Names::localized, s);
    }

    public static UnitCommand command(String s){
        return resolve("command", content.unitCommands(), c -> c.localized(), s);
    }

    public static UnitStance stance(String s){
        return resolve("stance", content.unitStances(), c -> c.localized(), s);
    }

    /** Teams by name (sharded, crux, ...) or numeric id. */
    public static Team team(String s){
        if(s == null) throw new ActionError("unknown_team", "missing team");
        for(Team t : Team.all){
            if(t.name.equalsIgnoreCase(s.trim())) return t;
        }
        try{
            int id = Integer.parseInt(s.trim());
            if(id >= 0 && id < Team.all.length) return Team.get(id);
        }catch(NumberFormatException ignored){}
        Seq<String> names = new Seq<>();
        for(int i = 0; i < 6; i++) names.add(Team.all[i].name);
        throw new ActionError("unknown_team", "no team '" + s + "'; base teams: " + String.join(", ", names)).with("did_you_mean", Jx.strs(names));
    }

    /** Any content of the given kind by exact internal name, or null. */
    public static boolean isKnownBlock(String s){
        try{
            block(s);
            return true;
        }catch(ActionError e){
            return false;
        }
    }
}
