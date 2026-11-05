package mdb.worker;

import arc.util.serialization.*;

/** Typed access to a JSON-RPC params object, throwing {@code invalid_params} on bad input. */
public class Params{
    public final Jval obj;

    public Params(Jval obj){
        this.obj = obj == null || obj.isNull() ? Jval.newObject() : obj;
        if(!this.obj.isObject()) throw RpcException.invalidParams("params must be an object (named parameters)");
    }

    public boolean has(String name){
        Jval v = obj.get(name);
        return v != null && !v.isNull();
    }

    public Jval raw(String name){
        return has(name) ? obj.get(name) : null;
    }

    public String str(String name, String def){
        if(!has(name)) return def;
        Jval v = obj.get(name);
        if(!v.isString()) throw RpcException.invalidParams("'" + name + "' must be a string");
        return v.asString();
    }

    public String requireStr(String name){
        String s = str(name, null);
        if(s == null) throw RpcException.invalidParams("missing required parameter '" + name + "'");
        return s;
    }

    public long integer(String name, long def){
        if(!has(name)) return def;
        Jval v = obj.get(name);
        if(!v.isNumber()) throw RpcException.invalidParams("'" + name + "' must be a number");
        double d = v.asDouble();
        if(d != Math.rint(d)) throw RpcException.invalidParams("'" + name + "' must be an integer");
        return (long)d;
    }

    public boolean bool(String name, boolean def){
        if(!has(name)) return def;
        Jval v = obj.get(name);
        if(!v.isBoolean()) throw RpcException.invalidParams("'" + name + "' must be a boolean");
        return v.asBool();
    }

    public Jval object(String name){
        if(!has(name)) return null;
        Jval v = obj.get(name);
        if(!v.isObject()) throw RpcException.invalidParams("'" + name + "' must be an object");
        return v;
    }
}
