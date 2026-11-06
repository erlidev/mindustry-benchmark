package mdb.worker;

import arc.struct.*;
import arc.util.*;
import arc.util.serialization.*;
import arc.util.serialization.Jval.*;

import java.io.*;
import java.nio.charset.*;

/**
 * Newline-delimited JSON-RPC 2.0 over stdio. One request per line on stdin, one response per line on stdout.
 * Everything else (logs) goes to stderr. Requests are handled strictly one at a time on the calling thread,
 * which is also the engine's "main" thread.
 *
 * <p>Adding a method: {@code rpc.register("name", params -> result)}. See {@link CoreMethods} for examples; other
 * modules should expose a static {@code register(Rpc, Engine)} and be wired up in {@link Main}.
 */
public class Rpc{
    /** A method implementation. Return a result Jval (null means JSON null); throw {@link RpcException} for errors. */
    @FunctionalInterface
    public interface Handler{
        Jval handle(Params params) throws Exception;
    }

    private final OrderedMap<String, Handler> methods = new OrderedMap<>();
    private final PrintStream out;
    private volatile boolean stop;

    public Rpc(PrintStream out){
        this.out = out;
    }

    public void register(String name, Handler handler){
        if(methods.containsKey(name)) throw new IllegalStateException("duplicate RPC method " + name);
        methods.put(name, handler);
    }

    public Seq<String> methodNames(){
        return methods.orderedKeys();
    }

    /** Calls a registered method in-process (same thread, no JSON-RPC framing); used by the spectator mirror. */
    public Jval call(String method, Jval params) throws Exception{
        Handler h = methods.get(method);
        if(h == null) throw new RpcException(RpcException.METHOD_NOT_FOUND, "method_not_found", "unknown method '" + method + "'");
        return h.handle(new Params(params));
    }

    public void requestStop(){
        stop = true;
    }

    /** Reads requests until EOF or {@link #requestStop()} (the stop takes effect after the current response is written). */
    public void serve(InputStream in) throws IOException{
        BufferedReader reader = new BufferedReader(new InputStreamReader(in, StandardCharsets.UTF_8));
        String line;
        while(!stop && (line = reader.readLine()) != null){
            if(line.isBlank()) continue;
            String response = handleLine(line);
            if(response != null){
                out.print(response);
                out.print('\n');
                out.flush();
            }
        }
    }

    /** Handles one request line; returns the response line, or null for notifications. */
    String handleLine(String line){
        Jval id = null;
        try{
            Jval req;
            try{
                req = Jval.read(line);
            }catch(RuntimeException e){
                return error(null, RpcException.PARSE_ERROR, "parse_error", "invalid JSON: " + e.getMessage());
            }
            if(!req.isObject()) return error(null, RpcException.INVALID_REQUEST, "invalid_request", "request must be an object");
            id = req.get("id");
            Jval method = req.get("method");
            if(method == null || !method.isString()) return error(id, RpcException.INVALID_REQUEST, "invalid_request", "missing 'method'");
            boolean notification = id == null;

            Handler handler = methods.get(method.asString());
            if(handler == null){
                return notification ? null : error(id, RpcException.METHOD_NOT_FOUND, "method_not_found", "unknown method '" + method.asString() + "'");
            }
            Jval result;
            try{
                result = handler.handle(new Params(req.get("params")));
            }catch(RpcException e){
                return notification ? null : error(id, e.code, e.name, e.getMessage());
            }catch(Throwable t){
                Log.err("RPC method '@' failed", method.asString());
                Log.err(t);
                return notification ? null : error(id, RpcException.INTERNAL_ERROR, "internal_error", t.getClass().getSimpleName() + ": " + t.getMessage());
            }
            if(notification) return null;
            Jval res = Jval.newObject();
            res.add("jsonrpc", "2.0");
            res.add("id", id);
            res.add("result", result == null ? Jval.NULL : result);
            return res.toString(Jformat.plain);
        }catch(Throwable t){
            Log.err(t);
            return error(id, RpcException.INTERNAL_ERROR, "internal_error", String.valueOf(t));
        }
    }

    private static String error(Jval id, int code, String name, String message){
        Jval res = Jval.newObject();
        res.add("jsonrpc", "2.0");
        res.add("id", id == null ? Jval.NULL : id);
        Jval err = Jval.newObject();
        err.put("code", code);
        err.put("message", message == null ? name : message);
        Jval data = Jval.newObject();
        data.put("code", name);
        err.add("data", data);
        res.add("error", err);
        return res.toString(Jformat.plain);
    }
}
