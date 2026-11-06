package mdb.worker.render;

import arc.graphics.*;
import arc.graphics.g2d.*;
import arc.graphics.gl.*;
import arc.math.geom.*;
import arc.math.*;

import java.util.*;

/**
 * A software {@link Batch}: the game's own draw code (Draw.rect, Fill, Lines, Block/Unit.draw ...) runs unchanged and its
 * sprites are rasterised into an int[] RGB framebuffer instead of being sent to OpenGL. It mirrors {@code SpriteBatch}:
 * with sorting on, requests are collected and flushed in (z, submission order); runnables ({@code Draw.draw(z, run)}) are
 * ordered with them. Shaders and projection matrices are ignored; world units map to pixels with {@code k = pixels per world unit}.
 */
public final class SoftBatch extends Batch{
    public final int width, height;
    public final int[] pixels; // 0xRRGGBB
    private final float ox, oy, k;

    private boolean sort, flushing;
    private final ArrayList<Req> requests = new ArrayList<>(4096);
    private int seq;
    private final Comparator<Req> order = (a, b) -> a.z != b.z ? Float.compare(a.z, b.z) : Integer.compare(a.seq, b.seq);

    public int spritesDrawn, spritesSkipped;

    private static final class Req{
        float z;
        int seq;
        Runnable run;
        SoftTexture tex;
        final float[] v = new float[24];
        Blending blending;
    }

    /** @param ox,oy world position (units) of the framebuffer's bottom-left corner; k pixels per world unit */
    public SoftBatch(int width, int height, float ox, float oy, float k, int background){
        this.width = width;
        this.height = height;
        this.ox = ox;
        this.oy = oy;
        this.k = k;
        this.pixels = new int[width * height];
        Arrays.fill(pixels, background);
    }

    public float pixelsPerUnit(){ return k; }

    // ---- Batch state: no GL, so nothing may flush behind our back

    @Override protected void setSort(boolean sort){
        if(this.sort != sort) flush();
        this.sort = sort;
    }

    @Override protected void setBlending(Blending blending){ this.blending = blending; }
    @Override protected void setShader(Shader shader, boolean apply){ customShader = shader; }
    @Override protected void setProjection(Mat projection){ projectionMatrix.set(projection); }
    @Override protected void setTransform(Mat transform){ transformMatrix.set(transform); }
    @Override protected void switchTexture(Texture texture){}
    @Override protected void discard(){ requests.clear(); }
    @Override public void dispose(){}

    // ---- drawing

    @Override
    protected void draw(Texture texture, float[] spriteVertices, int offset, int count){
        if(!(texture instanceof SoftTexture st)){
            spritesSkipped++;
            return;
        }
        for(int o = offset; o + 24 <= offset + count; o += 24){
            if(sort && !flushing){
                Req r = new Req();
                r.z = z;
                r.seq = seq++;
                r.tex = st;
                r.blending = blending;
                System.arraycopy(spriteVertices, o, r.v, 0, 24);
                requests.add(r);
            }else{
                raster(st, spriteVertices, o, blending);
            }
        }
    }

    private final float[] tmp = new float[24];

    @Override
    protected void draw(TextureRegion region, float x, float y, float originX, float originY, float width, float height, float rotation){
        if(!(region.texture instanceof SoftTexture)){
            spritesSkipped++;
            return;
        }
        float[] vertices = tmp;
        float u = region.u, v = region.v2, u2 = region.u2, v2 = region.v;
        float color = colorPacked, mix = mixColorPacked;
        float x1, y1, x2, y2, x3, y3, x4, y4;
        if(!Mathf.zero(rotation)){
            float worldOriginX = x + originX, worldOriginY = y + originY;
            float fx = -originX, fy = -originY, fx2 = width - originX, fy2 = height - originY;
            float cos = Mathf.cosDeg(rotation), sin = Mathf.sinDeg(rotation);
            x1 = cos * fx - sin * fy + worldOriginX;
            y1 = sin * fx + cos * fy + worldOriginY;
            x2 = cos * fx - sin * fy2 + worldOriginX;
            y2 = sin * fx + cos * fy2 + worldOriginY;
            x3 = cos * fx2 - sin * fy2 + worldOriginX;
            y3 = sin * fx2 + cos * fy2 + worldOriginY;
            x4 = x1 + (x3 - x2);
            y4 = y3 - (y2 - y1);
        }else{
            float fx2 = x + width, fy2 = y + height;
            x1 = x; y1 = y; x2 = x; y2 = fy2; x3 = fx2; y3 = fy2; x4 = fx2; y4 = y;
        }
        put(vertices, 0, x1, y1, color, u, v, mix);
        put(vertices, 6, x2, y2, color, u, v2, mix);
        put(vertices, 12, x3, y3, color, u2, v2, mix);
        put(vertices, 18, x4, y4, color, u2, v, mix);
        draw(region.texture, vertices, 0, 24);
    }

