package lesstests;

import java.io.File;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.math.BigInteger;
import java.net.URI;
import java.net.URL;
import java.nio.ByteBuffer;
import java.nio.channels.ClosedByInterruptException;
import java.nio.channels.FileChannel;
import java.nio.channels.FileLock;
import java.nio.channels.FileLockInterruptionException;
import java.nio.charset.StandardCharsets;
import java.nio.file.FileAlreadyExistsException;
import java.nio.file.FileSystems;
import java.nio.file.FileVisitOption;
import java.nio.file.FileVisitResult;
import java.nio.file.Files;
import java.nio.file.InvalidPathException;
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

    private static final Pattern ROW = Pattern.compile(
            "^\\{\"test\":\"([^\"\\\\]+)\",.*?\"outcome\":\"(?:passed\",\"source\":\"(\\w+)|\\w+)\"");
    static final Map<String, String[]> rules = rules();
    private static Map<String, String> passed;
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
        if (rule == null || SuiteFiles.edited(id)) return false;
        for (int i = 0; i < rule.length; i += 2) {
            String source = source(rule[i]);
            if (i > 0 && source.isEmpty()) source = passed().getOrDefault(rule[i], "");
            if (!rule[i + 1].equals(source)) return false;
        }
        SuiteMark mark = new SuiteMark();
        mark.test = id;
        mark.end = mark.start;
        mark.outcome = Outcome.omitted;
        discover(mark::write);
        return true;
    }

    /** A covering test of another module must have passed earlier in this build. Its row has a hash if it is unchanged. */
    private static synchronized Map<String, String> passed() {
        if (passed == null) {
            passed = new HashMap<>();
            String path = System.getenv("LESSTESTS_MARKS");
            if (path == null || !Files.exists(Path.of(path))) return passed;
            try {
                for (String line : Files.readAllLines(Path.of(path))) {
                    Matcher row = ROW.matcher(line);
                    if (row.find()) passed.merge(row.group(1), row.group(2) == null ? "" : row.group(2), (a, b) -> a.equals(b) ? a : "");
                }
            } catch (IOException error) {
                passed.clear();
            }
        }
        return passed;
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
        flush();
        update(true);
        active = false;
    }

    private static void flush() {
        if (afterTest == null) return;
        try {
            // A recorder can wait for the rest of a body here.
            uninterrupted(afterTest::run);
        } catch (IOException error) {
            throw new UncheckedIOException(error);
        }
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
        uninterrupted(() -> {
            try (FileChannel file = open(status)) {
                file.truncate(0);
                ByteBuffer bytes = StandardCharsets.UTF_8.encode(text);
                while (bytes.hasRemaining()) file.write(bytes);
            }
        });
    }

    interface Work {
        void run() throws IOException;
    }

    /** A test can leave its thread interrupted. Java then closes a log instead of writing it. The test keeps its flag. */
    static void uninterrupted(Work work) throws IOException {
        boolean interrupted = Thread.interrupted();
        try {
            work.run();
        } catch (ClosedByInterruptException | FileLockInterruptionException late) {
            // A timeout can come in the middle, so try once more.
            interrupted = true;
            Thread.interrupted();
            work.run();
        } finally {
            if (interrupted) Thread.currentThread().interrupt();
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
    // The rows inside a method and their ends. A build tool can run one of them again.
    StringBuilder rows;
    // A build tool can run a failed test again in a new run of the framework.
    int attempt;
    // Two JVMs can run the same class, and each counts its own attempts.
    String jvm;
    private String openRow;
    long start = now();
    long end;
    Outcome outcome = Outcome.passed;

    static long now() {
        Instant time = Instant.now();
        return time.getEpochSecond() * 1_000_000_000L + time.getNano();
    }

    static String key(String id) {
        return java.util.UUID.nameUUIDFromBytes(id.getBytes(StandardCharsets.UTF_8)).toString();
    }

    /** Rows that run at the same time have no windows of their own, so the join has to say that. */
    void startRow(String id) {
        if (openRow != null) rows = null;
        openRow = id;
    }

    void endRow(String id) {
        openRow = null;
        if (rows != null) rows.append(rows.length() == 0 ? "" : ",").append("[\"").append(key(id)).append("\",").append(now()).append("]");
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
        // A test without a hash counts as changed.
        String digest = capture && !unsuccessful.contains(test) && !SuiteFiles.edited(test) ? source(test) : "";
        String extra = digest.isEmpty() ? "" : ",\"source\":\"" + digest + "\"" + SuiteFiles.first(test);
        if (rows != null) extra += ",\"rows\":[" + rows + "]";
        if (attempt > 0) extra += ",\"attempt\":" + attempt;
        if (jvm != null) extra += ",\"jvm\":" + text(jvm);
        String line = "{\"test\":" + text(test) + ",\"start_ns\":" + start + ",\"end_ns\":" + end
                + ",\"row\":\"" + row + "\",\"outcome\":\"" + outcome + "\"" + extra + "}\n";
        append(Path.of(path), line);
        flush();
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
        try {
            uninterrupted(() -> {
                try (FileChannel file = open(path);
                     FileLock lock = file.lock()) {
                    // A second try goes on after the bytes of the first one.
                    while (bytes.hasRemaining()) file.write(bytes);
                }
            });
        } catch (IOException error) {
            broken = true;
            throw new UncheckedIOException("Cannot append to " + path, error);
        }
    }
}

/**
 * The compiled classes and resources of the tests in one module. A change of a file that is no test can change every
 * test of the module. JvmFiles compares the same files.
 */
final class SuiteFiles {
    private static final Pattern TEST = Pattern.compile("Lorg/(junit/(Test|jupiter/(api/(Test|RepeatedTest|TestFactory"
            + "|TestTemplate|Nested)|params/ParameterizedTest))|testng/annotations/Test);");
    private static final Pattern LIBRARY = Pattern.compile("org/(junit|testng)/|io/restassured/");
    private static final Pattern TEST_JAR = Pattern.compile("-(tests?|test-fixtures)\\.jar$");
    private static final Pattern NAME = Pattern.compile("[\\w/.$\\x80-\\xff]+");
    private static final List<String> BUILDS = List.of(
            "pom.xml", "build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts");
    private static final Pattern SETTINGS = Pattern.compile("(.*/)?(pom\\.xml|(?!lesstests)[^/]*\\.gradle(\\.kts)?"
            + "|(gradle(-wrapper)?|versions)\\.properties|[^/]*(\\.versions\\.toml|\\.lockfile)"
            + "|gradle/verification-metadata\\.xml|(buildSrc|build-logic|\\.mvn)/.*)");
    private static final Pattern SKIPPED = Pattern.compile("\\.(?!mvn$).*|node_modules");
    private static final Pattern OUTPUT = Pattern.compile("target|build|out");
    private static final Pattern SCRIPT = Pattern.compile("pom\\.xml|.*\\.gradle(\\.kts)?");
    private static final Pattern PLACE = Pattern.compile("\\$(rootDir|projectDir|\\{(rootDir|projectDir|(project\\.)?basedir"
            + "|(rootProject|project)\\.(rootDir|projectDir)|maven\\.multiModuleProjectDirectory"
            + "|session\\.executionRootDirectory)\\})/");
    private static final Pattern NAMED = Pattern.compile("(?<=[>\"'])[^<>\"'$*?|:\\\\\\x00]{1,500}(?=[<\"'])");
    private static final Pattern PACKAGES = Pattern.compile("node_modules|\\.m2|\\.gradle|\\.git|\\.idea");
    // A build or a compiler reads the sources. The rest comes from an editor or the system.
    private static final Pattern NO_DATA = Pattern.compile(".*(\\.(java|kt|groovy)|~)|\\.DS_Store|Thumbs\\.db");
    private static final Map<Path, SuiteFiles> modules = new HashMap<>();

    private final List<Path> roots;
    private final Path project;
    private final String prefix;
    private final Map<String, String> found = new TreeMap<>();
    private final Map<String, String> classes = new TreeMap<>();
    private final Map<String, String> resources = new TreeMap<>();
    private boolean written;
    private Boolean edited;

    private SuiteFiles(List<Path> roots) {
        this.roots = roots;
        project = project(roots.get(0));
        prefix = "jvm/" + label(roots.get(0)) + "//";
    }

    private static Path file(String id) {
        ClassLoader loader = Thread.currentThread().getContextClassLoader();
        URL url = loader == null ? null : loader.getResource(id.split("#", 2)[0].replace('.', '/') + ".class");
        return url == null || !url.getProtocol().equals("file") ? null : Path.of(URI.create(url.toString()));
    }

    /** One process can run the tests of several folders. */
    private static SuiteFiles of(String id) {
        Path root = file(id);
        if (root == null) return null;
        for (int i = id.split("#", 2)[0].split("\\.").length; i > 0; i--) root = root.getParent();
        try {
            List<Path> roots = roots(root.normalize());
            return modules.computeIfAbsent(roots.get(0), first -> new SuiteFiles(roots));
        } catch (IOException error) {
            return null;
        }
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

    private String label(Path path) {
        return project.relativize(path).toString().replace('\\', '/');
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

    /** Find what the build itself put on the class path. Packages do not count. */
    private Map<String, Path> others() throws IOException {
        Map<String, Path> others = new TreeMap<>();
        boolean known = false;
        for (String property : List.of("java.class.path", "jdk.module.path")) {
            for (String part : System.getProperty(property, "").split(File.pathSeparator)) {
                Path path = Path.of(part).toAbsolutePath().normalize();
                if (part.isEmpty() || !Files.exists(path)) continue;
                String name = String.valueOf(path.getFileName());
                known |= roots.contains(path);
                if (roots.contains(path)) continue;
                // CI often keeps its packages in .m2 or .gradle inside the project.
                if (path.startsWith(project) && !("/" + label(path)).contains("/.")) others.put(label(path), path);
                else if (name.endsWith(".jar") && (name.contains("SNAPSHOT") || TEST_JAR.matcher(name).find())) others.put(name, path);
            }
        }
        if (!known) throw new IOException("Unknown class path");
        return others;
    }

    /** Every build file of the project counts, since a parent or another module can set a version or a property. */
    private void settings() throws IOException {
        Set<Path> named = new TreeSet<>();
        Path home = home();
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
                String name = label(file);
                if (SETTINGS.matcher(name).matches() && Files.isRegularFile(file)) {
                    byte[] data = Files.readAllBytes(file);
                    found.put("build file " + name, hash(data));
                    if (SCRIPT.matcher(file.getFileName().toString()).matches()) {
                        Matcher names = NAMED.matcher(PLACE.matcher(new String(data, StandardCharsets.UTF_8)).replaceAll(""));
                        while (names.find()) {
                            // A parent can name a file that each module has in its own folder.
                            for (Path folder : List.of(file.getParent(), project, home)) {
                                try {
                                    named.add(folder.resolve(names.group().strip()).normalize());
                                } catch (InvalidPathException error) {
                                    // This text is no path.
                                }
                            }
                        }
                    }
                }
                return FileVisitResult.CONTINUE;
            }

            @Override
            public FileVisitResult visitFileFailed(Path file, IOException error) {
                // A service in the project can keep data that only it may read.
                return FileVisitResult.CONTINUE;
            }
        });
        for (Path file : named) if (counts(file)) found.put("build file " + label(file), hash(Files.readAllBytes(file)));
    }

    /** A file that a build file names counts, but not an output, a package or a file elsewhere. */
    private boolean counts(Path file) {
        if (!file.startsWith(project) || !Files.isRegularFile(file)) return false;
        for (Path at = file.getParent(); !at.equals(project); at = at.getParent()) {
            String part = at.getFileName().toString();
            if (PACKAGES.matcher(part).matches() || OUTPUT.matcher(part).matches() && !builds(at)) return false;
        }
        return true;
    }

    /** Give the folder of the module. In Gradle it may have no build file. */
    private Path home() {
        for (Path at = roots.get(0); at != null && at.startsWith(project); at = at.getParent()) {
            if (Files.isDirectory(at.resolve("src/test"))) return at;
        }
        return project;
    }

    /** A test can read a file next to its source by path. No build copies such a file to the resources. */
    private void data() throws IOException {
        Path home = home();
        for (String language : List.of("java", "kotlin", "groovy")) {
            Path folder = home.resolve("src/test").resolve(language);
            if (!Files.isDirectory(folder)) continue;
            try (var files = Files.walk(folder, FileVisitOption.FOLLOW_LINKS)) {
                for (Path path : (Iterable<Path>) files.filter(Files::isRegularFile)::iterator) {
                    if (NO_DATA.matcher(path.getFileName().toString()).matches()) continue;
                    found.put(home.relativize(path).toString().replace('\\', '/'), hash(Files.readAllBytes(path)));
                }
            }
        }
    }

    private void add(String prefix, Path folder) throws IOException {
        Map<String, String> texts = new TreeMap<>(), digests = new TreeMap<>(), notes = new TreeMap<>();
        try (var files = Files.walk(folder, FileVisitOption.FOLLOW_LINKS)) {
            for (Path path : (Iterable<Path>) files.filter(Files::isRegularFile)::iterator) {
                String name = folder.relativize(path).toString().replace('\\', '/');
                // Each build writes a new date to these files of a jar.
                if (!prefix.isEmpty() && name.matches("META-INF/(MANIFEST\\.MF|maven/.*)")) continue;
                byte[] data = Files.readAllBytes(path);
                digests.put(prefix + name, hash(data));
                String text = new String(data, StandardCharsets.ISO_8859_1);
                if (name.endsWith(".class")) texts.put(prefix + name, text);
                // A testng.xml only lists its test classes.
                else if (data.length < 1 << 20 && !text.contains("<suite")) notes.put(prefix + name, text);
            }
        }
        // A recording can keep the jar with this listener inside the project.
        if (!prefix.isEmpty() && texts.containsKey(prefix + "lesstests/SuiteMark.class")) return;
        String last = prefix.replaceFirst("//$", "").replaceFirst(".*/", "");
        boolean tests = last.endsWith(".jar") ? TEST_JAR.matcher(last).find() : last.toLowerCase().contains("test");
        // Other modules can also share helpers for tests as normal classes.
        if (!prefix.isEmpty() && !tests && texts.values().stream().noneMatch(text -> LIBRARY.matcher(text).find())) return;
        digests.forEach((name, digest) -> found.merge(name, digest, (one, two) -> hash((one + two).getBytes(StandardCharsets.UTF_8))));
        texts.forEach((name, text) -> classes.merge(name, text, String::concat));
        notes.forEach((name, text) -> resources.merge(name, text, String::concat));
    }

    /** Leave out the test classes, except one that another class names. */
    private Map<String, String> read() throws IOException {
        found.clear();
        classes.clear();
        resources.clear();
        for (Path folder : roots) add("", folder);
        settings();
        data();
        for (var other : others().entrySet()) {
            Path path = other.getValue();
            if (Files.isDirectory(path)) {
                add(other.getKey() + "//", path);
            } else if (path.toString().endsWith(".jar")) {
                try (var jar = FileSystems.newFileSystem(path, (ClassLoader) null)) {
                    add(other.getKey() + "//", jar.getPath("/"));
                }
            }
        }
        Set<String> tests = new HashSet<>(), names = new HashSet<>(), used = new HashSet<>();
        classes.forEach((name, text) -> { if (TEST.matcher(text).find()) tests.add(family(name)); });
        for (String test : tests) names.add(test.replaceFirst(".*//", ""));
        // A service file or spring.factories can name a class inside a test class.
        resources.putAll(classes);
        resources.forEach((name, text) -> {
            // A suite only lists its test classes.
            if (text.contains("/Suite;")) return;
            String own = family(name).replaceFirst(".*//", "");
            Matcher words = NAME.matcher(text);
            while (words.find()) {
                String word = words.group().replace('.', '/');
                // The length of a name or an L can stand right before it.
                for (int i = 0; i < Math.min(3, word.length()); i++) {
                    String other = family(word.substring(i) + ".class");
                    if (names.contains(other) && !other.equals(own)) used.add(other);
                }
            }
        });
        // The plan knows the folder by this line, also without any other file.
        Map<String, String> result = new TreeMap<>(Map.of(prefix, hash(new byte[0])));
        found.forEach((name, digest) -> {
            String test = family(name);
            boolean left = name.endsWith(".class") && tests.contains(test) && !used.contains(test.replaceFirst(".*//", ""));
            if (!left) result.put(prefix + name, digest);
        });
        found.clear();
        classes.clear();
        resources.clear();
        return result;
    }

    /** Give the files once per module and process. */
    static synchronized String first(String id) {
        SuiteFiles module = of(id);
        if (module == null || module.written) return "";
        module.written = true;
        StringBuilder json = new StringBuilder();
        try {
            module.read().forEach((name, digest) -> json.append(json.length() == 0 ? "" : ",").append(SuiteMark.text(name))
                    .append(":\"").append(digest).append('"'));
        } catch (IOException | UncheckedIOException error) {
            // No run gives this hash, so every test stays in.
            json.setLength(0);
            json.append(SuiteMark.text(module.prefix + " unreadable")).append(":\"").append("0".repeat(64)).append('"');
        }
        return ",\"opened\":{" + json + "}";
    }

    static synchronized boolean edited(String id) {
        String[] recorded = SuiteMark.rules.get("");
        SuiteFiles module = recorded == null ? null : of(id);
        if (module == null) return false;
        if (module.edited == null) {
            Map<String, String> before = new TreeMap<>(), now;
            for (int i = 1; i < recorded.length; i += 2) {
                if (recorded[i].startsWith(module.prefix)) before.put(recorded[i], recorded[i + 1]);
            }
            try {
                now = module.read();
            } catch (IOException | UncheckedIOException error) {
                now = Map.of();
            }
            Set<String> names = new TreeSet<>(before.keySet());
            names.addAll(now.keySet());
            Map<String, String> current = now;
            names.removeIf(name -> before.getOrDefault(name, "").equals(current.get(name)));
            module.edited = !names.isEmpty() || before.isEmpty();
            String path = System.getenv("LESSTESTS_MARKS");
            if (module.edited && path != null) {
                String name = names.isEmpty() ? module.prefix : names.iterator().next();
                String line = "{\"changed\":" + SuiteMark.text(name) + "}\n";
                SuiteMark.discover(() -> SuiteMark.append(Path.of(path), line));
            }
        }
        return module.edited;
    }
}
