package lesstests;

import java.lang.instrument.ClassFileTransformer;
import java.lang.instrument.Instrumentation;
import java.security.ProtectionDomain;
import scala.tools.asm.*;

/** Observe ScalaTest and the route tests of Akka HTTP and Pekko HTTP with the ASM library inside the Scala compiler. */
public final class ScalaAgent implements ClassFileTransformer, Opcodes {
    private static final String OBJECT = "Ljava/lang/Object;";

    private static boolean loaded;

    /** The start script of sbt gives the agent as an argument too, so the JVM of sbt loads it twice. */
    public static void premain(String args, Instrumentation instrumentation) {
        if (loaded) return;
        loaded = true;
        if ("calls".equals(args)) SuiteMark.afterTest = ScalaCalls::flush;
        instrumentation.addTransformer(new ScalaAgent());
    }

    /** The start of the hooked method in this class, or null. A route test hides its arrow in an unnamed class.
     * Scala 2 names it after the arrow and Scala 3 after RouteTest. */
    private static String target(String name) {
        if (name == null) return null;
        if (name.equals("org/scalatest/Suite$")) return "reportTest";
        if (name.equals("org/scalatest/Filter")) return "apply";
        if (name.equals("org/scalatest/tools/Framework$ScalaTestRunner")) return "done";
        // A regular expression would need classes that Java can be loading right now.
        if ((name.startsWith("akka/http/scaladsl/testkit/RouteTest$")
                || name.startsWith("org/apache/pekko/http/scaladsl/testkit/RouteTest$")) && name.contains("$$anon$")) {
            return "apply";
        }
        return null;
    }

    @Override
    public byte[] transform(ClassLoader loader, String name, Class<?> type, ProtectionDomain domain, byte[] bytes) {
        String target = target(name);
        if (target == null) return null;
        try {
            // A class loader that hides this jar would fail at the first hook. sbt has several of its own.
            Class.forName("lesstests.ScalaCalls", false, loader);
        } catch (ClassNotFoundException outside) {
            return null;
        }
        try {
            ClassWriter writer = new ClassWriter(ClassWriter.COMPUTE_MAXS);
            Hooks hooks = new Hooks(writer, target);
            new ClassReader(bytes).accept(hooks, 0);
            // The unnamed classes of a route test include one that only changes a request.
            if (hooks.found || name.contains("$$anon$")) return writer.toByteArray();
        } catch (RuntimeException | LinkageError error) {
            // Refuse the run below.
        }
        SpringCalls.unsupported(name + "." + target);
        return null;
    }

    private static final class Hooks extends ClassVisitor {
        final String target;
        boolean found;

        Hooks(ClassVisitor next, String target) {
            super(ASM9, next);
            this.target = target;
        }

        @Override
        public MethodVisitor visitMethod(int flags, String name, String type, String signature, String[] errors) {
            MethodVisitor next = super.visitMethod(flags, name, type, signature, errors);
            boolean filter = name.equals("apply") && type.endsWith("Ljava/lang/String;)Lscala/Tuple2;");
            boolean route = name.equals("apply") && type.endsWith("$RouteTestResult;");
            boolean report = name.startsWith("reportTest");
            boolean done = name.equals("done");
            if (!name.startsWith(target) || (flags & ACC_STATIC) != 0 || !(filter || route || report || done)) return next;
            found = true;
            return new MethodVisitor(ASM9, next) {
                @Override
                public void visitCode() {
                    super.visitCode();
                    if (done) hook("done", "()V");
                    if (!report) return;
                    visitVarInsn(ALOAD, 1);
                    visitVarInsn(ALOAD, 4);
                    visitLdcInsn(name);
                    hook("report", "(" + OBJECT + OBJECT + "Ljava/lang/String;)V");
                }

                @Override
                public void visitInsn(int opcode) {
                    if (opcode == ARETURN && filter) {
                        visitVarInsn(ALOAD, 1);
                        visitVarInsn(ALOAD, 3);
                        hook("filter", "(" + OBJECT + OBJECT + OBJECT + ")" + OBJECT);
                        visitTypeInsn(CHECKCAST, "scala/Tuple2");
                    } else if (opcode == ARETURN && route) {
                        super.visitInsn(DUP);
                        visitVarInsn(ALOAD, 1);
                        hook("route", "(" + OBJECT + OBJECT + ")V");
                    }
                    super.visitInsn(opcode);
                }

                private void hook(String method, String type) {
                    visitMethodInsn(INVOKESTATIC, "lesstests/ScalaCalls", method, type, false);
                }
            };
        }
    }
}
