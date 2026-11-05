package mdb.worker.net;

import mindustry.net.*;

/**
 * No-op connection for an in-process player. {@code NetServer.sync()} disconnects any player whose connection is null
 * or not connected, so this one reports connected and silently swallows every packet.
 */
public class LoopbackConnection extends NetConnection{
    public int sent;

    public LoopbackConnection(String address, String uuid){
        super(address);
        this.uuid = uuid;
        this.usid = uuid;
        this.hasConnected = true;
        this.hasBegunConnecting = true;
    }

    @Override
    public void send(Object object, boolean reliable){
        sent++;
    }

    @Override
    public void close(){}

    @Override
    public boolean isConnected(){
        return true;
    }
}
