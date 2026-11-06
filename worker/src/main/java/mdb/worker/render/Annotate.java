package mdb.worker.render;

import java.awt.*;
import java.awt.geom.*;
import java.awt.image.*;
import java.util.*;
import java.util.List;

/**
 * Draws the non-game overlays on the finished frame: highlight markers, tile grid and the coordinate ruler. Text is a built-in
 * 3x5 digit font (no AWT fonts, so it works on a bare JRE). All geometry is given in world units and mapped like the game
 * view: x to the right, y up (image rows run from high y to low y).
 */
final class Annotate{
    private Annotate(){}

    static final int GUTTER_LEFT = 28, GUTTER_BOTTOM = 14;

    /** Highlight palette: distinct from the game's own greens, browns and greys. */
    static final String[] COLOR_NAMES = {"magenta", "cyan", "yellow", "lime", "orange", "white", "red", "blue"};
    static final int[] COLORS = {0xff30ff, 0x20f0ff, 0xffee00, 0x60ff40, 0xff8800, 0xffffff, 0xff3030, 0x4080ff};

    enum Shape{ rect, ring, tile, cross, line, disc }

    /** One thing to outline. Coordinates in world units (tiles * 8); tile shapes use tile coordinates. */
    static final class Marker{
        Shape shape;
        float x, y, w, h, r;
        float[] pts; // line: x0,y0,x1,y1,...

        static Marker rect(float cx, float cy, float w, float h){ Marker m = new Marker(); m.shape = Shape.rect; m.x = cx; m.y = cy; m.w = w; m.h = h; return m; }
        static Marker ring(float cx, float cy, float r){ Marker m = new Marker(); m.shape = Shape.ring; m.x = cx; m.y = cy; m.r = r; return m; }
        static Marker disc(float cx, float cy, float r){ Marker m = new Marker(); m.shape = Shape.disc; m.x = cx; m.y = cy; m.r = r; return m; }
        static Marker tile(int tx, int ty){ Marker m = new Marker(); m.shape = Shape.tile; m.x = tx * 8f; m.y = ty * 8f; return m; }
        static Marker cross(float cx, float cy){ Marker m = new Marker(); m.shape = Shape.cross; m.x = cx; m.y = cy; return m; }
        static Marker line(float[] pts){ Marker m = new Marker(); m.shape = Shape.line; m.pts = pts; return m; }
    }

    static final class Layer{
        int color, id;
        String label;
        List<Marker> markers = new ArrayList<>();
        boolean numbered = true;
    }

    /** View geometry: the game frame covers tiles [x0, x0+w) x [y0, y0+h) at {@code s} pixels per tile. */
    static final class View{
        int x0, y0, w, h, s;
        float ox() { return x0 * 8f - 4f; }
        float oy() { return y0 * 8f - 4f; }
        float k() { return s / 8f; }
    }

    static BufferedImage compose(int[] frame, View v, List<Layer> layers, int gridStep){
        int fw = v.w * v.s, fh = v.h * v.s;
        int iw = GUTTER_LEFT + fw, ih = fh + GUTTER_BOTTOM;
        BufferedImage img = new BufferedImage(iw, ih, BufferedImage.TYPE_INT_RGB);
        Graphics2D g = img.createGraphics();
        g.setColor(new Color(0x15151a));
        g.fillRect(0, 0, iw, ih);
        img.setRGB(GUTTER_LEFT, 0, fw, fh, frame, 0, fw);
        g.setRenderingHint(RenderingHints.KEY_ANTIALIASING, RenderingHints.VALUE_ANTIALIAS_ON);
        g.setRenderingHint(RenderingHints.KEY_STROKE_CONTROL, RenderingHints.VALUE_STROKE_PURE);
        g.setClip(GUTTER_LEFT, 0, fw, fh);

        if(gridStep > 0) drawGrid(g, v, gridStep);
        float lw = v.s >= 16 ? 2.2f : 1.6f;
        for(Layer l : layers) drawLayer(g, img, v, l, lw);
        g.setClip(null);
        drawRuler(g, img, v);
        g.dispose();
        return img;
    }

    private static float px(View v, float wx){ return GUTTER_LEFT + (wx - v.ox()) * v.k(); }
    private static float py(View v, float wy){ return v.h * v.s - (wy - v.oy()) * v.k(); }

    // ---------------------------------------------------------------- grid and ruler

