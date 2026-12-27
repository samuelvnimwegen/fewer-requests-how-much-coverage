package lesstests;

import java.lang.reflect.InvocationTargetException;
import java.nio.ByteBuffer;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.*;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import lesstests.SuiteMark.Outcome;

/** Measure each ScalaTest test on its own thread and keep the calls of its route tests until it ends. */
public final class ScalaCalls {
    private static final Set<String> selected = selected();
    private static final Map<String, SuiteMark> running = new HashMap<>();
    private static final List<ScalaCalls> calls = new ArrayList<>();
    private static boolean started;
    private static long last;
    private final long time = SuiteMark.now();
    private final Object result;
    private final Object request;

    private ScalaCalls(Object result, Object request) {
        this.result = result;
        this.request = request;
    }

    private static Set<String> selected() {
        String path = System.getenv("LESSTESTS_TESTS");
        try {
            return path == null ? null : new HashSet<>(Files.readAllLines(Path.of(path)));
        } catch (java.io.IOException error) {
            throw new java.io.UncheckedIOException(error);
        }
    }

    /** Leave a test out when a list is given and does not name it. A test that runs starts here, before its beforeEach. */
    public static synchronized Object filter(Object run, Object name, Object suite) throws ReflectiveOperationException {
        String id = suite + "#" + name;
        if (selected == null || selected.contains(id)) {
            if (!(boolean) SpringCalls.get(run, "_1")) start(id);
            return run;
        }
        Class<?> pair = Class.forName("scala.Tuple2", true, run.getClass().getClassLoader());
        return pair.getConstructor(Object.class, Object.class).newInstance(true, false);
    }

    private static SuiteMark start(String id) {
        if (!started) SuiteMark.begin();
        started = true;
        SuiteMark mark = new SuiteMark();
        mark.test = id;
        running.put(id, mark);
        return mark;
    }

    public static synchronized void report(Object suite, Object name, String event) {
        String id = suite.getClass().getName() + "#" + name;
        SuiteMark mark = running.containsKey(id) ? running.get(id) : start(id);
        // An async suite filters all its tests before the first one ends.
        mark.start = Math.max(mark.start, last);
        if (event.equals("reportTestStarting")) return;
        end(mark, event.equals("reportTestSucceeded") ? Outcome.passed
                : event.equals("reportTestFailed") ? Outcome.failed : Outcome.skipped);
        running.remove(id);
    }

    private static void end(SuiteMark mark, Outcome outcome) {
        mark.include(outcome);
        mark.end = last = SuiteMark.now();
        mark.write();
    }

    /** The runner calls this after its last suite. A run that stops earlier keeps an unfinished log. */
    public static synchronized void done() {
        // A beforeEach that throws ends its suite with no result for the test.
        for (SuiteMark mark : running.values()) {
            mark.start = Math.max(mark.start, last);
            end(mark, Outcome.failed);
        }
        running.clear();
        if (started) SuiteMark.finish();
        started = false;
    }

    public static synchronized void route(Object result, Object request) {
        calls.add(new ScalaCalls(result, request));
    }

    /** Read a body again. The test engine keeps the parts of a streamed answer, and a strict body is in memory. */
    private String body(Object entity) throws Exception {
        Object materializer = SpringCalls.get(SpringCalls.field(result, "$outer"), "materializer");
        for (var method : entity.getClass().getMethods()) {
            Class<?>[] types = method.getParameterTypes();
            if (!method.getName().equals("toStrict") || types.length != 2 || types[0] != long.class
                    || !types[1].isInstance(materializer) || !CompletionStage.class.isAssignableFrom(method.getReturnType())) {
                continue;
            }
            method.setAccessible(true);
            CompletionStage<?> strict = (CompletionStage<?>) method.invoke(entity, 1000L, materializer);
            try {
                Object data = SpringCalls.get(strict.toCompletableFuture().get(2, TimeUnit.SECONDS), "getData");
                ByteBuffer buffer = (ByteBuffer) SpringCalls.get(data, "asByteBuffer");
                byte[] bytes = new byte[buffer.remaining()];
                buffer.get(bytes);
                return SpringCalls.body(bytes);
            } catch (InterruptedException late) {
                Thread.currentThread().interrupt();
                throw new TimeoutException();
            }
        }
        throw new NoSuchMethodException("toStrict");
    }

    private String row() throws Exception {
        String fields = "{\"ns\":" + time
                + ",\"method\":" + SpringCalls.quote((String) SpringCalls.get(SpringCalls.get(request, "method"), "value"))
                + ",\"target\":" + SpringCalls.quote(SpringCalls.get(SpringCalls.get(request, "uri"), "toRelative").toString());
        boolean handled = (boolean) SpringCalls.get(result, "handled");
        String upload = "";
        String answer = "";
        boolean partial = false;
        boolean incomplete = false;
        try {
            upload = body(SpringCalls.get(request, "entity"));
        } catch (ExecutionException | TimeoutException | InvocationTargetException consumed) {
            partial = true;
        }
        try {
            if (handled) answer = body(SpringCalls.get(result, "entity"));
        } catch (ExecutionException | TimeoutException | InvocationTargetException broken) {
            incomplete = true;
        }
        if (partial || incomplete) System.err.println("lesstests: incomplete HTTP body at " + time);
        // A rejection has no status and different ones would look equal, so its test always stays in the pick.
        if (partial || !handled) upload = "";
        return fields + (handled ? ",\"status\":" + SpringCalls.get(SpringCalls.get(SpringCalls.get(result, "rawResponse"), "status"), "intValue")
                + ",\"answer_body\":\"" + answer + "\"" : ",\"error\":\"The route rejected the request\"")
                + ",\"request_body\":\"" + upload + "\",\"incomplete_upload\":" + (partial || !handled)
                + ",\"incomplete\":" + (partial || incomplete) + "}\n";
    }

    static synchronized void flush() {
        String path = System.getenv("LESSTESTS_MARKS");
        for (ScalaCalls call : calls) {
            try {
                if (path != null) SuiteMark.append(Path.of(path).resolveSibling("exchanges.jsonl"), call.row());
            } catch (Exception | LinkageError error) {
                SpringCalls.unsupported("in the route test (" + error + ")");
            }
        }
        calls.clear();
    }
}
