package lesstests;

import java.io.ByteArrayOutputStream;
import java.io.FilterInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.net.URI;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.util.Base64;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Set;
import java.util.StringJoiner;
import java.util.WeakHashMap;
import java.util.concurrent.CompletableFuture;

/** Keep client data until the test finishes consuming its response. No optional client is required at compile time. */
public final class SpringCalls {
    private static final Map<Object, SpringCalls> calls = new LinkedHashMap<>();
    private static final Set<Object> cancelled =
            Collections.synchronizedSet(Collections.newSetFromMap(new WeakHashMap<>()));
    private static final Set<Object> saved =
            Collections.synchronizedSet(Collections.newSetFromMap(new WeakHashMap<>()));
    private static final ThreadLocal<SpringCalls> exchanging = new ThreadLocal<>();
    private static boolean unsupported;
    private final long time = SuiteMark.now();
    private String method;
    private String target;
    private int status;
    private byte[] upload = new byte[0];
    private byte[] answer = new byte[0];
    private Copy stream;
    private Object exchange;
    private boolean incomplete;
    private boolean unread;

    private static Object get(Object instance, String name) throws ReflectiveOperationException {
        Method method = instance.getClass().getMethod(name);
        method.setAccessible(true);
        return method.invoke(instance);
    }

    private static Object field(Object owner, String name) throws ReflectiveOperationException {
        Field field = owner.getClass().getDeclaredField(name);
        field.setAccessible(true);
        return field.get(owner);
    }

    private static String target(URI uri) {
        return uri.getRawPath() + (uri.getRawQuery() == null ? "" : "?" + uri.getRawQuery());
    }

    private static String encode(String text) {
        return URLEncoder.encode(text, StandardCharsets.UTF_8);
    }

    public static synchronized void startMvc(Object request) {
        // A failed async dispatch must not keep the provisional status of its first dispatch.
        calls.computeIfAbsent(request, key -> new SpringCalls()).status = 0;
    }

    private void readMvc(Object request) throws ReflectiveOperationException {
        method = (String) get(request, "getMethod");
        target = (String) get(request, "getRequestURI");
        String query = (String) get(request, "getQueryString");
        if (query == null && "GET".equals(method)) {
            // MockMvc's param method can set parameters without a query string.
            StringJoiner params = new StringJoiner("&");
            ((Map<?, ?>) get(request, "getParameterMap")).forEach((name, values) -> {
                for (String value : (String[]) values) params.add(encode(name.toString()) + "=" + encode(value));
            });
            if (params.length() > 0) query = params.toString();
        }
        if (query != null) target += "?" + query;
        upload = (byte[]) get(request, "getContentAsByteArray");
    }

    private String unanswered(Object request) {
        try {
            if (method == null) readMvc(request);
        } catch (Exception error) {
            warn(error);
        }
        String fields = method == null || target == null ? "" : ",\"method\":" + quote(method)
                + ",\"target\":" + quote(target) + ",\"request_body\":\"" + body(upload) + "\""
                + (unread ? ",\"incomplete_upload\":true" : "");
        return "{\"ns\":" + time + ",\"error\":\"No HTTP response\"" + fields + "}\n";
    }

    public static synchronized void mvc(Object result) {
        try {
            Object request = get(result, "getRequest");
            // A thread can get its answer after its test ended. The running test does not own it.
            if (saved.contains(request) && !calls.containsKey(request)) return;
            Object response = get(result, "getResponse");
            // Async dispatch uses the same request twice. Keep its final response.
            SpringCalls call = calls.computeIfAbsent(request, key -> new SpringCalls());
            call.readMvc(request);
            call.status = (int) get(response, "getStatus");
            call.answer = (byte[]) get(response, "getContentAsByteArray");
            call.incomplete = (boolean) get(request, "isAsyncStarted")
                    || request.getClass().getName().contains("Multipart");
        } catch (Exception error) {
            warn(error);
        }
    }

    public static void startExchange() {
        exchanging.set(new SpringCalls());
    }

    /** Keep a call even if the client throws before it has a result. */
    public static synchronized void startWeb(Object connector, Object method, Object uri) {
        // A client filter can send a request again, also from another thread. It stays one call.
        SpringCalls call = exchanging.get();
        if (call == null || saved.contains(call)) return;
        try {
            if (field(connector, "delegate").getClass().getSimpleName().equals("MockMvcHttpConnector")) return;
        } catch (Exception error) {
            warn(error);
            return;
        }
        call.method = method.toString();
        call.target = target((URI) uri);
        // Spring shows the body only after an answer.
        call.unread = !Set.of("GET", "HEAD").contains(call.method);
        calls.put(call, call);
    }

    public static synchronized void web(Object result) {
        SpringCalls call = exchanging.get();
        exchanging.remove();
        try {
            // MockMvcWebTestClient has already passed through MockMvc.
            if (get(result, "getMockServerResult") != null) return;
            if (call == null) call = new SpringCalls();
            else if (calls.remove(call) == null && saved.contains(call)) return;
            call.method = get(result, "getMethod").toString();
            call.target = target((URI) get(result, "getUrl"));
            call.status = (int) get(get(result, "getStatus"), "value");
            call.exchange = result;
            calls.put(result, call);
        } catch (Exception error) {
            warn(error);
        }
    }