    /** Tick/label step in tiles so that labels are at least ~40 px apart. */
    static int labelStep(int scale){
        int[] steps = {1, 2, 4, 5, 8, 10, 16, 20, 25, 50};
        for(int st : steps) if(st * scale >= 36) return st;
        return 50;
    }

    private static void drawGrid(Graphics2D g, View v, int step){
        g.setStroke(new BasicStroke(1f));
        // dark line with a light twin one pixel over: readable on snow and on dark rock alike
        for(int pass = 0; pass < 2; pass++){
            g.setColor(pass == 0 ? new Color(0, 0, 0, 150) : new Color(255, 255, 255, 110));
            float d = pass;
            for(int tx = v.x0; tx < v.x0 + v.w; tx++){
                if(tx % step != 0) continue;
                float x = (int)(GUTTER_LEFT + (tx - v.x0 + 0.5f) * v.s) + 0.5f + d;
                g.draw(new Line2D.Float(x, 0, x, v.h * v.s));
            }
            for(int ty = v.y0; ty < v.y0 + v.h; ty++){
                if(ty % step != 0) continue;
                float y = (int)(v.h * v.s - (ty - v.y0 + 0.5f) * v.s) + 0.5f + d;
                g.draw(new Line2D.Float(GUTTER_LEFT, y, GUTTER_LEFT + v.w * v.s, y));
            }
        }
    }

    private static void drawRuler(Graphics2D g, BufferedImage img, View v){
        int step = labelStep(v.s);
        g.setColor(new Color(0xc8c8d0));
        for(int tx = v.x0; tx < v.x0 + v.w; tx++){
            if(tx % step != 0) continue;
            int x = GUTTER_LEFT + (int)((tx - v.x0 + 0.5f) * v.s);
            g.fillRect(x, v.h * v.s, 1, 3);
            String t = Integer.toString(tx);
            text(img, t, x - textWidth(t, 1) / 2, v.h * v.s + 6, 0xc8c8d0, 1);
        }
        for(int ty = v.y0; ty < v.y0 + v.h; ty++){
            if(ty % step != 0) continue;
            int y = v.h * v.s - (int)((ty - v.y0 + 0.5f) * v.s);
            g.fillRect(GUTTER_LEFT - 3, y, 3, 1);
            String t = Integer.toString(ty);
            text(img, t, GUTTER_LEFT - 5 - textWidth(t, 1), y - 2, 0xc8c8d0, 1);
        }
    }

    // ---------------------------------------------------------------- markers

