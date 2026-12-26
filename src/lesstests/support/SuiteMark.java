package lesstests;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.ByteBuffer;
import java.nio.channels.FileChannel;
import java.nio.channels.FileLock;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Instant;
import java.util.HashMap;
import java.util.Map;

/** One interval on the same clock as the proxy. Forks append to the same file. */
final class SuiteMark {
    enum Outcome { passed, skipped, failed, omitted }

    private static final Map<String, String[]> rules = rules();
    private static final java.util.Set<String> unsuccessful = java.util.concurrent.ConcurrentHashMap.newKeySet();

    private static Map<String, String[]> rules() {
        Map<String, String[]> result = new HashMap<>();
        String path = System.getenv("LESSTESTS_OMIT");
        if (path != null) {
            try {
                for (String line : Files.readAllLines(Path.of(path))) {
                    String[] fields = line.split("\t");
                    result.put(fields[0], fields);
                }
            } catch (IOException error) {
                throw new UncheckedIOException(error);
            }
        }
        return result;
    }

    private static String source(String id) {
        String name = id.split("#", 2)[0].replace('.', '/') + ".class";
        ClassLoader loader = Thread.currentThread().getContextClassLoader();
        if (loader == null) return "";
        try (var stream = loader.getResourceAsStream(name)) {
            if (stream == null) return "";
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(stream.readAllBytes());
            StringBuilder hex = new StringBuilder();
            for (byte value : digest) hex.append(String.format("%02x", value));
            return hex.toString();
        } catch (IOException | NoSuchAlgorithmException error) {
            return "";
        }
    }

    static boolean omit(String id) {
        String[] rule = rules.get(id);
        if (rule == null) return false;
        for (int i = 0; i < rule.length; i += 2) {
            if (!rule[i + 1].equals(source(rule[i]))) return false;
        }
        SuiteMark mark = new SuiteMark();
        mark.test = id;
        mark.end = mark.start;
        mark.outcome = Outcome.omitted;
        mark.write();
        return true;
    }

    String test;
    final long start = now();
    long end;
    Outcome outcome = Outcome.passed;

    static long now() {
        Instant time = Instant.now();
        return time.getEpochSecond() * 1_000_000_000L + time.getNano();
    }

    void include(Outcome status) {
        if (status.compareTo(outcome) > 0) {
            outcome = status;
        }
    }

    void write() {
        String path = System.getenv("LESSTESTS_MARKS");
        if (path == null) {
            return;
        }
        String id = test.replace("\\", "\\\\").replace("\"", "\\\"");
        boolean capture = "1".equals(System.getenv("LESSTESTS_SOURCES"));
        if (capture && (outcome == Outcome.failed || outcome == Outcome.skipped)) unsuccessful.add(test);
        String digest = capture && !unsuccessful.contains(test) ? source(test) : "";
        String extra = digest.isEmpty() ? "" : ",\"source\":\"" + digest + "\"";
        String line = "{\"test\":\"" + id + "\",\"start_ns\":" + start + ",\"end_ns\":" + end
                + ",\"outcome\":\"" + outcome + "\"" + extra + "}\n";
        ByteBuffer bytes = StandardCharsets.UTF_8.encode(line);
        try (FileChannel file = FileChannel.open(Path.of(path), StandardOpenOption.CREATE, StandardOpenOption.APPEND);
             FileLock lock = file.lock()) {
            while (bytes.hasRemaining()) {
                file.write(bytes);
            }
        } catch (IOException error) {
            throw new UncheckedIOException("Cannot append LESSTESTS_MARKS at " + path, error);
        }
    }
}