    // Spring saves a cancelled prefix with the same callback it uses for a complete body.
    public static Runnable onCancel(Runnable finish, Object recorder) {
        return () -> {
            cancelled.add(recorder);
            finish.run();
        };
    }

    private byte[] recorded(String side) throws ReflectiveOperationException {
        // Calling getResponseBodyContent can subscribe to an unread stream. Only ask the existing sink.
        Object recorder = get(field(exchange, side), "getRecorder");
        Object mono = get(field(recorder, "content"), "asMono");
        CompletableFuture<?> future = (CompletableFuture<?>) get(mono, "toFuture");
        if (!future.isDone()) {
            future.cancel(false);
            incomplete = true;
            return null;
        }
        // The cancellation callback sets the flag before making the prefix available.
        incomplete |= cancelled.contains(recorder);
        return (byte[]) future.join();
    }

    private static boolean restAssured() {
        return StackWalker.getInstance().walk(frames ->
                frames.anyMatch(frame -> frame.getClassName().startsWith("io.restassured.")));
    }

    public static synchronized void startApache(Object request) {
        if (!restAssured() || saved.contains(request)) return;
        SpringCalls call = new SpringCalls();
        try {
            Object line = get(request, "getRequestLine");
            call.method = (String) get(line, "getMethod");
            call.target = target(URI.create((String) get(line, "getUri")));
            calls.put(request, call);
            Object body;
            try {
                body = get(request, "getEntity");
            } catch (NoSuchMethodException absent) {
                return;
            }
            if (body != null) {
                if ((boolean) get(body, "isRepeatable")) {
                    try (InputStream content = (InputStream) get(body, "getContent")) {
                        call.upload = content.readAllBytes();
                    }
                } else call.incomplete = call.unread = true;
            }
        } catch (Exception error) {
            call.incomplete = call.unread = true;
            warn(error);
        }
    }

    public static synchronized void apache(Object response, Object request) {
        SpringCalls call = calls.remove(request);
        if (call == null) return;
        try {
            call.status = (int) get(get(response, "getStatusLine"), "getStatusCode");
            calls.put(response, call);
            Object entity = get(response, "getEntity");
            if (entity != null) {
                Method set = entity.getClass().getMethod("setContent", InputStream.class);
                call.stream = new Copy((InputStream) get(entity, "getContent"), (long) get(entity, "getContentLength"));
                set.invoke(entity, call.stream);
            }
        } catch (Exception error) {
            call.incomplete = true;
            warn(error);
        }
    }

    private static final class Copy extends FilterInputStream {
        final ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        final long length;
        boolean ended;
        boolean skipped;

        Copy(InputStream source, long length) {
            super(source);
            this.length = length;
        }

        @Override
        public long skip(long count) throws IOException {
            long result = in.skip(count);
            skipped |= result > 0;
            return result;
        }

        @Override
        public int read() throws IOException {
            int value = in.read();
            if (value < 0) ended = true;
            else bytes.write(value);
            return value;
        }

        @Override
        public int read(byte[] data, int offset, int size) throws IOException {
            int count = in.read(data, offset, size);
            if (count < 0) ended = true;
            else bytes.write(data, offset, count);
            return count;
        }
    }

    static synchronized void unsupported(String method) {
        if (unsupported) return;
        unsupported = true;
        String message = "unsupported client method " + method + ". Discard this recording.";
        System.err.println("lesstests: " + message);
        String path = System.getenv("LESSTESTS_MARKS");
        if (path != null) {
            SuiteMark.append(Path.of(path).resolveSibling("exchanges.jsonl"), "{\"unsupported\":" + quote(message) + "}\n");
        }
    }

    private static void warn(Exception error) {
        System.err.println("lesstests: could not read exchange (" + error.getClass().getSimpleName() + ")");
    }

    private static String quote(String text) {
        StringBuilder json = new StringBuilder("\"");
        for (char c : text.toCharArray()) {
            if (c < 32) json.append(String.format("\\u%04x", (int) c));
            else {
                if (c == '"' || c == '\\') json.append('\\');
                json.append(c);
            }
        }
        return json.append('"').toString();
    }

    private static String body(byte[] data) {
        return data == null ? "" : Base64.getEncoder().encodeToString(data);
    }

    private String row() {
        try {
            if (exchange != null) {
                upload = recorded("request");
                answer = recorded("response");
            }
            if (stream != null) {
                answer = stream.bytes.toByteArray();
                incomplete |= stream.skipped || (stream.length < 0 ? !stream.ended : stream.length != answer.length);
            }
        } catch (Exception error) {
            incomplete = true;
            warn(error);
        }
        if (incomplete) System.err.println("lesstests: incomplete HTTP body at " + time);
        return "{\"ns\":" + time + ",\"method\":" + quote(method) + ",\"target\":" + quote(target)
                + ",\"status\":" + status + ",\"request_body\":\"" + body(upload) + "\",\"answer_body\":\""
                + body(answer) + "\",\"incomplete\":" + incomplete + "}\n";
    }

    static synchronized void flush() {
        String path = System.getenv("LESSTESTS_MARKS");
        if (path == null) return;
        for (Map.Entry<Object, SpringCalls> entry : calls.entrySet()) {
            SpringCalls call = entry.getValue();
            String row = call.status > 0 ? call.row() : call.unanswered(entry.getKey());
            SuiteMark.append(Path.of(path).resolveSibling("exchanges.jsonl"), row);
        }
        saved.addAll(calls.keySet());
        calls.clear();
    }
}
