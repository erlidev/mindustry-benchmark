package mindustry.logic;

import arc.struct.*;
import mindustry.logic.LStatements.*;

/**
 * Lives in the engine's package so it can reach the package-private {@link LParser}. Parses like
 * {@code LAssembler.read(code, false)} but also records the source line of every statement and where an error occurred,
 * which the engine does not report (LParser throws a bare RuntimeException; spec "Validation pipeline").
 */
public final class MdbLogicProbe{
    private MdbLogicProbe(){}

    public static final class Parsed{
        public Seq<LStatement> statements = new Seq<>();
        /** 1-based source line of statements.get(i). */
        public IntSeq lines = new IntSeq();
        /** Non-null when parsing failed. */
        public String error;
        /** 1-based source line where the error was detected (0 when unknown). */
        public int errorLine;
        /** True when statements remained after the engine's 1000-statement cut-off. */
        public boolean overLimit;
        public int total;
    }

    private static final class Tracking extends LParser{
        final IntSeq lines = new IntSeq();
        int sourceLine = 1, scanned = 0;

        Tracking(String text){
            super(text, false);
        }

        int lineAt(int position){
            int n = Math.min(position, chars.length);
            for(; scanned < n; scanned++){
                if(chars[scanned] == '\n') sourceLine++;
            }
            return sourceLine;
        }

        @Override
        void statement(){
            int before = statements.size;
            int line = lineAt(pos);
            super.statement();
            if(statements.size > before) lines.add(line);
        }
    }

    public static Parsed parse(String code){
        Parsed out = new Parsed();
        if(code == null || code.isEmpty()) return out;
        Tracking p = new Tracking(code);
        try{
            p.parse();
            out.statements = p.statements;
            out.lines = p.lines;
            // The engine stops after LExecutor.maxInstructions statements and silently drops the rest.
            if(p.line >= LExecutor.maxInstructions){
                int guard = 0;
                while(p.pos < p.chars.length && guard++ < 100000){
                    char c = p.chars[p.pos];
                    if(c == '\n' || c == ';' || c == ' ' || c == '\t'){
                        p.pos++;
                        continue;
                    }
                    int lineBefore = p.line;
                    p.statement();
                    if(p.line > lineBefore){
                        out.overLimit = true;
                        break;
                    }
                }
            }
            out.total = out.statements.size;
        }catch(RuntimeException e){
            out.error = e.getMessage() == null ? e.toString() : e.getMessage();
            out.errorLine = p.lineAt(p.pos);
        }
        return out;
    }

    public static boolean isInvalid(LStatement st){
        return st instanceof InvalidStatement;
    }

    public static String write(Seq<LStatement> statements){
        return LAssembler.write(statements);
    }
}
