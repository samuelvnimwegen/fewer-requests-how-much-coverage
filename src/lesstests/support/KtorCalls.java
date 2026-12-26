package lesstests;

import java.lang.reflect.Method;
import java.nio.file.Path;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.Callable;

/** Keep calls to Ktor's test engine until the test ends. Coroutines may start, answer and read them on any thread. */
public final class KtorCalls {
    private static final Map<Object, KtorCalls> calls = new LinkedHashMap<>();
    private final long time = SuiteMark.now();
    private boolean upload;
    private boolean answered;

    // The agent adds no checked exceptions to Ktor's methods. A missing method makes join refuse the run.
    private static synchronized void guard(Callable<Object> step) {
        try {
            step.call();
        } catch (Exception | LinkageError error) {
            SpringCalls.unsupported("in the Ktor test engine (" + error + ")");
        }
    }

    private static Object get(Object owner, String name) throws ReflectiveOperationException {
        for (Method method : owner.getClass().getMethods()) {
            // Kotlin ends the name of an internal method with a dollar sign and its module.
            if (!method.getName().split("\\$")[0].equals(name) || method.getParameterCount() != 0) continue;
            method.setAccessible(true);
            return method.invoke(owner);
        }
        throw new NoSuchMethodException(name);
    }

    private static KtorCalls of(Object side) throws ReflectiveOperationException {
        // A call that outlives its test has been written already.
        return calls.getOrDefault(get(side, "getCall"), new KtorCalls());
    }

    public static void start(Object call) {
        guard(() -> calls.putIfAbsent(call, new KtorCalls()));
    }

    public static void upload(Object request) {
        guard(() -> of(request).upload = true);
    }

    public static void answered(Object response) {
        guard(() -> of(response).answered = true);
    }

    /** The app can call these applications with the test client, and such a call belongs to no test. */
    public static void external(Object services) {
        SpringCalls.unsupported("for externalServices");
    }

    private String row(Object call) throws ReflectiveOperationException {
        Object request = get(call, "getRequest");
        Object response = get(call, "getResponse");
        Object status = get(response, "status");
        Object channel = SpringCalls.field(response, "responseChannel");
        // From Ktor 3.6 a client can read an answer while the server still writes it.
        boolean known = channel == null || channel.getClass().getName().startsWith("io.ktor.");
        if (!known) throw new NoSuchFieldException("Ktor 3.6 is too new");
        byte[] answer = (byte[]) SpringCalls.field(response, "_byteContent");
        boolean incomplete = upload || answer == null && channel != null;
        if (incomplete) System.err.println("lesstests: incomplete HTTP body at " + time);
        String method = SpringCalls.quote((String) get(get(request, "getMethod"), "getValue"));
        String target = SpringCalls.quote((String) get(request, "getUri"));
        return "{\"ns\":" + time + ",\"method\":" + method + ",\"target\":" + target
                + (!answered || status == null ? ",\"error\":\"No Ktor response\"" : ",\"status\":"
                        + get(status, "getValue") + ",\"answer_body\":\"" + SpringCalls.body(answer) + "\"")
                + ",\"incomplete_upload\":" + upload + ",\"incomplete\":" + incomplete + "}\n";
    }

    static void flush() {
        String path = System.getenv("LESSTESTS_MARKS");
        guard(() -> {
            for (Map.Entry<Object, KtorCalls> entry : calls.entrySet()) {
                String row = entry.getValue().row(entry.getKey());
                if (path != null) SuiteMark.append(Path.of(path).resolveSibling("exchanges.jsonl"), row);
            }
            calls.clear();
            return null;
        });
    }
}
