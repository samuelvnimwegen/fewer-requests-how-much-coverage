package lesstests;

import java.lang.instrument.*;
import java.security.ProtectionDomain;
import java.util.Map;
import org.jetbrains.org.objectweb.asm.*;

/** Observe Ktor's test engine with the ASM library inside the Kotlin compiler. */
public final class KtorAgent implements ClassFileTransformer, Opcodes {
    // Kotlin adds the module name to an internal method, so only the start of each name is fixed.
    private static final Map<String, String[]> HOOKS = Map.of(
            "io/ktor/server/testing/TestApplicationCall", new String[]{"<init>", "start"},
            "io/ktor/server/testing/TestApplicationRequest", new String[]{"setBodyChannel", "upload"},
            "io/ktor/server/testing/TestApplicationResponse", new String[]{"awaitForResponseCompletion", "answered"},
            "io/ktor/server/testing/ExternalServicesBuilder", new String[]{"getExternalApplications", "external"});

    private static final String REPLACE = "(Ljava/lang/Object;Ljava/lang/Object;)Ljava/lang/Object;";

    public static void premain(String args, Instrumentation instrumentation) {
        SuiteMark.afterTest = KtorCalls::flush;
        Runtime.getRuntime().addShutdownHook(new Thread(KtorCalls::flush));
        instrumentation.addTransformer(new KtorAgent());
    }

    @Override
    public byte[] transform(ClassLoader loader, String name, Class<?> type, ProtectionDomain domain, byte[] bytes) {
        String[] target = name == null ? null : HOOKS.get(name);
        if (target == null) return null;
        try {
            ClassWriter writer = new ClassWriter(ClassWriter.COMPUTE_MAXS);
            Hooks hooks = new Hooks(writer, target[0], target[1]);
            new ClassReader(bytes).accept(hooks, 0);
            if (hooks.found) return writer.toByteArray();
        } catch (RuntimeException | LinkageError error) {
            // Refuse the run below.
        }
        SpringCalls.unsupported(name + "." + target[0]);
        return null;
    }

    private static final class Hooks extends ClassVisitor {
        final String target;
        final String hook;
        boolean found;

        Hooks(ClassVisitor next, String target, String hook) {
            super(ASM9, next);
            this.target = target;
            this.hook = hook;
        }

        @Override
        public MethodVisitor visitMethod(int flags, String name, String type, String signature, String[] errors) {
            MethodVisitor next = super.visitMethod(flags, name, type, signature, errors);
            if (name.startsWith("respondWriteChannelContent")) return new Stream(next);
            if (!name.startsWith(target) || (flags & ACC_STATIC) != 0) return next;
            found = true;
            return new MethodVisitor(ASM9, next) {
                @Override
                public void visitCode() {
                    super.visitCode();
                    // After a coroutine suspends, another thread can end the test before this method returns.
                    if (hook.equals("answered")) call();
                    if (!hook.equals("upload")) return;
                    visitVarInsn(ALOAD, 0);
                    visitVarInsn(ALOAD, 1);
                    visitMethodInsn(INVOKESTATIC, "lesstests/KtorCalls", hook, REPLACE, false);
                    visitTypeInsn(CHECKCAST, "io/ktor/utils/io/ByteReadChannel");
                    visitVarInsn(ASTORE, 1);
                }

                @Override
                public void visitInsn(int opcode) {
                    if (opcode == RETURN && hook.equals("start")) call();
                    if (opcode == ARETURN && hook.equals("external")) call();
                    super.visitInsn(opcode);
                }

                private void call() {
                    if (hook.equals("external")) super.visitInsn(DUP);
                    else visitVarInsn(ALOAD, 0);
                    visitMethodInsn(INVOKESTATIC, "lesstests/KtorCalls", hook, "(Ljava/lang/Object;)V", false);
                }
            };
        }
    }

    /** Ktor 3.6 completes this channel to hand a streamed answer to the client. */
    private static final class Stream extends MethodVisitor {
        Stream(MethodVisitor next) {
            super(ASM9, next);
        }

        @Override
        public void visitMethodInsn(int opcode, String owner, String name, String type, boolean itf) {
            if (owner.equals("kotlinx/coroutines/CompletableDeferred") && name.equals("complete")) {
                visitVarInsn(ALOAD, 0);
                visitInsn(SWAP);
                super.visitMethodInsn(INVOKESTATIC, "lesstests/KtorCalls", "stream", REPLACE, false);
            }
            super.visitMethodInsn(opcode, owner, name, type, itf);
        }
    }
}
