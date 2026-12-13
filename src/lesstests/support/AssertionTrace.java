package lesstests;

import static net.bytebuddy.matcher.ElementMatchers.declaresMethod;
import static net.bytebuddy.matcher.ElementMatchers.isAnnotatedWith;
import static net.bytebuddy.matcher.ElementMatchers.isPublic;
import static net.bytebuddy.matcher.ElementMatchers.isStatic;
import static net.bytebuddy.matcher.ElementMatchers.nameStartsWith;
import static net.bytebuddy.matcher.ElementMatchers.namedOneOf;
import static net.bytebuddy.matcher.ElementMatchers.none;
import static net.bytebuddy.matcher.ElementMatchers.not;

import java.io.FileOutputStream;
import java.io.IOException;
import java.io.PrintStream;
import java.lang.instrument.Instrumentation;
import java.nio.charset.StandardCharsets;
import net.bytebuddy.agent.builder.AgentBuilder;
import net.bytebuddy.asm.Advice;
import net.bytebuddy.description.type.TypeDescription;
import net.bytebuddy.matcher.ElementMatcher;

/**
 * Writes every assertion a test JVM makes, in order, to the file named by the lesstests.assertions property.
 *
 * An assertion is a call of TestNG, JUnit or Hamcrest assert and fail methods, or a check of a RestAssured answer.
 * Only the outermost call counts, so an assertEquals that calls fail inside is one assertion. Each line names the
 * site, which is the first frame outside the libraries. Test and setup methods write where they begin and end, and
 * an end by an exception says whether that exception came out of an assertion. The lesstests.assertions.packages
 * property, a comma separated list of package prefixes, limits where test and setup methods are looked for. That
 * saves the agent from reading every class the test JVM loads.
 */
public final class AssertionTrace {

    private static final String[] LIBRARIES = {
        "java.", "jdk.", "sun.", "org.testng.", "org.junit.", "org.hamcrest.", "org.opentest4j.", "io.restassured.",
        "groovy.", "org.codehaus.groovy.", "org.apache.", "net.bytebuddy.", "lesstests.AssertionTrace",
    };
    private static final String[] ASSERTION_TYPES = {
        "org.testng.Assert", "org.testng.AssertJUnit", "org.junit.jupiter.api.Assertions", "org.junit.Assert",
        "org.hamcrest.MatcherAssert",
    };
    private static final String[] ANSWER_CHECKS = {
        "statusCode", "statusLine", "body", "content", "header", "headers", "cookie", "cookies", "contentType",
        "time", "spec",
    };
    private static final String[] TEST_ANNOTATIONS = {
        "org.testng.annotations.Test", "org.testng.annotations.BeforeClass", "org.testng.annotations.BeforeMethod",
        "org.testng.annotations.BeforeSuite", "org.testng.annotations.BeforeTest", "org.testng.annotations.AfterClass",
        "org.testng.annotations.AfterMethod", "org.testng.annotations.AfterSuite", "org.testng.annotations.AfterTest",
        "org.junit.jupiter.api.Test", "org.junit.jupiter.api.BeforeEach", "org.junit.jupiter.api.BeforeAll",
        "org.junit.jupiter.api.AfterEach", "org.junit.jupiter.api.AfterAll", "org.junit.Test", "org.junit.Before",
        "org.junit.BeforeClass", "org.junit.After", "org.junit.AfterClass",
    };
    private static final ThreadLocal<int[]> DEPTH = ThreadLocal.withInitial(() -> new int[1]);
    private static PrintStream out;
    private static volatile Throwable lastFailure;

    private AssertionTrace() {
    }

