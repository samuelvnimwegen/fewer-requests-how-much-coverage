using System;
using System.Collections.Generic;
using System.IO;
using System.Net.Http;
using System.Reflection;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.AspNetCore.Mvc.Testing.Handlers;
#if MSTEST
using Microsoft.VisualStudio.TestTools.UnitTesting;
[assembly: DoNotParallelize]
#elif NUNIT
using NUnit.Framework;
[assembly: NonParallelizable]
#else
using Xunit;
#if XUNIT_V3
using Xunit.v3;
#else
using Xunit.Sdk;
#endif
#if XUNIT_V3 && !XUNIT_V3_BEFORE_4
[assembly: Parallelization(Mode = Xunit.Sdk.ParallelMode.None)]
#else
[assembly: CollectionBehavior(DisableTestParallelization = true)]
#endif
[assembly: LessTests.Mark]
#endif

namespace LessTests;

#if MSTEST
public abstract class MarkAttribute : IDisposable
#elif NUNIT
public abstract class MarkAttribute
#else
public sealed class MarkAttribute : BeforeAfterTestAttribute
#endif
{
    private static readonly string Log = Environment.GetEnvironmentVariable("LESSTESTS_DOTNET") ?? "";
    private static readonly object Gate = new();
    private static long last;
    private static bool active;
    private static int pending;

    private static long Now() => last = Math.Max(last + 1, (DateTime.UtcNow.Ticks - DateTime.UnixEpoch.Ticks) * 100);
    private static void Write(object row) => File.AppendAllText(Log, System.Text.Json.JsonSerializer.Serialize(row) + "\n");
#if MSTEST
    public TestContext TestContext { get; set; } = null!;
    private string Id => TestContext.FullyQualifiedTestClassName + "#" + TestContext.TestName + ":" + TestContext.TestDisplayName;
    [TestInitialize] public void LessTestsStart() => Begin(Id);
    // A throwing TestCleanup skips base cleanup methods. Disposal still runs.
    void IDisposable.Dispose() => Finish(Id);
#elif NUNIT
    private static string Id => TestContext.CurrentContext.Test.ClassName + "#" + TestContext.CurrentContext.Test.Name;
    [SetUp] public void LessTestsStart() => Begin(Id);
    [TearDown] public void LessTestsEnd() => Finish(Id);
#else
    private static string Id(MethodInfo method) => method.DeclaringType!.FullName + "#" + method.Name;

#if XUNIT_V3
    public override void Before(MethodInfo method, IXunitTest test)
#else
    public override void Before(MethodInfo method)
#endif
        => Begin(Id(method));
#endif

    private static void Begin(string id)
    {
        if (Log.Length == 0) { return; }
        lock (Gate)
        {
            if (active) { Write(new { error = "Overlapping tests. Disable parallel execution." }); }
            active = true;
            Write(new { start = id, ns = Now() });
        }
    }

#if !MSTEST && !NUNIT
#if XUNIT_V3
    public override void After(MethodInfo method, IXunitTest test)
#else
    public override void After(MethodInfo method)
#endif
        => Finish(Id(method));
#endif

    private static void Finish(string id)
    {
        if (Log.Length == 0) { return; }
        lock (Gate)
        {
            if (pending != 0) { Write(new { error = "Await all HTTP calls before the test ends." }); }
            Write(new { end = id, ns = Now() });
            active = false;
        }
    }

    // Use own handlers where a test calls CreateDefaultClient with them. The recorder sees what they send.
    public static HttpClient Client<T>(WebApplicationFactory<T> factory, params DelegatingHandler[] own) where T : class
    {
        var record = Log.Length != 0 && Environment.GetEnvironmentVariable("LESSTESTS_DOTNET_REPAIR") != "1";
        if (own.Length != 0) { return factory.CreateDefaultClient(record ? [.. own, new Recorder()] : own); }
        if (!record) { return factory.CreateClient(); }
        var options = factory.ClientOptions;
        var handlers = new List<DelegatingHandler>();
        if (options.AllowAutoRedirect) { handlers.Add(new RedirectHandler(options.MaxAutomaticRedirections)); }
        if (options.HandleCookies) { handlers.Add(new CookieContainerHandler()); }
        handlers.Add(new Recorder());
        return factory.CreateDefaultClient(options.BaseAddress, [.. handlers]);
    }

    private sealed class Recorder : DelegatingHandler
    {
        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token)
        {
            lock (Gate)
            {
                if (!active) { Write(new { error = "HTTP outside a test method." }); }
                pending++;
            }
            byte[] upload = null!;
            try
            {
                upload = request.Content == null ? [] : await request.Content.ReadAsByteArrayAsync(token);
                var response = await base.SendAsync(request, token);
                var answer = await response.Content.ReadAsByteArrayAsync(token);
                lock (Gate) { Write(new {
                    ns = Now(), method = request.Method.Method, target = request.RequestUri!.PathAndQuery,
                    status = (int)response.StatusCode, request_body = upload, answer_body = answer
                }); }
                return response;
            }
            catch
            {
                // A test can expect the exception of the API or its own timeout. Keep the call without an answer.
                lock (Gate) { Write(new {
                    ns = Now(), method = request.Method.Method, target = request.RequestUri!.PathAndQuery,
                    error = "No HTTP response", request_body = upload, incomplete_upload = upload == null
                }); }
                throw;
            }
            finally
            {
                lock (Gate) { pending--; }
            }
        }
    }
}
