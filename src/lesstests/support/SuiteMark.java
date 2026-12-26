package lesstests;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.math.BigInteger;
import java.nio.ByteBuffer;
import java.nio.channels.FileChannel;
import java.nio.channels.FileLock;
import java.nio.charset.StandardCharsets;
import java.nio.file.FileAlreadyExistsException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.nio.file.attribute.PosixFilePermissions;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Instant;
import java.util.EnumSet;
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
        // Surefire can discover methods in a process that never starts a test plan.
        boolean discovery = !active;
        if (discovery) begin();
        mark.write();
        if (discovery) finish();
        return true;
    }

    static Runnable afterTest;
    private static boolean broken;
    private static boolean active;

    static void begin() {
        if (!active) update(false);
        active = true;
    }

    static void finish() {
        if (broken) return;
        if (afterTest != null) afterTest.run();
        update(true);
        active = false;
    }

    private static void update(boolean finished) {
        String path = System.getenv("LESSTESTS_MARKS");
        if (path == null) return;
        Path marks = Path.of(path);
        Path owner = marks.resolveSibling(marks.getFileName() + ".active");
        try {
            if (!finished) {
                try {
                    Files.createFile(owner);
                } catch (FileAlreadyExistsException overlap) {
                    // A later successful finish cannot erase the refusal of another fork.
                    append(marks, "{\"error\":\"Overlapping or interrupted JVM plans. Use one fork and a fresh run folder.\"}\n");
                    throw overlap;
                }
            }
            if (afterTest != null) status(marks.resolveSibling("exchanges.jsonl"), finished);
            status(marks, finished);
            if (finished) Files.delete(owner);
        } catch (IOException | NoSuchAlgorithmException error) {
            broken = true;
            throw new IllegalStateException("Cannot verify the test logs. Use a fresh run folder.", error);
        }
    }

    private static void status(Path log, boolean finished) throws IOException, NoSuchAlgorithmException {
        Path status = log.resolveSibling(log.getFileName() + ".status");
        if (finished) {
            writeStatus(status, summary(log));
        } else {
            // An interrupted earlier fork must not be certified by the next one.
            if (Files.exists(status) && !Files.readString(status).equals(summary(log))) {
                throw new IOException("Incomplete log " + log);
            }
            writeStatus(status, "started\n");
        }
    }

    private static void writeStatus(Path status, String text) throws IOException {
        try (FileChannel file = open(status)) {
            file.truncate(0);
            ByteBuffer bytes = StandardCharsets.UTF_8.encode(text);
            while (bytes.hasRemaining()) file.write(bytes);
        }
    }

    private static String summary(Path log) throws IOException, NoSuchAlgorithmException {
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        long count = 0;
        if (Files.exists(log)) {
            try (var input = Files.newInputStream(log)) {
                byte[] buffer = new byte[65536];
                for (int n; (n = input.read(buffer)) != -1;) {
                    digest.update(buffer, 0, n);
                    for (int i = 0; i < n; i++) if (buffer[i] == '\n') count++;
                }
            }
        }
        return "started\ncomplete " + count + " " + String.format("%064x", new BigInteger(1, digest.digest())) + "\n";
    }

    String test;
    String row = "data";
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
                + ",\"row\":\"" + row + "\",\"outcome\":\"" + outcome + "\"" + extra + "}\n";
        append(Path.of(path), line);
        if (afterTest != null) afterTest.run();
    }

    private static FileChannel open(Path path) throws IOException {
        var options = EnumSet.of(StandardOpenOption.CREATE, StandardOpenOption.APPEND);
        if (!path.getFileSystem().supportedFileAttributeViews().contains("posix")) {
            return FileChannel.open(path, options);
        }
        var permissions = PosixFilePermissions.fromString("rw-------");
        FileChannel file = FileChannel.open(path, options, PosixFilePermissions.asFileAttribute(permissions));
        try {
            Files.setPosixFilePermissions(path, permissions);
            return file;
        } catch (IOException error) {
            file.close();
            throw error;
        }
    }

    static synchronized void append(Path path, String line) {
        ByteBuffer bytes = StandardCharsets.UTF_8.encode(line);
        try (FileChannel file = open(path);
             FileLock lock = file.lock()) {
            while (bytes.hasRemaining()) {
                file.write(bytes);
            }
        } catch (IOException error) {
            broken = true;
            throw new UncheckedIOException("Cannot append to " + path, error);
        }
    }
}
