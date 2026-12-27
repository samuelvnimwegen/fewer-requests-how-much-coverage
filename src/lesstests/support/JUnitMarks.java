package lesstests;

import java.nio.file.Path;
import java.util.HashMap;
import java.util.Map;
import lesstests.SuiteMark.Outcome;
import org.junit.platform.engine.FilterResult;
import org.junit.platform.engine.TestDescriptor;
import org.junit.platform.engine.TestExecutionResult;
import org.junit.platform.engine.support.descriptor.ClassSource;
import org.junit.platform.engine.support.descriptor.MethodSource;
import org.junit.platform.launcher.PostDiscoveryFilter;
import org.junit.platform.launcher.TestExecutionListener;
import org.junit.platform.launcher.TestIdentifier;
import org.junit.platform.launcher.TestPlan;

/** Measure the outer method once, including all invocations and dynamic children. */
public final class JUnitMarks implements TestExecutionListener {
    private final Map<TestIdentifier, SuiteMark> running = new HashMap<>();
    private final Map<String, Map<String, Outcome>> cases = new HashMap<>();
    // Kotest and similar engines have tests that no Class#method names, so a pick cannot select them.
    private final Map<TestIdentifier, Long> nameless = new HashMap<>();
    private TestPlan plan;
    private boolean cancelled;

    /** Filter leaf tests only. A container can generate new children at execution time. */
    public static final class Daily implements PostDiscoveryFilter {
        @Override
        public FilterResult apply(TestDescriptor node) {
            if (node.isTest() && !node.isContainer() && node.getSource().orElse(null) instanceof MethodSource) {
                MethodSource source = (MethodSource) node.getSource().get();
                if (SuiteMark.omit(source.getClassName() + "#" + source.getMethodName())) {
                    return FilterResult.excluded("Covered in the daily plan");
                }
            }
            return FilterResult.included("Run by default");
        }
    }

    @Override
    public void testPlanExecutionStarted(TestPlan plan) {
        SuiteMark.begin();
        this.plan = plan;
        cases.clear();
        cancelled = false;
    }

    @Override
    public void testPlanExecutionFinished(TestPlan plan) {
        String path = System.getenv("LESSTESTS_MARKS");
        if (cancelled && path != null) {
            SuiteMark.append(Path.of(path), "{\"error\":\"JUnit cancelled the run. "
                    + "Disable skipAfterFailureCount and record the full suite again.\"}\n");
        }
        if (running.isEmpty()) SuiteMark.finish();
    }

    private TestIdentifier method(TestIdentifier node) {
        TestIdentifier method = null;
        for (; node != null; node = plan.getParent(node).orElse(null)) {
            if (node.getSource().orElse(null) instanceof MethodSource) {
                method = node;
            }
        }
        return method;
    }

    @Override
    public synchronized void executionStarted(TestIdentifier node) {
        if (node.equals(method(node))) {
            MethodSource source = (MethodSource) node.getSource().get();
            SuiteMark mark = new SuiteMark();
            mark.test = source.getClassName() + "#" + source.getMethodName();
            mark.rows = new StringBuilder();
            running.put(node, mark);
        } else if (node.isTest()) {
            SuiteMark mark = running.get(method(node));
            if (mark != null) mark.startRow(node.getUniqueId());
            else nameless.put(node, SuiteMark.now());
        }
    }

    @Override
    public synchronized void executionSkipped(TestIdentifier node, String reason) {
        // JUnit Platform 6 reports tests left after cancellation as skipped.
        if ("Execution cancelled".equals(reason)) cancelled = true;
        executionStarted(node);
        finish(node, Outcome.skipped);
    }

    @Override
    public synchronized void executionFinished(TestIdentifier node, TestExecutionResult result) {
        switch (result.getStatus()) {
            case FAILED: finish(node, Outcome.failed); break;
            case ABORTED: finish(node, Outcome.skipped); break;
            case SUCCESSFUL: finish(node, Outcome.passed); break;
        }
    }

    private void finish(TestIdentifier node, Outcome outcome) {
        Long start = nameless.remove(node);
        String path = System.getenv("LESSTESTS_MARKS");
        if (start != null && path != null) {
            String engine = node.getUniqueId().replaceAll("^\\[engine:([\\w-]+)].*", "$1").replaceAll("[^\\w-]", "");
            SuiteMark.append(Path.of(path), "{\"nameless\":\"" + engine + "\",\"start_ns\":" + start
                    + ",\"end_ns\":" + SuiteMark.now() + "}\n");
        }
        TestIdentifier root = method(node);
        if (root == null && outcome != Outcome.passed && node.getSource().orElse(null) instanceof ClassSource) {
            // A disabled class or a broken class fixture can leave methods without any callback.
            for (TestIdentifier child : plan.getDescendants(node)) {
                if (child.equals(method(child))) {
                    executionStarted(child);
                    finish(child, outcome);
                }
            }
        }
        SuiteMark mark = running.get(root);
        if (mark != null) {
            mark.include(outcome);
            if (node.equals(root)) {
                mark.end = SuiteMark.now();
                running.remove(root);
                // Vintage runs parameter rows as separate methods. A retry replaces only its own row.
                Map<String, Outcome> rows = cases.computeIfAbsent(mark.test, key -> new HashMap<>());
                mark.row = SuiteMark.key(node.getUniqueId());
                rows.put(node.getUniqueId(), mark.outcome);
                rows.values().forEach(mark::include);
                mark.write();
            } else if (node.isTest()) {
                mark.endRow(node.getUniqueId());
            }
        }
    }
}