    private static void put(float[] a, int i, float x, float y, float c, float u, float v, float m){
        a[i] = x; a[i + 1] = y; a[i + 2] = c; a[i + 3] = u; a[i + 4] = v; a[i + 5] = m;
    }

    @Override
    protected void draw(Runnable request){
        if(sort && !flushing){
            Req r = new Req();
            r.z = z;
            r.seq = seq++;
            r.run = request;
            r.blending = blending;
            requests.add(r);
        }else{
            request.run();
        }
    }

    @Override
    protected void flush(){
        if(flushing || requests.isEmpty()) return;
        flushing = true;
        try{
            // new requests made while running (Draw.draw inside a runnable) are drawn immediately, so the list is stable
            ArrayList<Req> list = new ArrayList<>(requests);
            requests.clear();
            list.sort(order);
            Blending pre = blending;
            float preColor = colorPacked, preMix = mixColorPacked;
            for(Req r : list){
                blending = r.blending;
                if(r.run != null) r.run.run();
                else raster(r.tex, r.v, 0, r.blending);
            }
            blending = pre;
            colorPacked = preColor;
            mixColorPacked = preMix;
        }finally{
            flushing = false;
        }
        seq = 0;
    }

    // ---- rasteriser

    /** Multiplies the framebuffer by f(px, py) in [0,1] (used for block shadows and map darkness). */
    public interface Factor{ float at(float worldX, float worldY); }

    /** Draws black with alpha = alpha(worldX, worldY) over the whole framebuffer. */
    public void darken(Factor alpha){
        for(int j = 0; j < height; j++){
            float wy = oy + (height - (j + 0.5f)) / k;
            for(int i = 0; i < width; i++){
                float a = alpha.at(ox + (i + 0.5f) / k, wy);
                if(a <= 0.003f) continue;
                int c = pixels[j * width + i];
                float m = 1f - Math.min(1f, a);
                pixels[j * width + i] = (((int)((c >> 16 & 255) * m)) << 16) | (((int)((c >> 8 & 255) * m)) << 8) | (int)((c & 255) * m);
            }
        }
    }

    private final float[] X = new float[4], Y = new float[4], U = new float[4], V = new float[4];
    private final float[][] C = new float[4][4], M = new float[4][4];

