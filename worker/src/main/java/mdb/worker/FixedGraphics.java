package mdb.worker;

import arc.mock.*;

/**
 * Graphics mock that reports a constant 1/60 s frame. {@code Logic} advances {@code state.tick} by
 * {@code Core.graphics.getDeltaTime() * 60f} per frame (core/Logic.java:527-528) and {@code Time.updateGlobal}
 * does the same for global time, so a constant delta makes one frame equal exactly one tick, independent of
 * wall-clock time.
 */
public class FixedGraphics extends MockGraphics{
    /** Seconds per frame. {@code FRAME_SECONDS * 60f == 1f} exactly in float arithmetic (checked at boot). */
    public static final float FRAME_SECONDS = 1f / 60f;

    @Override
    public float getDeltaTime(){
        return FRAME_SECONDS;
    }

    @Override
    public int getFramesPerSecond(){
        return 60;
    }

    /** Wall-clock updates are deliberately ignored. */
    @Override
    public void updateTime(){
    }
}