    private static void drawLayer(Graphics2D g, BufferedImage img, View v, Layer l, float lw){
        Color c = new Color(l.color);
        Color dark = new Color(0, 0, 0, 160);
        int n = 0;
        for(Marker m : l.markers){
            n++;
            float cx = px(v, m.x), cy = py(v, m.y);
            float tilePx = v.s;
            float lx = cx, ly = cy; // where the index number goes
            switch(m.shape){
                case rect -> {
                    float w = m.w * v.k(), h = m.h * v.k();
                    Rectangle2D.Float r = new Rectangle2D.Float(cx - w / 2f - 1, cy - h / 2f - 1, w + 2, h + 2);
                    g.setStroke(new BasicStroke(lw + 2f));
                    g.setColor(dark);
                    g.draw(r);
                    g.setStroke(new BasicStroke(lw));
                    g.setColor(c);
                    g.draw(r);
                    lx = r.x + 1;
                    ly = r.y - 1;
                }
                case ring -> {
                    float r = Math.max(m.r * v.k(), 3f) + 1.5f;
                    Ellipse2D.Float e = new Ellipse2D.Float(cx - r, cy - r, 2 * r, 2 * r);
                    g.setStroke(new BasicStroke(lw + 2f));
                    g.setColor(dark);
                    g.draw(e);
                    g.setStroke(new BasicStroke(lw));
                    g.setColor(c);
                    g.draw(e);
                    lx = cx + r * 0.7f;
                    ly = cy - r * 0.7f - 10;
                }
                case disc -> {
                    float r = m.r * v.k();
                    g.setColor(new Color(c.getRed(), c.getGreen(), c.getBlue(), 55));
                    g.fill(new Ellipse2D.Float(cx - r, cy - r, 2 * r, 2 * r));
                    g.setStroke(new BasicStroke(lw));
                    g.setColor(c);
                    g.draw(new Ellipse2D.Float(cx - r, cy - r, 2 * r, 2 * r));
                    lx = cx;
                    ly = cy - r - 10;
                }
                case tile -> {
                    Rectangle2D.Float r = new Rectangle2D.Float(cx - tilePx / 2f, cy - tilePx / 2f, tilePx, tilePx);
                    g.setColor(new Color(c.getRed(), c.getGreen(), c.getBlue(), 105));
                    g.fill(r);
                    g.setStroke(new BasicStroke(1f));
                    g.setColor(new Color(c.getRed(), c.getGreen(), c.getBlue(), 200));
                    g.draw(r);
                }
                case cross -> {
                    float r = Math.max(tilePx, 8f);
                    g.setStroke(new BasicStroke(lw + 2f));
                    g.setColor(dark);
                    g.draw(new Line2D.Float(cx - r, cy, cx + r, cy));
                    g.draw(new Line2D.Float(cx, cy - r, cx, cy + r));
                    g.setStroke(new BasicStroke(lw));
                    g.setColor(c);
                    g.draw(new Line2D.Float(cx - r, cy, cx + r, cy));
                    g.draw(new Line2D.Float(cx, cy - r, cx, cy + r));
                    g.draw(new Ellipse2D.Float(cx - r / 2, cy - r / 2, r, r));
                    lx = cx + r * 0.6f;
                    ly = cy - r - 8;
                }
                case line -> {
                    Path2D.Float p = new Path2D.Float();
                    for(int i = 0; i + 1 < m.pts.length; i += 2){
                        float x = px(v, m.pts[i]), y = py(v, m.pts[i + 1]);
                        if(i == 0) p.moveTo(x, y); else p.lineTo(x, y);
                    }
                    g.setStroke(new BasicStroke(lw + 2.5f, BasicStroke.CAP_ROUND, BasicStroke.JOIN_ROUND));
                    g.setColor(dark);
                    g.draw(p);
                    g.setStroke(new BasicStroke(lw + 0.5f, BasicStroke.CAP_ROUND, BasicStroke.JOIN_ROUND));
                    g.setColor(c);
                    g.draw(p);
                    if(m.pts.length >= 2){
                        lx = px(v, m.pts[0]) + 4;
                        ly = py(v, m.pts[1]) - 12;
                    }
                }
            }
            if(l.numbered && m.shape != Shape.tile && n <= 24){
                text(img, Integer.toString(l.id), Math.round(lx), Math.round(ly), l.color, 1, true);
            }
        }
    }

    // ---------------------------------------------------------------- 3x5 digit font

    private static final String[][] GLYPHS = {
        {"111", "101", "101", "101", "111"}, {"010", "110", "010", "010", "111"}, {"111", "001", "111", "100", "111"},
        {"111", "001", "111", "001", "111"}, {"101", "101", "111", "001", "001"}, {"111", "100", "111", "001", "111"},
        {"111", "100", "111", "101", "111"}, {"111", "001", "001", "001", "001"}, {"111", "101", "111", "101", "111"},
        {"111", "101", "111", "001", "111"},
    };
    private static final String[] MINUS = {"000", "000", "111", "000", "000"};

    static int textWidth(String s, int scale){
        return s.length() * 4 * scale - scale;
    }

    static void text(BufferedImage img, String s, int x, int y, int rgb, int scale){
        text(img, s, x, y, rgb, scale, false);
    }

    static void text(BufferedImage img, String s, int x, int y, int rgb, int scale, boolean outline){
        for(int pass = outline ? 0 : 1; pass < 2; pass++){
            int cx = x;
            for(char ch : s.toCharArray()){
                String[] gl = ch == '-' ? MINUS : (ch >= '0' && ch <= '9') ? GLYPHS[ch - '0'] : null;
                if(gl != null){
                    for(int r = 0; r < 5; r++){
                        for(int c = 0; c < 3; c++){
                            if(gl[r].charAt(c) != '1') continue;
                            for(int dy = 0; dy < scale; dy++){
                                for(int dx = 0; dx < scale; dx++){
                                    int ix = cx + c * scale + dx, iy = y + r * scale + dy;
                                    if(pass == 0){
                                        for(int ox = -1; ox <= 1; ox++) for(int oy = -1; oy <= 1; oy++) put(img, ix + ox, iy + oy, 0x000000);
                                    }else{
                                        put(img, ix, iy, rgb);
                                    }
                                }
                            }
                        }
                    }
                }
                cx += 4 * scale;
            }
        }
    }

    private static void put(BufferedImage img, int x, int y, int rgb){
        if(x >= 0 && y >= 0 && x < img.getWidth() && y < img.getHeight()) img.setRGB(x, y, rgb);
    }
}
