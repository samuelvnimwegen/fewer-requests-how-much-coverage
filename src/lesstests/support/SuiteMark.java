package lesstests;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.ByteBuffer;
import java.nio.channels.FileChannel;
import java.nio.channels.FileLock;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.time.Instant;

/** One interval on the same clock as the proxy. Forks append to the same file. */
final class SuiteMark {
    enum Outcome { passed, skipped, failed }

    static Runnable afterTest = () -> {};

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
        String line = "{\"test\":\"" + id + "\",\"start_ns\":" + start + ",\"end_ns\":" + end
                + ",\"outcome\":\"" + outcome + "\"}\n";
        append(Path.of(path), line);
        afterTest.run();
    }

    static synchronized void append(Path path, String line) {
        ByteBuffer bytes = StandardCharsets.UTF_8.encode(line);
        try (FileChannel file = FileChannel.open(path, StandardOpenOption.CREATE, StandardOpenOption.APPEND);
             FileLock lock = file.lock()) {
            while (bytes.hasRemaining()) {
                file.write(bytes);
            }
        } catch (IOException error) {
            throw new UncheckedIOException("Cannot append to " + path, error);
        }
    }
}
