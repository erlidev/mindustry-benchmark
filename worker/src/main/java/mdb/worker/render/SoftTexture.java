package mdb.worker.render;

import arc.files.*;
import arc.graphics.*;
import arc.util.*;

import javax.imageio.*;
import java.awt.image.*;
import java.io.*;
import java.util.*;

/**
 * An atlas page without an OpenGL texture: it only knows its PNG file and decodes it (lazily, once) into RGBA bytes.
 * {@link SoftBatch} samples these pages through per-region box-filtered mip levels.
 */
public final class SoftTexture extends Texture{
    private final Fi file;
    private byte[] rgba; // straight alpha, R G B A
    private final HashMap<Long, Mip> mips = new HashMap<>();
    public final int index;

    /** A box-filtered copy of one atlas region, premultiplied alpha, RGBA bytes. */
    static final class Mip{
        final int w, h;
        final byte[] data;

        Mip(int w, int h, byte[] data){
            this.w = w;
            this.h = h;
            this.data = data;
        }
    }

    public SoftTexture(Fi file, int w, int h, int index){
        super();
        this.file = file;
        this.width = w;
        this.height = h;
        this.index = index;
    }

    // no GL: everything that would bind or configure a GL texture is a no-op
    @Override public void bind(){}
    @Override public void bind(int unit){}
    @Override public void setFilter(TextureFilter min, TextureFilter mag){}
    @Override public void setFilter(TextureFilter filter){}
    @Override public void setWrap(TextureWrap u, TextureWrap v){}
    @Override public void setWrap(TextureWrap wrap){}
    @Override public void dispose(){ rgba = null; mips.clear(); }
    @Override public boolean isDisposed(){ return false; }
    @Override public int getDepth(){ return 0; }
    @Override public String toString(){ return "SoftTexture(" + file.name() + ")"; }

    private synchronized void load(){
        if(rgba != null) return;
        try(InputStream in = new BufferedInputStream(file.read(), 1 << 16)){
            BufferedImage img = ImageIO.read(in);
            if(img == null) throw new IOException("not a PNG: " + file);
            if(img.getWidth() != width || img.getHeight() != height){
                throw new IOException("atlas page " + file + " is " + img.getWidth() + "x" + img.getHeight() + ", expected " + width + "x" + height);
            }
            if(img.getType() != BufferedImage.TYPE_4BYTE_ABGR){
                BufferedImage conv = new BufferedImage(width, height, BufferedImage.TYPE_4BYTE_ABGR);
                var g = conv.createGraphics();
                g.setComposite(java.awt.AlphaComposite.Src);
                g.drawImage(img, 0, 0, null);
                g.dispose();
                img = conv;
            }
            byte[] abgr = ((DataBufferByte)img.getRaster().getDataBuffer()).getData();
            // reorder in place: A B G R -> R G B A
            for(int i = 0; i < abgr.length; i += 4){
                byte a = abgr[i], b = abgr[i + 1], g = abgr[i + 2], r = abgr[i + 3];
                abgr[i] = r;
                abgr[i + 1] = g;
                abgr[i + 2] = b;
                abgr[i + 3] = a;
            }
            rgba = abgr;
        }catch(IOException e){
            throw new UncheckedIOException(e);
        }
    }

    /** The region (x, y, w, h in page pixels, y down) reduced by 2^level, premultiplied. Cached. */
    Mip mip(int x, int y, int w, int h, int level){
        long key = ((((long)x * 8192 + y) * 8192 + w) * 8192 + h) * 8 + level;
        Mip m = mips.get(key);
        if(m != null) return m;
        load();
        Mip base;
        if(level == 0){
            byte[] d = new byte[w * h * 4];
            for(int j = 0; j < h; j++){
                int src = ((y + j) * width + x) * 4, dst = j * w * 4;
                for(int i = 0; i < w; i++){
                    int a = rgba[src + 3] & 0xff;
                    d[dst] = (byte)(((rgba[src] & 0xff) * a + 127) / 255);
                    d[dst + 1] = (byte)(((rgba[src + 1] & 0xff) * a + 127) / 255);
                    d[dst + 2] = (byte)(((rgba[src + 2] & 0xff) * a + 127) / 255);
                    d[dst + 3] = (byte)a;
                    src += 4;
                    dst += 4;
                }
            }
            base = new Mip(w, h, d);
        }else{
            Mip prev = mip(x, y, w, h, level - 1);
            int nw = Math.max(1, (prev.w + 1) / 2), nh = Math.max(1, (prev.h + 1) / 2);
            byte[] d = new byte[nw * nh * 4];
            for(int j = 0; j < nh; j++){
                for(int i = 0; i < nw; i++){
                    int i0 = Math.min(i * 2, prev.w - 1), i1 = Math.min(i * 2 + 1, prev.w - 1);
                    int j0 = Math.min(j * 2, prev.h - 1), j1 = Math.min(j * 2 + 1, prev.h - 1);
                    for(int c = 0; c < 4; c++){
                        int s = (prev.data[(j0 * prev.w + i0) * 4 + c] & 0xff) + (prev.data[(j0 * prev.w + i1) * 4 + c] & 0xff)
                            + (prev.data[(j1 * prev.w + i0) * 4 + c] & 0xff) + (prev.data[(j1 * prev.w + i1) * 4 + c] & 0xff);
                        d[(j * nw + i) * 4 + c] = (byte)((s + 2) / 4);
                    }
                }
            }
            base = new Mip(nw, nh, d);
        }
        mips.put(key, base);
        return base;
    }
}
