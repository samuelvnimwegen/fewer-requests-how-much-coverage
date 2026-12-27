package lesstests;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.math.BigInteger;
import java.net.URI;
import java.net.URL;
import java.nio.ByteBuffer;
import java.nio.channels.FileChannel;
import java.nio.channels.FileLock;
import java.nio.charset.StandardCharsets;
import java.nio.file.FileAlreadyExistsException;
import java.nio.file.FileVisitOption;
import java.nio.file.FileVisitResult;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.SimpleFileVisitor;
import java.nio.file.StandardOpenOption;
import java.nio.file.attribute.BasicFileAttributes;
import java.nio.file.attribute.PosixFilePermissions;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Instant;
import java.util.ArrayList;
import java.util.EnumSet;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.TreeSet;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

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
                    // The first line has no test but every other file that the recorded suite had.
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
        try {
            return SuiteFiles.source(id);
        } catch (IOException error) {
            return "";
        }
    }

    static boolean omit(String id) {
        String[] rule = rules.get(id);
        if (rule == null || SuiteFiles.edited(id, rules.get(""))) return false;
        for (int i = 0; i < rule.length; i += 2) {
            if (!rule[i + 1].equals(source(rule[i]))) return false;
        }
        SuiteMark mark = new SuiteMark();
        mark.test = id;
        mark.end = mark.start;
        mark.outcome = Outcome.omitted;
        discover(mark::write);
        return true;
    }

    /** Surefire can discover methods in a process that never starts a test plan. */
    static void discover(Runnable write) {
        boolean discovery = !active;
        if (discovery) begin();
        write.run();
        if (discovery) finish();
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

    static String text(String value) {
        return '"' + value.replace("\\", "\\\\").replace("\"", "\\\"") + '"';
    }

    void write() {
        String path = System.getenv("LESSTESTS_MARKS");
        if (path == null) {
            return;
        }
        boolean capture = "1".equals(System.getenv("LESSTESTS_SOURCES"));
        if (capture && (outcome == Outcome.failed || outcome == Outcome.skipped)) unsuccessful.add(test);
        String digest = capture && !unsuccessful.contains(test) ? source(test) : "";
        String extra = digest.isEmpty() ? "" : ",\"source\":\"" + digest + "\"" + SuiteFiles.first(test);
        String line = "{\"test\":" + text(test) + ",\"start_ns\":" + start + ",\"end_ns\":" + end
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

/** The compiled classes and resources of the tests. A change of a file that is no test can change every test. */
final class SuiteFiles {
    private static final Pattern TEST = Pattern.compile("Lorg/(junit/(Test|jupiter/(api/(Test|RepeatedTest|TestFactory"
            + "|TestTemplate|Nested)|params/ParameterizedTest))|testng/annotations/Test);");
    private static final Pattern NAME = Pattern.compile("[\\w/.$\\x80-\\xff]+");
    private static final List<String> BUILDS = List.of(
            "pom.xml", "build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts");
    private static final Pattern SETTINGS = Pattern.compile("(.*/)?(pom\\.xml|(?!lesstests)[^/]*\\.gradle(\\.kts)?"
            + "|gradle(-wrapper)?\\.properties|[^/]*\\.versions\\.toml|(buildSrc|build-logic|\\.mvn)/.*)");
    private static final Pattern SKIPPED = Pattern.compile("\\.(?!mvn$).*|node_modules");
    private static final Pattern OUTPUT = Pattern.compile("target|build|out");
    private static boolean written;
    private static Boolean edited;

    private static Path file(String id) {
        ClassLoader loader = Thread.currentThread().getContextClassLoader();
        URL url = loader == null ? null : loader.getResource(id.split("#", 2)[0].replace('.', '/') + ".class");
        return url == null || !url.getProtocol().equals("file") ? null : Path.of(URI.create(url.toString()));
    }

    private static String hash(byte[] data) {
        try {
            return String.format("%064x", new BigInteger(1, MessageDigest.getInstance("SHA-256").digest(data)));
        } catch (NoSuchAlgorithmException error) {
            throw new IllegalStateException(error);
        }
    }

    /** One Java file can give several classes, such as a nested class or a record. */
    private static String family(String name) {
        return name.replaceFirst("(\\$[^/]*)?\\.class$", "");
    }

    static String source(String id) throws IOException {
        Path file = file(id);
        if (file == null) return "";
        String family = family(file.getFileName().toString());
        Map<String, String> found = new TreeMap<>();
        try (var files = Files.list(file.getParent())) {
            for (Path path : (Iterable<Path>) files::iterator) {
                String name = path.getFileName().toString();
                if (name.endsWith(".class") && family(name).equals(family)) found.put(name, hash(Files.readAllBytes(path)));
            }
        }
        if (found.size() == 1) return found.values().iterator().next();
        StringBuilder all = new StringBuilder();
        found.forEach((name, digest) -> all.append(name).append('\0').append(digest));
        return hash(all.toString().getBytes(StandardCharsets.UTF_8));
    }

    /** Gradle writes each language and the resources to a folder of their own. */
    private static List<Path> roots(Path root) throws IOException {
        Path classes = root.getParent() == null ? null : root.getParent().getParent();
        if (classes == null || classes.getParent() == null || !classes.endsWith("classes")) return List.of(root);
        List<Path> roots = new ArrayList<>();
        try (var languages = Files.list(classes)) {
            languages.sorted().map(folder -> folder.resolve(root.getFileName())).forEach(roots::add);
        }
        roots.add(classes.resolveSibling("resources").resolve(root.getFileName()));
        roots.removeIf(folder -> !Files.isDirectory(folder));
        return roots;
    }

    private static boolean builds(Path folder) {
        return folder != null && BUILDS.stream().anyMatch(name -> Files.isRegularFile(folder.resolve(name)));
    }

    /** Give the outermost folder with a build file, but stay inside the repository. */
    private static Path project(Path folder) {
        Path top = folder;
        for (Path at = folder; at != null; at = at.getParent()) {
            if (builds(at)) top = at;
            if (Files.exists(at.resolve(".git"))) break;
        }
        return top;
    }

    /** Every build file of the project counts, since a parent or another module can set a version or a property. */
    private static Map<String, String> settings(Path project) throws IOException {
        Map<String, String> found = new TreeMap<>();
        Files.walkFileTree(project, new SimpleFileVisitor<>() {
            @Override
            public FileVisitResult preVisitDirectory(Path folder, BasicFileAttributes attributes) {
                if (folder.equals(project)) return FileVisitResult.CONTINUE;
                String name = folder.getFileName().toString();
                boolean output = OUTPUT.matcher(name).matches() && builds(folder.getParent()) && !builds(folder);
                boolean skipped = output || SKIPPED.matcher(name).matches();
                return skipped ? FileVisitResult.SKIP_SUBTREE : FileVisitResult.CONTINUE;
            }

            @Override
            public FileVisitResult visitFile(Path file, BasicFileAttributes attributes) throws IOException {
                String name = project.relativize(file).toString().replace('\\', '/');
                if (SETTINGS.matcher(name).matches() && Files.isRegularFile(file)) {
                    found.put("jvm/build file " + name, hash(Files.readAllBytes(file)));
                }
                return FileVisitResult.CONTINUE;
            }

            @Override
            public FileVisitResult visitFileFailed(Path file, IOException error) {
                // A service in the project can keep data that only it may read.
                return FileVisitResult.CONTINUE;
            }
        });
        return found;
    }

    /** Leave out the test classes, except one that another class names. DailyPlan compares the same files. */
    private static Map<String, String> read(String id) throws IOException {
        Path root = file(id);
        if (root == null) return Map.of();
        for (int i = id.split("#", 2)[0].split("\\.").length; i > 0; i--) root = root.getParent();
        Map<String, String> found = new TreeMap<>(), classes = new TreeMap<>();
        for (Path folder : roots(root)) {
            try (var files = Files.walk(folder, FileVisitOption.FOLLOW_LINKS)) {
                for (Path path : (Iterable<Path>) files.filter(Files::isRegularFile)::iterator) {
                    String name = folder.relativize(path).toString().replace('\\', '/');
                    byte[] data = Files.readAllBytes(path);
                    found.merge(name, hash(data), (one, two) -> hash((one + two).getBytes(StandardCharsets.UTF_8)));
                    if (name.endsWith(".class")) classes.merge(name, new String(data, StandardCharsets.ISO_8859_1), String::concat);
                }
            }
        }
        Set<String> tests = new HashSet<>();
        classes.forEach((name, text) -> { if (TEST.matcher(text).find()) tests.add(family(name)); });
        Set<String> used = new HashSet<>();
        classes.forEach((name, text) -> {
            // A suite only lists its test classes.
            if (text.contains("/Suite;")) return;
            Matcher names = NAME.matcher(text);
            while (names.find()) {
                String word = names.group().replace('.', '/');
                // The length of a name or an L can stand right before it.
                for (int i = 0; i < Math.min(3, word.length()); i++) {
                    String other = family(word.substring(i) + ".class");
                    if (tests.contains(other) && !other.equals(family(name))) used.add(other);
                }
            }
        });
        tests.removeAll(used);
        Map<String, String> result = settings(project(root));
        found.forEach((name, digest) -> {
            if (!name.endsWith(".class") || !tests.contains(family(name))) result.put("jvm/" + name, digest);
        });
        return result;
    }

    /** Give the files once per process. */
    static synchronized String first(String id) {
        if (written) return "";
        written = true;
        StringBuilder json = new StringBuilder();
        try {
            read(id).forEach((name, digest) -> json.append(json.length() == 0 ? "" : ",").append(SuiteMark.text(name))
                    .append(":\"").append(digest).append('"'));
        } catch (IOException | UncheckedIOException error) {
            // No run gives this hash, so every test stays in.
            json.setLength(0);
            json.append("\"jvm/ unreadable\":\"").append("0".repeat(64)).append('"');
        }
        return ",\"opened\":{" + json + "}";
    }

    static synchronized boolean edited(String id, String[] recorded) {
        if (recorded == null) return false;
        if (edited == null) {
            Map<String, String> before = new TreeMap<>(), now;
            for (int i = 1; i < recorded.length; i += 2) before.put(recorded[i], recorded[i + 1]);
            try {
                now = read(id);
            } catch (IOException | UncheckedIOException error) {
                now = Map.of();
            }
            Set<String> names = new TreeSet<>(before.keySet());
            names.addAll(now.keySet());
            Map<String, String> current = now;
            names.removeIf(name -> before.getOrDefault(name, "").equals(current.get(name)));
            edited = !names.isEmpty();
            String path = System.getenv("LESSTESTS_MARKS");
            if (edited && path != null) {
                String line = "{\"changed\":" + SuiteMark.text(names.iterator().next()) + "}\n";
                SuiteMark.discover(() -> SuiteMark.append(Path.of(path), line));
            }
        }
        return edited;
    }
}
