package mdb.worker;

import arc.*;
import arc.backend.headless.*;
import arc.func.*;
import arc.util.*;

/**
 * A {@link HeadlessApplication} that never runs its own loop thread. The stock application starts a daemon-less
 * thread that free-runs {@code update()} on every listener; we need the game to advance only when {@code step} is
 * called, on the calling thread. So {@code initialize()} (called from the super constructor) is overridden to start
 * nothing, and {@link #start()} / {@link #frame()} reproduce the body of {@code HeadlessApplication.mainLoop()}
 * one iteration at a time:
 * <pre>
 *   runnables.run(); graphics.incrementFrameId(); defaultUpdate(); listeners.each(update);
 * </pre>
 * The constructor still uses {@code HeadlessApplication(listener, 0f, handler)} like ServerLauncher, so Core.settings,
 * Core.files, Core.audio and Core.input are the stock headless ones; only {@code Core.graphics} is swapped for
 * {@link FixedGraphics}.
 */
public class StepApplication extends HeadlessApplication{
    private final FixedGraphics fixed = new FixedGraphics();
    private boolean started;

    public StepApplication(ApplicationListener listener, Cons<Throwable> exceptionHandler){
        super(listener, 0f, exceptionHandler);
        Core.graphics = fixed;
    }

    /** Called by the super constructor: instead of starting the free-running loop thread, adopt the caller's thread. */
    @Override
    protected void initialize(){
        mainLoopThread = Thread.currentThread();
    }

    /** Calls {@code init()} on all listeners, including ones added by earlier listeners' init (as the stock loop does). */
    public void start(){
        if(started) throw new IllegalStateException("already started");
        started = true;
        synchronized(listeners){
            for(int i = 0; i < listeners.size; i++){
                listeners.get(i).init();
            }
        }
    }

    /** Runs exactly one frame (= one game tick, given the fixed delta). */
    public void frame(){
        runnables.run();
        fixed.incrementFrameId();
        defaultUpdate();
        synchronized(listeners){
            for(int i = 0; i < listeners.size; i++){
                listeners.get(i).update();
            }
        }
    }

    /** Runs the pending {@code Core.app.post} tasks without ticking (used when a world is replaced). */
    public void drainPosts(){
        for(int i = 0; i < 3; i++) runnables.run();
    }

    /** Pauses, disposes all listeners and the application. */
    public void shutdown(){
        synchronized(listeners){
            for(ApplicationListener listener : listeners){
                try{
                    listener.pause();
                    listener.dispose();
                }catch(Throwable t){
                    Log.err(t);
                }
            }
        }
        dispose();
    }
}
