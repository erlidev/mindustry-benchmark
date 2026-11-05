package mdb.worker;

import arc.func.*;
import mindustry.net.*;
import mindustry.net.Net.*;
import mindustry.net.Packets.*;

import java.io.*;
import java.util.*;

/**
 * Network provider that opens no sockets and has no connections. The worker is in-process only; a loopback
 * provider for fake player connections can replace this later (milestone 2).
 */
public class StubNetProvider implements NetProvider{
    @Override public void connectClient(String ip, int port, Runnable success) throws IOException{
        throw new IOException("networking disabled in worker");
    }
    @Override public void sendClient(Object object, boolean reliable){}
    @Override public void disconnectClient(){}
    @Override public void discoverServers(Cons<Host> callback, Runnable done){ done.run(); }
    @Override public void pingHost(String address, int port, Cons<Host> valid, Cons<Exception> failed){
        failed.get(new IOException("networking disabled in worker"));
    }
    /** Hosting succeeds without opening a socket: it only flips {@code net.server()} on so handler validation runs. */
    @Override public void hostServer(int port) throws IOException{}
    @Override public Iterable<? extends NetConnection> getConnections(){ return Collections.emptyList(); }
    @Override public void closeServer(){}
}
