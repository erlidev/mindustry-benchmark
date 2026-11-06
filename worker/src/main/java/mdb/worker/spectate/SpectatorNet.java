package mdb.worker.spectate;

import arc.*;
import arc.func.*;
import arc.struct.*;
import arc.util.*;
import mdb.worker.net.*;
import mindustry.entities.*;
import mindustry.game.*;
import mindustry.game.EventType.*;
import mindustry.gen.*;
import mindustry.net.*;
import mindustry.net.Administration.*;
import mindustry.net.Packets.*;

import java.lang.reflect.*;
import java.util.concurrent.atomic.*;

import static mindustry.Vars.*;

/**
 * Server-side rules for spectators on a real network provider (mirror and lobby):
 * <ul>
 *   <li>they join a team that has no core, so the engine spawns no unit for them;</li>
 *   <li>an action filter rejects every action a non-loopback (non-agent) player sends;</li>
 *   <li>chat reaches only spectators (the agents are in-process loopback players, never connections);</li>
 *   <li>a joining player's entity id comes from a separate range, so a spectator connecting or leaving never shifts the
 *       ids of the entities the replay creates (ids are part of the state hash).</li>
 * </ul>
 */
public class SpectatorNet{
    /** The team spectators play on: id 200 never holds a core, building or unit. */
    public static final Team TEAM = Team.get(200);
    /** Spectator player entities draw their ids from here, far above anything the simulation allocates. */
    public static final int ID_BASE = 1 << 29;

    public static final AtomicInteger rejectedActions = new AtomicInteger();
    public static volatile String lastRejected = "";

    private static int nextSpectatorId = ID_BASE;

    /** Called on the main thread after a spectator's client confirmed the world load / when one leaves. */
    public Cons<Player> onJoin = p -> {}, onLeave = p -> {};

    public static boolean isSpectator(Player p){
        return p != null && p.con != null && !(p.con instanceof LoopbackConnection);
    }

    /**
     * The players of all live network connections. Taken from the connections, not from {@code Groups.player}: a world reload
     * ({@code Engine.restore}) empties the entity groups and a client re-adds its player only after it loaded the new world and
     * confirmed, and a spectator in that window must not count as "gone" (the mirror would exit under it).
     */
    public static Seq<Player> spectators(){
        Seq<Player> out = new Seq<>();
        for(NetConnection c : net.getConnections()){
            Player p = c.player;
            if(p != null && c.isConnected() && !c.hasDisconnected && isSpectator(p)) out.add(p);
        }
        return out;
    }

    /** Opens the listening socket(s). Safe to call once per JVM. */
    public static void host(int port) throws java.io.IOException{
        net.host(port);
    }

    /** Stops answering LAN discovery (UDP) on this server; used by mirrors so only the lobby shows in the Join list. */
    public static void disableDiscovery(){
        try{
            Field f = ArcNetProvider.class.getDeclaredField("server");
            f.setAccessible(true);
            arc.net.Server server = (arc.net.Server)f.get(netProviderInstance());
            server.setDiscoveryHandler((address, handler) -> {});
        }catch(Throwable t){
            Log.warn("could not disable LAN discovery: @", t);
        }
    }

    private static ArcNetProvider netProviderInstance() throws Exception{
        Field f = Net.class.getDeclaredField("provider");
        f.setAccessible(true);
        return (ArcNetProvider)f.get(net);
    }

    /** Installs filters, team assignment, id isolation and join/leave events. Call after the first world is loaded. */
    public void install(){
        Administration.Config.strict.set(false);
        Administration.Config.showConnectMessages.set(false);
        Administration.Config.enableVotekick.set(false);
        Administration.Config.motd.set("off");
        Administration.Config.autoUpdate.set(false);
        Administration.Config.logging.set(false);

        reassign();

        netServer.admins.actionFilters.clear();
        netServer.admins.addActionFilter(action -> {
            if(action.player != null && action.player.con instanceof LoopbackConnection) return true;
            rejectedActions.incrementAndGet();
            lastRejected = action.type + " by " + (action.player == null ? "?" : action.player.plainName());
            return false;
        });
        netServer.admins.chatFilters.clear();
        netServer.admins.addChatFilter((player, message) -> isSpectator(player) ? message : null);

        isolateIds();

        Events.on(PlayerJoin.class, e -> {
            if(isSpectator(e.player)) onJoin.get(e.player);
        });
        Events.on(PlayerLeave.class, e -> {
            if(isSpectator(e.player)) onLeave.get(e.player);
        });
    }

    /** (Re)installs the team assigner; {@code PlayerManager.add} overwrites it every time an agent slot is added. */
    public void reassign(){
        netServer.assigner = (player, players) -> TEAM;
    }

    /**
     * Wraps the {@code ConnectPacket} handler so the {@code Player} it creates takes its id from {@link #ID_BASE} upward and
     * the shared counter ({@code EntityGroup.lastId}) is left exactly as it was.
     */
    @SuppressWarnings("unchecked")
    private static void isolateIds(){
        try{
            Field f = Net.class.getDeclaredField("serverListeners");
            f.setAccessible(true);
            ObjectMap<Class<?>, Cons2<NetConnection, Object>> listeners = (ObjectMap<Class<?>, Cons2<NetConnection, Object>>)f.get(net);
            Cons2<NetConnection, Object> original = listeners.get(ConnectPacket.class);
            if(original == null) throw new IllegalStateException("no ConnectPacket handler");
            Cons2<NetConnection, Object> disc = listeners.get(Disconnect.class);
            if(disc != null){
                listeners.put(Disconnect.class, (con, packet) -> {
                    Log.info("spectator @ disconnected (@)", con.player == null ? con.address : con.player.plainName(), ((Disconnect)packet).reason);
                    disc.get(con, packet);
                });
            }
            listeners.put(ConnectPacket.class, (con, packet) -> {
                int saved = EntityGroup.lastId;
                EntityGroup.lastId = nextSpectatorId++;
                try{
                    original.get(con, packet);
                }finally{
                    EntityGroup.lastId = saved;
                }
            });
        }catch(Throwable t){
            throw new IllegalStateException("could not isolate spectator entity ids: " + t, t);
        }
    }
}
