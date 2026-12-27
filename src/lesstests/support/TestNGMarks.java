package lesstests;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import lesstests.SuiteMark.Outcome;
import org.testng.IInvokedMethod;
import org.testng.IInvokedMethodListener;
import org.testng.IMethodInstance;
import org.testng.IMethodInterceptor;
import org.testng.ITestContext;
import org.testng.ITestListener;
import org.testng.ITestResult;

/** TestNG reports the test before its cleanup. Keep its window until the last AfterMethod. */
public final class TestNGMarks implements ITestListener, IInvokedMethodListener {
    // Surefire runs the failed tests again in a new TestNG run of the same JVM, which gets a new listener.
    private static final Set<String> failed = new HashSet<>();
    private static final Map<String, Integer> attempts = new HashMap<>();
    private static final String jvm = UUID.randomUUID().toString();
    private final Set<String> again = new HashSet<>(failed);
    private final Map<Thread, SuiteMark> pending = new HashMap<>();
    private final Map<String, Outcome> outcomes = new HashMap<>();

    /** Return the original method instances in their original order. */
    public static final class Daily implements IMethodInterceptor {
        @Override
        public List<IMethodInstance> intercept(List<IMethodInstance> methods, ITestContext context) {
            List<IMethodInstance> kept = new ArrayList<>();
            for (IMethodInstance instance : methods) {
                var method = instance.getMethod();
                String id = method.getTestClass().getName() + "#" + method.getMethodName();
                if (!SuiteMark.omit(id)) kept.add(instance);
            }
            return kept;
        }
    }

    @Override
    public void onStart(ITestContext context) {
        SuiteMark.begin();
    }

    private SuiteMark start() {
        Thread thread = Thread.currentThread();
        SuiteMark last = pending.get(thread);
        if (last == null || last.test != null) {
            if (last != null) {
                last.write();
            }
            pending.put(thread, new SuiteMark());
        }
        return pending.get(thread);
    }

    @Override
    public synchronized void beforeInvocation(IInvokedMethod method, ITestResult result) {
        if (method.getTestMethod().isBeforeMethodConfiguration()) {
            start();
        }
    }

    @Override
    public synchronized void afterInvocation(IInvokedMethod method, ITestResult result) {
        SuiteMark mark = pending.get(Thread.currentThread());
        if (mark != null && method.getTestMethod().isAfterMethodConfiguration()) {
            mark.end = SuiteMark.now();
            if (!result.isSuccess()) {
                mark.include(Outcome.failed);
                outcomes.put(mark.test, mark.outcome);
                failed.add(mark.test);
            }
        }
    }

    @Override
    public synchronized void onTestStart(ITestResult result) {
        start();
    }

    private synchronized void finish(ITestResult result, Outcome outcome) {
        // Surefire lists the methods in a run that calls none of them and reports each as passed.
        if (Boolean.getBoolean("testng.mode.dryrun")) return;
        SuiteMark mark = start();
        mark.end = SuiteMark.now();
        mark.test = result.getTestClass().getName() + "#" + result.getMethod().getMethodName();
        if (again.remove(mark.test)) {
            failed.remove(mark.test);
            attempts.merge(mark.test, 1, Integer::sum);
        }
        mark.jvm = jvm;
        mark.attempt = attempts.getOrDefault(mark.test, 0);
        mark.include(outcome);
        mark.include(outcomes.getOrDefault(mark.test, Outcome.passed));
        // A retry gets a new window. A data row still counts if a later row passes.
        if (result.wasRetried()) {
            mark.row = "retry";
        } else {
            outcomes.put(mark.test, mark.outcome);
            if (mark.outcome != Outcome.passed) failed.add(mark.test);
        }
    }

    @Override
    public void onTestSuccess(ITestResult result) {
        finish(result, Outcome.passed);
    }

    @Override
    public void onTestSkipped(ITestResult result) {
        finish(result, Outcome.skipped);
    }

    @Override
    public void onTestFailure(ITestResult result) {
        finish(result, Outcome.failed);
    }

    @Override
    public void onTestFailedButWithinSuccessPercentage(ITestResult result) {
        finish(result, Outcome.failed);
    }

    @Override
    public synchronized void onFinish(ITestContext context) {
        for (SuiteMark mark : pending.values()) {
            if (mark.test != null) {
                mark.write();
            }
        }
        pending.clear();
        SuiteMark.finish();
    }
}
