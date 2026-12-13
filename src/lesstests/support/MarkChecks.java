package lesstests;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Set;
import java.lang.classfile.*;
import java.lang.classfile.instruction.InvokeInstruction;
import java.lang.constant.ClassDesc;
import java.lang.constant.MethodTypeDesc;

public final class MarkChecks {
    private static final Set<String> VALIDATIONS = Set.of("statusCode", "statusLine", "header", "headers",
            "cookie", "cookies", "body", "contentType", "time", "spec", "rootPath", "log");
    private static boolean assertion(String owner, String name) {
        if (owner.startsWith("org/testng/Assert") || owner.equals("org/junit/jupiter/api/Assertions")
                || owner.equals("org/junit/Assert") || owner.equals("org/hamcrest/MatcherAssert")) {
            return name.startsWith("assert") || name.equals("fail");
        }
        return owner.startsWith("io/restassured/response/Validatable") && VALIDATIONS.contains(name)
                && !name.equals("rootPath") && !name.equals("log");
    }
    public static void main(String[] args) throws Exception {
        Path root = Path.of(args[0]);
        try (var files = Files.walk(root)) {
            for (Path file : files.filter(p -> p.toString().endsWith(".class")).toList()) {
                var cf = ClassFile.of();
                var model = cf.parse(file);
                var result = cf.transformClass(model, ClassTransform.transformingMethods((mb, element) -> {
                    if (!(element instanceof CodeModel code)) {
                        mb.with(element);
                        return;
                    }
                    var method = code.parent().orElseThrow();
                    int[] ordinal = {0};
                    mb.transformCode(code, (cb, instruction) -> {
                        cb.with(instruction);
                        if (instruction instanceof InvokeInstruction call) {
                            String owner = call.owner().asInternalName();
                            String name = call.name().stringValue();
                            if (assertion(owner, name)) {
                                String id = model.thisClass().asInternalName() + "/" + method.methodName().stringValue()
                                        + method.methodType().stringValue() + "#" + (++ordinal[0]) + "/" + name;
                                System.out.println(id);
                                cb.ldc(id).invokestatic(ClassDesc.of("lesstests.PassingChecks"), "passed",
                                        MethodTypeDesc.ofDescriptor("(Ljava/lang/String;)V"));
                            }
                        }
                    });
                }));
                Files.write(file, result);
            }
        }
    }
}
