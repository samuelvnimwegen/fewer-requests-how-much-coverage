import java.io.IOException;
import java.io.UncheckedIOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

import org.testng.IConfigurationListener;
import org.testng.IMethodInstance;
import org.testng.IMethodInterceptor;
import org.testng.ITestContext;
import org.testng.ITestListener;
import org.testng.ITestNGMethod;
import org.testng.ITestResult;

/** Register LesstestsTestNg in META-INF/services/org.testng.ITestNGListener. */
public final class LesstestsTestNg implements IMethodInterceptor, ITestListener, IConfigurationListener {
    private static final String CONTROL = System.getenv("LESSTESTS_CONTROL");
    private static final HttpClient CLIENT = CONTROL == null ? null : HttpClient.newHttpClient();
    private String current;
    private Thread owner;
    private String outcome;
    private boolean configurationFailed;

    private static String name(ITestNGMethod test) {
        return test.getTestClass().getName() + "#" + test.getMethodName();
    }

    @Override
    public List<IMethodInstance> intercept(List<IMethodInstance> methods, ITestContext context) {
        String only = System.getenv("LESSTESTS_ONLY");
        if (CONTROL == null || only == null) return methods;
        try {
            Set<String> wanted = new HashSet<>(Files.readAllLines(Path.of(only)));
            List<IMethodInstance> kept = new ArrayList<>(methods);
            kept.removeIf(method -> !wanted.contains(name(method.getMethod())));
            return kept;
        } catch (IOException error) {
            throw new UncheckedIOException(error);
        }
    }

    @Override
    public void beforeConfiguration(ITestResult config, ITestNGMethod test) {
        if (config.getMethod().isBeforeMethodConfiguration()) begin(test);
        else if (!config.getMethod().isAfterMethodConfiguration()) close();
    }

    @Override
    public void onTestStart(ITestResult result) {
        begin(result.getMethod());
    }

    private synchronized void begin(ITestNGMethod test) {
        if (CONTROL == null || Boolean.getBoolean("testng.mode.dryrun")) return;
        if (owner == Thread.currentThread()) {
            if (outcome == null) return;
            close();
        }
        current = name(test);
        tell("start");
        owner = Thread.currentThread();
    }

    @Override
    public void onConfigurationFailure(ITestResult config) {
        if (current != null) configurationFailed = true;
    }

    @Override
    public void onTestSuccess(ITestResult result) {
        outcome = "passed";
    }

    @Override
    public void onTestFailure(ITestResult result) {
        outcome = "failed";
    }

    @Override
    public void onTestFailedButWithinSuccessPercentage(ITestResult result) {
        outcome = "failed";
    }

    @Override
    public void onTestSkipped(ITestResult result) {
        if (current != null && current.equals(name(result.getMethod()))) outcome = "skipped";
    }

    @Override
    public void onFinish(ITestContext context) {
        close();
    }

    // TestNG reports the result before cleanup. Wait for the next test or the end of the context.
    private synchronized void close() {
        if (current == null) return;
        tell(configurationFailed || outcome == null ? "failed" : outcome);
        current = null;
        owner = null;
        outcome = null;
        configurationFailed = false;
    }

    private void tell(String event) {
        try {
            // A reset can run inside this call, so there is no timeout.
            HttpRequest request = HttpRequest.newBuilder(URI.create(CONTROL + "/" + event))
                    .POST(HttpRequest.BodyPublishers.ofString(current)).build();
            HttpResponse<String> reply = CLIENT.send(request, HttpResponse.BodyHandlers.ofString());
            if (reply.statusCode() == 204) return;
            System.err.println("lesstests: " + reply.body());
        } catch (IOException | InterruptedException error) {
            System.err.println("lesstests: " + error);
        }
        System.exit(3);
    }
}
