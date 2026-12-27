import com.intuit.karate.Runner;
import com.intuit.karate.RuntimeHook;
import com.intuit.karate.core.ScenarioRuntime;
import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Files;
import java.nio.file.attribute.PosixFilePermissions;
import java.nio.file.Path;
import java.time.Duration;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import javax.xml.stream.XMLOutputFactory;

/** Run Karate scenarios serially and keep each Background and its scenario together. */
public final class KarateCases implements RuntimeHook {
    private final HttpClient client = HttpClient.newHttpClient();
    private final int port;
    private final List<String> wanted;
    private final Map<String, String> outcomes = new LinkedHashMap<>();
    private String active;
    private String activePlace;
    private boolean invalid;

    private KarateCases(int port, List<String> wanted) {
        this.port = port;
        this.wanted = wanted;
    }

    private String place(ScenarioRuntime run) {
        var scenario = run.scenario;
        String file = scenario.getFeature().getResource().getRelativePath();
        if (file.contains("#") || file.chars().anyMatch(Character::isISOControl)) {
            throw new IllegalArgumentException("Invalid feature path: " + file);
        }
        return file + "#" + scenario.getLine();
    }

    /** The line moves with an edit of the file, so the name and the example row say which scenario it was. */
    private String id(ScenarioRuntime run) {
        String place = place(run);
        if (wanted != null && wanted.contains(place)) return place;
        var row = run.scenario.getExampleData();
        String title = run.scenario.getName() + (row == null ? "" : " " + new TreeMap<>(row));
        return (place + " " + title.replaceAll("[\\s\\p{Z}\\p{Cntrl}]+", " ")).strip();
    }

    private void mark(String event) {
        if (port == 0) return;
        try {
            var uri = URI.create("http://127.0.0.1:" + port + "/" + event);
            var request = HttpRequest.newBuilder(uri).timeout(Duration.ofSeconds(5))
                    .POST(HttpRequest.BodyPublishers.ofString(active)).build();
            if (client.send(request, HttpResponse.BodyHandlers.discarding()).statusCode() != 204) {
                throw new IOException("Control rejected " + event);
            }
        } catch (IOException | InterruptedException error) {
            invalid = true;
            throw new IllegalStateException("Discard the recording and check the control port", error);
        }
    }

    @Override
    public boolean beforeScenario(ScenarioRuntime run) {
        if (!run.caller.isNone()) return true;
        String test = id(run);
        if (wanted != null && !wanted.contains(test)) return false;
        if (invalid || active != null || outcomes.containsKey(test) || run.dryRun) {
            invalid = true;
            throw new IllegalStateException("Duplicate, overlapping or dry run: " + test);
        }
        active = test;
        activePlace = place(run);
        mark("start");
        return true;
    }

    @Override
    public void afterScenario(ScenarioRuntime run) {
        if (!run.caller.isNone() || active == null) return;
        if (!activePlace.equals(place(run))) {
            invalid = true;
            throw new IllegalStateException("Unexpected end of scenario");
        }
        var steps = run.result.getStepResults();
        boolean skipped = steps.isEmpty() || steps.stream().anyMatch(step ->
                step.getResult().isAborted() || step.getResult().isSkipped());
        String event = run.isFailed() ? "failed" : skipped ? "skipped" : "passed";
        mark(event);
        outcomes.put(active, event);
        active = null;
    }

    private void report(Path path) throws Exception {
        try (var stream = Files.newOutputStream(path)) {
            if (path.getFileSystem().supportedFileAttributeViews().contains("posix")) {
                Files.setPosixFilePermissions(path, PosixFilePermissions.fromString("rw-------"));
            }
            var xml = XMLOutputFactory.newFactory().createXMLStreamWriter(stream, "UTF-8");
            xml.writeStartElement("testsuite");
            for (var entry : outcomes.entrySet()) {
                String[] parts = entry.getKey().split("#", 2);
                xml.writeStartElement("testcase");
                xml.writeAttribute("classname", parts[0]);
                xml.writeAttribute("name", parts[1]);
                if (!entry.getValue().equals("passed")) {
                    xml.writeEmptyElement(entry.getValue().equals("skipped") ? "skipped" : "failure");
                }
                xml.writeEndElement();
            }
            xml.writeEndElement();
            xml.close();
        }
    }

    public static void main(String[] args) throws Exception {
        if (args.length != 2 && args.length != 3) {
            throw new IllegalArgumentException("Use FEATURES CONTROL_PORT or FEATURES LIST REPORT");
        }
        boolean record = args.length == 2;
        int port = record ? Integer.parseInt(args[1]) : 0;
        var wanted = record ? null : Files.readAllLines(Path.of(args[1]));
        if (record ? port < 1 || port > 65535 : wanted.isEmpty() || new HashSet<>(wanted).size() != wanted.size()) {
            throw new IllegalArgumentException("Invalid control port or test list");
        }
        var hook = new KarateCases(port, wanted);
        var results = Runner.path(args[0]).hook(hook).outputHtmlReport(false).parallel(1);
        var actual = new ArrayList<>(hook.outcomes.keySet());
        if (hook.invalid || hook.active != null || actual.isEmpty() || results.getScenariosTotal() != actual.size()
                || results.getScenariosFailed() != hook.outcomes.values().stream().filter("failed"::equals).count()
                || (!record && !actual.equals(wanted))) {
            throw new IllegalStateException("Incomplete or reordered Karate run. Discard its results. Record again if the tests changed.");
        }
        if (!record) hook.report(Path.of(args[2]));
        if (results.getFailCount() != 0) System.exit(1);
    }
}
