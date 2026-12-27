package lesstests;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.nio.file.Path;
import java.util.*;
import java.util.concurrent.Callable;

/** Keep calls to Ktor's test engine until the test ends. Coroutines may start, answer and read them on any thread. */
public final class KtorCalls {
    private static final Map<Object, KtorCalls> calls = new LinkedHashMap<>();
    private static final Set<Object> services = new HashSet<>();
    private static final Set<Object> external = Collections.newSetFromMap(new WeakHashMap<>());
    private final long time = SuiteMark.now();
    private Copy upload;
    private Copy stream;
    private boolean answered;

    // The agent adds no checked exceptions to Ktor's methods. A missing method makes join refuse the run.
    private static synchronized void guard(Callable<Object> step) {
        try {
            step.call();
        } catch (Exception | LinkageError error) {
            SpringCalls.unsupported("in the Ktor test engine (" + error + ")");
        }
    }

    private static Object get(Object owner, String names, Object... args) throws ReflectiveOperationException {
        for (Method method : (owner instanceof Class ? (Class<?>) owner : owner.getClass()).getMethods()) {
            // Kotlin ends the name of an internal method with a dollar sign and its module.
            if (!method.getName().split("\\$")[0].matches(names) || method.getParameterCount() != args.length) continue;
            method.setAccessible(true);
            return method.invoke(owner, args);
        }
        throw new NoSuchMethodException(names);
    }

    private static KtorCalls of(Object side) throws ReflectiveOperationException {
        // A call that outlives its test has been written already.
        return calls.getOrDefault(get(side, "getCall"), new KtorCalls());
    }

    /** Remember the applications that stand in for other services. Opening one here would start it too early. */
    public static void external(Object applications) {
        guard(() -> services.addAll(((Map<?, ?>) applications).values()));
    }

    public static void start(Object call) {
        guard(() -> {
            for (Object service : services) {
                try {
                    // Ktor 2 has an engine where Ktor 3 has a server.
                    external.add(get(get(service, "getEngine|getServer"), "getApplication"));
                } catch (InvocationTargetException stopped) {
                    // It belongs to an earlier test and answers no more calls.
                }
            }
            services.clear();
            return external.contains(get(call, "getApplication")) ? null : calls.putIfAbsent(call, new KtorCalls());
        });
    }

    /** Give the server its own copy of a request body. */
    public static Object upload(Object request, Object body) {
        Copy[] copy = new Copy[1];
        guard(() -> of(request).upload = copy[0] = new Copy(body));
        return copy[0] == null ? body : copy[0].target;
    }

    /** Give the client its own copy of an answer that Ktor 3.6 sends while the server still writes it. */
    public static Object stream(Object response, Object body) {
        Copy[] copy = new Copy[1];
        guard(() -> of(response).stream = copy[0] = new Copy(body));
        return copy[0] == null ? body : copy[0].target;
    }

    public static void answered(Object response) {
        guard(() -> of(response).answered = true);
    }

    /** Pass each chunk on at once and keep it. A thread of its own may wait without blocking a coroutine. */
    private static final class Copy extends Thread {
        final ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        final Object source;
        final Object target;
        final InputStream in;
        final OutputStream out;
        volatile boolean ended;

        Copy(Object source) throws Exception {
            this.source = source;
            ClassLoader loader = source.getClass().getClassLoader();
            Class<?> channel = Class.forName("io.ktor.utils.io.ByteChannel", true, loader);
            Class<?> streams = Class.forName("io.ktor.utils.io.jvm.javaio.BlockingKt", true, loader);
            in = (InputStream) get(streams, "toInputStream", source, null);
            // Ktor 3 made the interface of Ktor 2 a class and dropped the parent job here.
            if (channel.isInterface()) {
                target = get(Class.forName("io.ktor.utils.io.ByteChannelKt", true, loader), "ByteChannel", true);
                out = (OutputStream) get(streams, "toOutputStream", target, null);
            } else {
                target = channel.getConstructor(boolean.class).newInstance(true);
                out = (OutputStream) get(streams, "toOutputStream", target);
            }
            setDaemon(true);
            start();
        }

        @Override
        public void run() {
            Object broken = null;
            try {
                byte[] chunk = new byte[8192];
                for (int size; (size = in.read(chunk)) >= 0;) {
                    bytes.write(chunk, 0, size);
                    out.write(chunk, 0, size);
                    out.flush();
                }
                broken = get(source, "getClosedCause");
                if (broken == null) out.close();
            } catch (Exception error) {
                broken = error;
            }
            ended = broken == null;
            if (ended) return;
            // One side stopped early, so stop the other one too.
            IOException stop = new IOException("The other side of this body stopped");
            for (Object side : List.of(source, target)) guard(() -> get(side, "cancel", stop));
        }

        // The other side can finish just before the copy does. An unread large body never ends.
        boolean whole() {
            try {
                join(1000);
            } catch (InterruptedException late) {
                Thread.currentThread().interrupt();
            }
            return ended;
        }
    }

    private String row(Object call) throws Exception {
        Object request = get(call, "getRequest");
        Object response = get(call, "getResponse");
        Object status = get(response, "status");
        Object channel = SpringCalls.field(response, "responseChannel");
        boolean partial = upload != null && !upload.whole();
        boolean incomplete = partial;
        byte[] answer = (byte[]) SpringCalls.field(response, "_byteContent");
        if (channel == null || channel.getClass().getName().startsWith("io.ktor.")) {
            incomplete |= answer == null && channel != null;
        } else {
            // From Ktor 3.6 the client waits for this channel and can have its answer before the server is done.
            answered = (boolean) get(channel, "isCompleted") && !(boolean) get(channel, "isCancelled");
            incomplete |= stream != null && !stream.whole();
            if (stream != null) answer = stream.bytes.toByteArray();
        }
        // The frames of a WebSocket are no request body.
        boolean socket = status != null && get(status, "getValue").equals(101);
        byte[] body = upload == null || partial || socket ? null : upload.bytes.toByteArray();
        answered &= !socket;
        if (incomplete) System.err.println("lesstests: incomplete HTTP body at " + time);
        String method = SpringCalls.quote((String) get(get(request, "getMethod"), "getValue"));
        String target = SpringCalls.quote((String) get(request, "getUri"));
        return "{\"ns\":" + time + ",\"method\":" + method + ",\"target\":" + target
                + (!answered || status == null ? ",\"error\":\"No Ktor response\"" : ",\"status\":"
                        + get(status, "getValue") + ",\"answer_body\":\"" + SpringCalls.body(answer) + "\"")
                + ",\"request_body\":\"" + SpringCalls.body(body) + "\",\"incomplete_upload\":" + partial
                + ",\"incomplete\":" + incomplete + "}\n";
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
