package mdb.worker;

/** An error reported to the RPC caller. {@code code} is the JSON-RPC numeric code; {@code name} the stable string code. */
public class RpcException extends RuntimeException{
    public static final int PARSE_ERROR = -32700, INVALID_REQUEST = -32600, METHOD_NOT_FOUND = -32601,
        INVALID_PARAMS = -32602, INTERNAL_ERROR = -32603;
    /** Application errors live in the JSON-RPC server-error range -32000..-32099. */
    public static final int APP_ERROR = -32000;

    public final int code;
    public final String name;

    public RpcException(int code, String name, String message){
        super(message);
        this.code = code;
        this.name = name;
    }

    public static RpcException invalidParams(String message){
        return new RpcException(INVALID_PARAMS, "invalid_params", message);
    }

    /** Application error with a stable string code (see docs/worker-rpc.md). */
    public static RpcException app(String name, String message){
        return new RpcException(APP_ERROR, name, message);
    }
}
