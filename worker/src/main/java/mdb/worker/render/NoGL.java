package mdb.worker.render;

import arc.*;
import arc.graphics.*;

import java.lang.reflect.*;
import java.nio.*;

/**
 * An OpenGL that does nothing. The renderer-side game classes (Renderer, BlockRenderer, FrameBuffer, Shader ...) call
 * {@code Gl.*} while they are being constructed; with this installed they construct and every call is ignored, because all
 * pixels are produced by {@link SoftBatch} instead.
 */
final class NoGL{
    private NoGL(){}

    static void install(){
        if(Core.gl != null) return;
        GL20 gl = (GL20)Proxy.newProxyInstance(NoGL.class.getClassLoader(), new Class<?>[]{GL20.class}, NoGL::handle);
        Core.gl = gl;
        Core.gl20 = gl;
    }

    private static Object handle(Object proxy, Method m, Object[] a){
        String n = m.getName();
        Class<?> r = m.getReturnType();
        switch(n){
            case "glCheckFramebufferStatus": return GL20.GL_FRAMEBUFFER_COMPLETE;
            case "glGetShaderiv": ((IntBuffer)a[2]).put(((IntBuffer)a[2]).position(), 1); return null; // compile status ok
            case "glGetProgramiv": {
                int pname = (Integer)a[1];
                ((IntBuffer)a[2]).put(((IntBuffer)a[2]).position(), (pname == GL20.GL_ACTIVE_UNIFORMS || pname == GL20.GL_ACTIVE_ATTRIBUTES) ? 0 : 1);
                return null;
            }
            case "glGetIntegerv": {
                IntBuffer b = (IntBuffer)a[1];
                if(((Integer)a[0]) == GL20.GL_MAX_TEXTURE_SIZE) b.put(b.position(), 4096);
                return null;
            }
            case "glCreateShader", "glCreateProgram", "glGenTexture", "glGenBuffer", "glGenFramebuffer", "glGenRenderbuffer": return 1;
            case "glGetUniformLocation", "glGetAttribLocation": return 0;
            default:
        }
        if(r == void.class) return null;
        if(r == boolean.class) return false;
        if(r == int.class) return 0;
        if(r == long.class) return 0L;
        if(r == float.class) return 0f;
        if(r == String.class) return "";
        return null;
    }
}
