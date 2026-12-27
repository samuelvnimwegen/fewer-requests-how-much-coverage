package lesstests;

import java.lang.instrument.ClassFileTransformer;
import java.lang.instrument.Instrumentation;
import java.security.ProtectionDomain;
import java.util.Map;
import org.springframework.asm.ClassReader;
import org.springframework.asm.ClassVisitor;
import org.springframework.asm.ClassWriter;
import org.springframework.asm.MethodVisitor;
import org.springframework.asm.Opcodes;

/** Observe the test clients with the ASM library already in Spring Core. */
public final class SpringAgent implements ClassFileTransformer, Opcodes {
    private static final Map<String, String> METHODS = Map.of(
            "org/springframework/test/web/servlet/MockMvc", "applyDefaultResultActions",
            "org/springframework/test/web/reactive/server/WiretapConnector", "getExchangeResult",
            "org/springframework/test/web/reactive/server/WiretapConnector$WiretapRecorder", "<init>",
            "org/springframework/test/web/reactive/server/DefaultWebTestClient$DefaultRequestBodyUriSpec", "exchange",
            "org/apache/http/protocol/HttpRequestExecutor", "execute");

    public static void premain(String args, Instrumentation instrumentation) {
        SuiteMark.afterTest = SpringCalls::flush;
        Runtime.getRuntime().addShutdownHook(new Thread(SpringCalls::flush));
        instrumentation.addTransformer(new SpringAgent());
    }

    @Override
    public byte[] transform(ClassLoader loader, String name, Class<?> type, ProtectionDomain domain, byte[] bytes) {
        if (name == null || !METHODS.containsKey(name)) return null;
        String target = METHODS.get(name);
        try {
            return instrument(name, target, bytes);
        } catch (RuntimeException | LinkageError error) {
            SpringCalls.unsupported(name + "." + target);
            return null;
        }
    }

    private byte[] instrument(String name, String target, byte[] bytes) {
        ClassReader reader = new ClassReader(bytes);
        ClassWriter writer = new ClassWriter(reader, ClassWriter.COMPUTE_MAXS);
        reader.accept(new ClassVisitor(ASM9, writer) {
            private boolean found;
            private boolean dispatch;

            @Override
            public void visitEnd() {
                if (!found) SpringCalls.unsupported(name + "." + (target.equals("<init>") ? "doOnCancel" : target));
                if (target.equals("applyDefaultResultActions") && !dispatch) {
                    SpringCalls.unsupported(name + ".perform.doFilter");
                }
                super.visitEnd();
            }

            @Override
            public MethodVisitor visitMethod(int flags, String method, String descriptor, String signature,
                                             String[] errors) {
                MethodVisitor original = super.visitMethod(flags, method, descriptor, signature, errors);
                if (target.equals("applyDefaultResultActions") && method.equals("perform")) {
                    return new MethodVisitor(ASM9, original) {
                        @Override
                        public void visitMethodInsn(int opcode, String owner, String called, String desc, boolean itf) {
                            if (owner.equals("org/springframework/mock/web/MockFilterChain") && called.equals("doFilter")
                                    && (desc.equals("(Ljakarta/servlet/ServletRequest;Ljakarta/servlet/ServletResponse;)V")
                                    || desc.equals("(Ljavax/servlet/ServletRequest;Ljavax/servlet/ServletResponse;)V"))) {
                                // Copy the request below the response without consuming either argument.
                                super.visitInsn(DUP2);
                                super.visitInsn(POP);
                                super.visitMethodInsn(INVOKESTATIC, "lesstests/SpringCalls", "startMvc",
                                        "(Ljava/lang/Object;)V", false);
                                dispatch = true;
                            }
                            super.visitMethodInsn(opcode, owner, called, desc, itf);
                        }
                    };
                }
                if (target.equals("getExchangeResult") && method.equals("connect")) {
                    return new MethodVisitor(ASM9, original) {
                        @Override
                        public void visitCode() {
                            super.visitCode();
                            for (int argument = 0; argument < 3; argument++) visitVarInsn(ALOAD, argument);
                            visitMethodInsn(INVOKESTATIC, "lesstests/SpringCalls", "startWeb",
                                    "(Ljava/lang/Object;Ljava/lang/Object;Ljava/lang/Object;)V", false);
                        }
                    };
                }
                if (!target.equals(method) || (flags & ACC_STATIC) != 0) return original;
                if (method.equals("execute") && (!descriptor.startsWith("(Lorg/apache/http/HttpRequest;")
                        || !descriptor.endsWith(")Lorg/apache/http/HttpResponse;"))) return original;
                if (method.equals("applyDefaultResultActions")
                        && !descriptor.equals("(Lorg/springframework/test/web/servlet/MvcResult;)V")) return original;
                if (method.equals("getExchangeResult") && !descriptor.endsWith("/ExchangeResult;")) return original;
                return new MethodVisitor(ASM9, original) {
                    @Override
                    public void visitCode() {
                        super.visitCode();
                        // The result exists even if a default assertion is about to fail.
                        if (target.equals("applyDefaultResultActions")) {
                            visitVarInsn(ALOAD, 1);
                            hook("mvc", "(Ljava/lang/Object;)V");
                        } else if (target.equals("execute")) {
                            visitVarInsn(ALOAD, 1);
                            hook("startApache", "(Ljava/lang/Object;)V");
                        } else if (target.equals("exchange")) hook("startExchange", "()V");
                    }

                    @Override
                    public void visitMethodInsn(int opcode, String owner, String method, String desc, boolean itf) {
                        if (target.equals("<init>") && method.equals("doOnCancel")
                                && desc.startsWith("(Ljava/lang/Runnable;)")) {
                            visitVarInsn(ALOAD, 0);
                            hook("onCancel", "(Ljava/lang/Runnable;Ljava/lang/Object;)Ljava/lang/Runnable;");
                        }
                        super.visitMethodInsn(opcode, owner, method, desc, itf);
                    }

                    @Override
                    public void visitInsn(int opcode) {
                        if (opcode == ARETURN && !target.equals("exchange")) {
                            super.visitInsn(DUP);
                            if (target.equals("execute")) {
                                visitVarInsn(ALOAD, 1);
                                hook("apache", "(Ljava/lang/Object;Ljava/lang/Object;)V");
                            } else {
                                hook("web", "(Ljava/lang/Object;)V");
                            }
                        }
                        super.visitInsn(opcode);
                    }

                    private void hook(String method, String descriptor) {
                        found = true;
                        visitMethodInsn(INVOKESTATIC, "lesstests/SpringCalls", method, descriptor, false);
                    }
                };
            }
        }, 0);
        return writer.toByteArray();
    }
}