    private void raster(SoftTexture tex, float[] v, int o, Blending bl){
        for(int i = 0; i < 4; i++){
            int p = o + i * 6;
            X[i] = (v[p] - ox) * k;
            Y[i] = height - (v[p + 1] - oy) * k;
            unpack(v[p + 2], C[i]);
            U[i] = v[p + 3];
            V[i] = v[p + 4];
            unpack(v[p + 5], M[i]);
        }
        float minX = Math.min(Math.min(X[0], X[1]), Math.min(X[2], X[3])), maxX = Math.max(Math.max(X[0], X[1]), Math.max(X[2], X[3]));
        float minY = Math.min(Math.min(Y[0], Y[1]), Math.min(Y[2], Y[3])), maxY = Math.max(Math.max(Y[0], Y[1]), Math.max(Y[2], Y[3]));
        int x0 = Math.max(0, (int)Math.floor(minX)), x1 = Math.min(width - 1, (int)Math.ceil(maxX));
        int y0 = Math.max(0, (int)Math.floor(minY)), y1 = Math.min(height - 1, (int)Math.ceil(maxY));
        if(x0 > x1 || y0 > y1 || Float.isNaN(minX) || Float.isNaN(minY)){
            spritesSkipped++;
            return;
        }
        spritesDrawn++;

        float tw = tex.width, th = tex.height;
        float minU = Math.min(Math.min(U[0], U[1]), Math.min(U[2], U[3])) * tw, maxU = Math.max(Math.max(U[0], U[1]), Math.max(U[2], U[3])) * tw;
        float minV = Math.min(Math.min(V[0], V[1]), Math.min(V[2], V[3])) * th, maxV = Math.max(Math.max(V[0], V[1]), Math.max(V[2], V[3])) * th;
        int rx, ry, rw, rh;
        if(maxU - minU < 0.5f){ rx = (int)Math.floor(minU); rw = 1; }else{ rx = Math.round(minU); rw = Math.max(1, Math.round(maxU) - rx); }
        if(maxV - minV < 0.5f){ ry = (int)Math.floor(minV); rh = 1; }else{ ry = Math.round(minV); rh = Math.max(1, Math.round(maxV) - ry); }
        rx = Mathf.clamp(rx, 0, (int)tw - 1);
        ry = Mathf.clamp(ry, 0, (int)th - 1);
        rw = Math.min(rw, (int)tw - rx);
        rh = Math.min(rh, (int)th - ry);

        // texels per pixel along the sprite edge -> mip level
        double pixArea = Math.abs((X[1] - X[0]) * (Y[3] - Y[0]) - (Y[1] - Y[0]) * (X[3] - X[0]));
        double texArea = Math.abs((U[1] - U[0]) * (V[3] - V[0]) - (V[1] - V[0]) * (U[3] - U[0])) * tw * th;
        int level = 0;
        if(pixArea > 1e-6 && texArea > 0){
            double ratio = Math.sqrt(texArea / pixArea);
            if(ratio > 1.0){
                level = (int)Math.floor(Math.log(ratio) / Math.log(2) + 0.02);
            }
            int maxLevel = 31 - Integer.numberOfLeadingZeros(Math.max(1, Math.min(rw, rh)));
            level = Mathf.clamp(level, 0, maxLevel);
        }
        SoftTexture.Mip mip = tex.mip(rx, ry, rw, rh, level);
        float inv = 1f / (1 << level);

        boolean additive = bl == Blending.additive;
        boolean disabled = bl == Blending.disabled;

        // two triangles (0,1,2) and (0,2,3); a pixel takes the first one that contains it
        float ax0 = X[0], ay0 = Y[0];
        float a1 = (X[1] - X[0]) * (Y[2] - Y[0]) - (Y[1] - Y[0]) * (X[2] - X[0]);
        float a2 = (X[2] - X[0]) * (Y[3] - Y[0]) - (Y[2] - Y[0]) * (X[3] - X[0]);
        float ia1 = Math.abs(a1) > 1e-9f ? 1f / a1 : 0f, ia2 = Math.abs(a2) > 1e-9f ? 1f / a2 : 0f;
        final float eps = -1e-4f;

        for(int py = y0; py <= y1; py++){
            float cy = py + 0.5f;
            for(int px = x0; px <= x1; px++){
                float cx = px + 0.5f;
                float l0, l1, l2;
                int ia, ib, ic;
                boolean in = false;
                l0 = l1 = l2 = 0;
                ia = 0; ib = 1; ic = 2;
                if(ia1 != 0f){
                    l1 = ((cx - ax0) * (Y[2] - ay0) - (cy - ay0) * (X[2] - ax0)) * ia1;
                    l2 = ((X[1] - ax0) * (cy - ay0) - (Y[1] - ay0) * (cx - ax0)) * ia1;
                    l0 = 1f - l1 - l2;
                    in = l0 >= eps && l1 >= eps && l2 >= eps;
                }
                if(!in && ia2 != 0f){
                    l1 = ((cx - ax0) * (Y[3] - ay0) - (cy - ay0) * (X[3] - ax0)) * ia2; // weight of vertex 2... see below
                    l2 = ((X[2] - ax0) * (cy - ay0) - (Y[2] - ay0) * (cx - ax0)) * ia2;
                    l0 = 1f - l1 - l2;
                    // triangle (0,2,3): l1 belongs to vertex 2, l2 to vertex 3
                    if(l0 >= eps && l1 >= eps && l2 >= eps){
                        in = true;
                        ia = 0; ib = 2; ic = 3;
                    }
                }
                if(!in) continue;

                float u = l0 * U[ia] + l1 * U[ib] + l2 * U[ic];
                float vv = l0 * V[ia] + l1 * V[ib] + l2 * V[ic];
                // sample the mip, bilinear, premultiplied
                float sx = (u * tw - rx) * inv - 0.5f, sy = (vv * th - ry) * inv - 0.5f;
                if(sx < 0) sx = 0; else if(sx > mip.w - 1) sx = mip.w - 1;
                if(sy < 0) sy = 0; else if(sy > mip.h - 1) sy = mip.h - 1;
                int ix = (int)sx, iy = (int)sy;
                float fx = sx - ix, fy = sy - iy;
                int jx = Math.min(ix + 1, mip.w - 1), jy = Math.min(iy + 1, mip.h - 1);
                byte[] d = mip.data;
                int p00 = (iy * mip.w + ix) * 4, p10 = (iy * mip.w + jx) * 4, p01 = (jy * mip.w + ix) * 4, p11 = (jy * mip.w + jx) * 4;
                float w00 = (1 - fx) * (1 - fy), w10 = fx * (1 - fy), w01 = (1 - fx) * fy, w11 = fx * fy;
                float ta = ((d[p00 + 3] & 255) * w00 + (d[p10 + 3] & 255) * w10 + (d[p01 + 3] & 255) * w01 + (d[p11 + 3] & 255) * w11) / 255f;
                if(ta <= 0.002f) continue;
                float tr = ((d[p00] & 255) * w00 + (d[p10] & 255) * w10 + (d[p01] & 255) * w01 + (d[p11] & 255) * w11) / 255f / ta;
                float tg = ((d[p00 + 1] & 255) * w00 + (d[p10 + 1] & 255) * w10 + (d[p01 + 1] & 255) * w01 + (d[p11 + 1] & 255) * w11) / 255f / ta;
                float tb = ((d[p00 + 2] & 255) * w00 + (d[p10 + 2] & 255) * w10 + (d[p01 + 2] & 255) * w01 + (d[p11 + 2] & 255) * w11) / 255f / ta;

                float cr = 0, cg = 0, cb = 0, ca = 0, mr = 0, mg = 0, mb = 0, ma = 0;
                for(int q = 0; q < 3; q++){
                    int idx = q == 0 ? ia : q == 1 ? ib : ic;
                    float w = q == 0 ? l0 : q == 1 ? l1 : l2;
                    cr += C[idx][0] * w; cg += C[idx][1] * w; cb += C[idx][2] * w; ca += C[idx][3] * w;
                    mr += M[idx][0] * w; mg += M[idx][1] * w; mb += M[idx][2] * w; ma += M[idx][3] * w;
                }
                // gl_FragColor = v_color * mix(c, vec4(mix.rgb, c.a), mix.a)
                if(ma > 0){
                    tr += (mr - tr) * ma;
                    tg += (mg - tg) * ma;
                    tb += (mb - tb) * ma;
                }
                float sa = ta * ca;
                float sr = tr * cr, sg = tg * cg, sb = tb * cb;
                int dst = py * width + px;
                int dc = pixels[dst];
                float dr = dc >> 16 & 255, dg = dc >> 8 & 255, db = dc & 255;
                if(disabled) sa = 1f;
                float rr, gg, bb;
                if(additive){
                    rr = dr + sr * 255f * sa;
                    gg = dg + sg * 255f * sa;
                    bb = db + sb * 255f * sa;
                }else{
                    rr = dr + (sr * 255f - dr) * sa;
                    gg = dg + (sg * 255f - dg) * sa;
                    bb = db + (sb * 255f - db) * sa;
                }
                pixels[dst] = (clamp255(rr) << 16) | (clamp255(gg) << 8) | clamp255(bb);
            }
        }
    }

    private static int clamp255(float f){
        int i = (int)(f + 0.5f);
        return i < 0 ? 0 : Math.min(i, 255);
    }

    private static void unpack(float packed, float[] out){
        int c = Color.floatToIntColor(packed);
        out[0] = (c & 255) / 255f;
        out[1] = (c >>> 8 & 255) / 255f;
        out[2] = (c >>> 16 & 255) / 255f;
        out[3] = (c >>> 24 & 255) / 255f;
    }
}
