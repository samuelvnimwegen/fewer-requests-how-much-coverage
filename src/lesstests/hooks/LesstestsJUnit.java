import java.io.IOException;
import java.io.UncheckedIOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.HashSet;
import java.util.Set;

import org.junit.platform.engine.FilterResult;
import org.junit.platform.engine.TestDescriptor;
import org.junit.platform.engine.TestExecutionResult;
import org.junit.platform.engine.TestSource;
import org.junit.platform.engine.support.descriptor.MethodSource;
import org.junit.platform.launcher.PostDiscoveryFilter;
import org.junit.platform.launcher.TestExecutionListener;
import org.junit.platform.launcher.TestIdentifier;

/** Register LesstestsJUnit for both launcher interfaces in META-INF/services. */
public final class LesstestsJUnit implements TestExecutionListener, PostDiscoveryFilter {
    private static final String CONTROL = System.getenv("LESSTESTS_CONTROL");
    private static final HttpClient CLIENT = CONTROL == null ? null : HttpClient.newHttpClient();
    private static final Set<String> WANTED = readSelection();

    private static Set<String> readSelection() {
        String only = System.getenv("LESSTESTS_ONLY");
        if (CONTROL == null || only == null) return null;
        try {
            return new HashSet<>(Files.readAllLines(Path.of(only)));
        } catch (IOException error) {
            throw new UncheckedIOException(error);
        }
    }

    private static String name(TestSource source) {
        if (!(source instanceof MethodSource)) return null;
        MethodSource method = (MethodSource) source;
        return method.getClassName() + "#" + method.getMethodName();
    }

    @Override
    public FilterResult apply(TestDescriptor descriptor) {
        String test = name(descriptor.getSource().orElse(null));
        return WANTED == null || test == null || WANTED.contains(test)
                ? FilterResult.included("selected") : FilterResult.excluded("outside LESSTESTS_ONLY");
    }

    @Override
    public void executionStarted(TestIdentifier test) {
        tell("start", test);
    }

    @Override
    public void executionFinished(TestIdentifier test, TestExecutionResult result) {
        switch (result.getStatus()) {
            case SUCCESSFUL: tell("passed", test); break;
            case ABORTED: tell("skipped", test); break;
            case FAILED: tell("failed", test); break;
        }
    }

    private void tell(String event, TestIdentifier test) {
        // Each parameterized invocation is a test. Its parent also names the method.
        if (CONTROL == null || !test.isTest()) return;
        String method = name(test.getSource().orElse(null));
        if (method == null) return;
        try {
            // A reset can run inside this call, so there is no timeout.
            HttpRequest request = HttpRequest.newBuilder(URI.create(CONTROL + "/" + event))
                    .POST(HttpRequest.BodyPublishers.ofString(method)).build();
            HttpResponse<String> reply = CLIENT.send(request, HttpResponse.BodyHandlers.ofString());
            if (reply.statusCode() == 204) return;
            System.err.println("lesstests: " + reply.body());
        } catch (IOException | InterruptedException error) {
            System.err.println("lesstests: " + error);
        }

        // JUnit logs listener exceptions and continues running the suite.
        System.exit(3);
    }
}
