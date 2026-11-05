package mdb.worker;

import java.nio.*;
import java.nio.charset.*;
import java.security.*;

/** Streaming SHA-256 with typed, fixed-width, big-endian puts so hashes are stable across runs and platforms. */
public class Hasher{
    private final MessageDigest md;
    private final ByteBuffer buf = ByteBuffer.allocate(8192);

    public Hasher(){
        try{
            md = MessageDigest.getInstance("SHA-256");
        }catch(NoSuchAlgorithmException e){
            throw new IllegalStateException(e);
        }
    }

    private void room(int n){
        if(buf.remaining() < n) flush();
    }

    private void flush(){
        md.update(buf.array(), 0, buf.position());
        buf.clear();
    }

    public Hasher bool(boolean v){ room(1); buf.put((byte)(v ? 1 : 0)); return this; }
    public Hasher i8(int v){ room(1); buf.put((byte)v); return this; }
    public Hasher i32(int v){ room(4); buf.putInt(v); return this; }
    public Hasher i64(long v){ room(8); buf.putLong(v); return this; }
    public Hasher f32(float v){ room(4); buf.putInt(Float.floatToIntBits(v)); return this; }
    public Hasher f64(double v){ room(8); buf.putLong(Double.doubleToLongBits(v)); return this; }

    public Hasher str(String s){
        if(s == null) return i32(-1);
        byte[] b = s.getBytes(StandardCharsets.UTF_8);
        i32(b.length);
        for(byte x : b){
            room(1);
            buf.put(x);
        }
        return this;
    }

    /** Finishes and returns lowercase hex. The hasher must not be reused afterwards. */
    public String hex(){
        flush();
        byte[] d = md.digest();
        StringBuilder sb = new StringBuilder(d.length * 2);
        for(byte b : d) sb.append(Character.forDigit((b >> 4) & 15, 16)).append(Character.forDigit(b & 15, 16));
        return sb.toString();
    }
}
