package lesstests;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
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
            }
        }
    }

    @Override
    public synchronized void onTestStart(ITestResult result) {
        start();
    }

    private synchronized void finish(ITestResult result, Outcome outcome) {
        SuiteMark mark = start();
        mark.end = SuiteMark.now();
        mark.test = result.getTestClass().getName() + "#" + result.getMethod().getMethodName();
        mark.include(outcome);
        mark.include(outcomes.getOrDefault(mark.test, Outcome.passed));
        // A retry gets a new window. A data row still counts if a later row passes.
        if (result.wasRetried()) {
            mark.row = "retry";
        } else {
            outcomes.put(mark.test, mark.outcome);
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
