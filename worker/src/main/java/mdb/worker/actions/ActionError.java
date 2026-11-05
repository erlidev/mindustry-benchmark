package mdb.worker.actions;

import arc.util.serialization.*;
import mdb.worker.*;

/** A rejected action. {@code code} is a stable string (invalid_placement, insufficient_resources, ...). */
public class ActionError extends RuntimeException{
    public final String code;
    /** Extra fields merged into the per-action result (reason, did_you_mean, need, have, ...). */
    public final Jval extra = Jval.newObject();

    public ActionError(String code, String message){
        super(message);
        this.code = code;
    }

    public ActionError with(String key, Object value){
        if(value != null) extra.add(key, Jx.of(value));
        return this;
    }

    @Override
    public synchronized Throwable fillInStackTrace(){
        return this;
    }
}
