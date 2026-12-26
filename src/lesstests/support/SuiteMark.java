package lesstests;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.math.BigInteger;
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

/** One interval on the same clock as the proxy. Forks append to the same file. */
final class SuiteMark {
    enum Outcome { passed, skipped, failed }

    static Runnable afterTest;
    private static boolean broken;

    static void begin() {
        update(false);
    }

    static void finish() {
        if (broken) return;
        if (afterTest != null) afterTest.run();
        update(true);
    }

    private static void update(boolean finished) {
        String path = System.getenv("LESSTESTS_MARKS");
        if (path == null) return;
        Path marks = Path.of(path);
        try {
            if (afterTest != null) status(marks.resolveSibling("exchanges.jsonl"), finished);
            status(marks, finished);
        } catch (IOException | NoSuchAlgorithmException error) {
            broken = true;
            throw new IllegalStateException("Cannot verify the test logs. Use a fresh run folder.", error);
        }
    }

    private static void status(Path log, boolean finished) throws IOException, NoSuchAlgorithmException {
        Path status = log.resolveSibling(log.getFileName() + ".status");
        if (finished) {
            Files.writeString(status, summary(log));
        } else {
            // An interrupted earlier fork must not be certified by the next one.
            if (Files.exists(status) && !Files.readString(status).equals(summary(log))) {
                throw new IOException("Incomplete log " + log);
            }
            Files.writeString(status, "started\n");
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
        String line = "{\"test\":\"" + id + "\",\"start_ns\":" + start + ",\"end_ns\":" + end
                + ",\"row\":\"" + row + "\",\"outcome\":\"" + outcome + "\"}\n";
        append(Path.of(path), line);
        if (afterTest != null) afterTest.run();
    }

    static synchronized void append(Path path, String line) {
        ByteBuffer bytes = StandardCharsets.UTF_8.encode(line);
        try (FileChannel file = FileChannel.open(path, StandardOpenOption.CREATE, StandardOpenOption.APPEND);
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
