package mdb.worker.spectate;

import mindustry.net.*;

/**
 * {@link ArcNetProvider} whose server-wide broadcasts can be switched off. The mirror mutes them while it fast-forwards for a seek:
 * the clients would otherwise receive entity/block snapshots and reliable calls (build finished, unit destroyed) of a world they
 * are not looking at, and the reliable ones would be replayed on the world they load afterwards. Direct sends to one connection
 * ({@code Call.x(con, ...)}, world streams, the seek progress text) are not affected.
 */
public class SpectateNetProvider extends ArcNetProvider{
    public static volatile boolean muted;

    @Override
    public void sendAllServer(Object object, boolean reliable){
        if(!muted) super.sendAllServer(object, reliable);
    }

    @Override
    public void sendAllServer(Object object, Iterable<NetConnection> connections, boolean reliable){
        if(!muted) super.sendAllServer(object, connections, reliable);
    }

    @Override
    public void sendExceptServer(NetConnection except, Object object, boolean reliable){
        if(!muted) super.sendExceptServer(except, object, reliable);
    }
}