    public static void premain(String arguments, Instrumentation instrumentation) throws IOException {
        String path = System.getProperty("lesstests.assertions");
        if (path == null || path.isEmpty()) {
            return;
        }
        out = new PrintStream(new FileOutputStream(path, false), true, StandardCharsets.UTF_8);
        ElementMatcher.Junction<TypeDescription> library = nameStartsWith(LIBRARIES[0]);
        for (String prefix : LIBRARIES) {
            library = library.or(nameStartsWith(prefix));
        }
        ElementMatcher.Junction<TypeDescription> tests = not(library);
        String packages = System.getProperty("lesstests.assertions.packages", "");
        if (!packages.isEmpty()) {
            ElementMatcher.Junction<TypeDescription> own = none();
            for (String prefix : packages.split(",")) {
                own = own.or(nameStartsWith(prefix));
            }
            tests = tests.and(own);
        }
        new AgentBuilder.Default()
                .with(AgentBuilder.Listener.StreamWriting.toSystemError().withErrorsOnly())
                .type(namedOneOf(ASSERTION_TYPES))
                .transform((builder, type, loader, module, domain) -> builder.visit(Advice.to(Check.class)
                        .on(isStatic().and(isPublic()).and(nameStartsWith("assert").or(nameStartsWith("fail"))))))
                .type(namedOneOf("io.restassured.internal.ValidatableResponseOptionsImpl"))
                .transform((builder, type, loader, module, domain) -> builder.visit(Advice.to(Check.class)
                        .on(isPublic().and(not(isStatic())).and(namedOneOf(ANSWER_CHECKS)))))
                .type(tests.and(declaresMethod(isAnnotatedWith(namedOneOf(TEST_ANNOTATIONS)))))
                .transform((builder, type, loader, module, domain) -> builder.visit(Advice.to(Body.class)
                        .on(isAnnotatedWith(namedOneOf(TEST_ANNOTATIONS)))))
                .installOn(instrumentation);
    }

    /** Wraps one assertion method. */
    public static final class Check {

        private Check() {
        }

        @Advice.OnMethodEnter
        public static void enter() {
            AssertionTrace.enter();
        }

        @Advice.OnMethodExit(onThrowable = Throwable.class)
        public static void exit(@Advice.Origin("#t.#m") String name, @Advice.Thrown Throwable thrown) {
            AssertionTrace.exit(name, thrown);
        }
    }

    /** Wraps one test or setup method. */
    public static final class Body {

        private Body() {
        }

        @Advice.OnMethodEnter
        public static void enter(@Advice.Origin("#t.#m") String name) {
            AssertionTrace.write("begin\t" + name);
        }

        @Advice.OnMethodExit(onThrowable = Throwable.class)
        public static void exit(@Advice.Origin("#t.#m") String name, @Advice.Thrown Throwable thrown) {
            AssertionTrace.end(name, thrown);
        }
    }

    public static void enter() {
        DEPTH.get()[0]++;
    }

    public static void exit(String name, Throwable thrown) {
        int[] depth = DEPTH.get();
        depth[0]--;
        if (depth[0] > 0) {
            return;
        }
        String site = callerSite();
        if (thrown == null) {
            write("assert\t" + site + "\t" + name + "\tpass");
        } else {
            lastFailure = thrown;
            write("assert\t" + site + "\t" + name + "\tfail\t" + thrown.getClass().getName());
        }
    }

    public static void end(String name, Throwable thrown) {
        if (thrown == null) {
            write("end\t" + name + "\tok");
            return;
        }
        String kind = fromAssertion(thrown) ? "assertion" : "other";
        write("end\t" + name + "\tthrow\t" + thrown.getClass().getName() + "\t" + site(thrown.getStackTrace()) + "\t"
                + kind);
    }

    private static boolean fromAssertion(Throwable thrown) {
        Throwable failure = lastFailure;
        for (Throwable cause = thrown; cause != null; cause = cause.getCause() == cause ? null : cause.getCause()) {
            if (cause == failure) {
                return true;
            }
        }
        return false;
    }

    private static String callerSite() {
        return StackWalker.getInstance().walk(frames -> frames
                .filter(frame -> !library(frame.getClassName()))
                .findFirst()
                .map(frame -> frame.getClassName() + "#" + frame.getMethodName() + ":" + frame.getLineNumber())
                .orElse("?"));
    }

    private static String site(StackTraceElement[] frames) {
        for (StackTraceElement frame : frames) {
            if (!library(frame.getClassName())) {
                return frame.getClassName() + "#" + frame.getMethodName() + ":" + frame.getLineNumber();
            }
        }
        return "?";
    }

    private static boolean library(String name) {
        for (String prefix : LIBRARIES) {
            if (name.startsWith(prefix)) {
                return true;
            }
        }
        return false;
    }

    public static synchronized void write(String line) {
        if (out != null) {
            out.println(line.replace('\n', ' '));
        }
    }
}
