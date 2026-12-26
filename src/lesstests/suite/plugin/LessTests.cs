using System;
using System.Collections.Generic;
using System.IO;
using System.Net.Http;
using System.Reflection;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.AspNetCore.Mvc.Testing.Handlers;
using Xunit;
#if XUNIT_V3
using Xunit.v3;
[assembly: Parallelization(Mode = Xunit.Sdk.ParallelMode.None)]
#else
using Xunit.Sdk;
[assembly: CollectionBehavior(DisableTestParallelization = true)]
#endif
[assembly: LessTests.Mark]

namespace LessTests;

public sealed class MarkAttribute : BeforeAfterTestAttribute
{
    private static readonly string Log = Environment.GetEnvironmentVariable("LESSTESTS_DOTNET") ?? "";
    private static readonly Lock Gate = new();
    private static long last;
    private static bool active;
    private static int pending;

    private static long Now() => last = Math.Max(last + 1, (DateTime.UtcNow.Ticks - DateTime.UnixEpoch.Ticks) * 100);
    private static void Write(object row) => File.AppendAllText(Log, System.Text.Json.JsonSerializer.Serialize(row) + "\n");
    private static string Id(MethodInfo method) => method.DeclaringType!.FullName + "#" + method.Name;

#if XUNIT_V3
    public override void Before(MethodInfo method, IXunitTest test)
#else
    public override void Before(MethodInfo method)
#endif
    {
        if (Log.Length == 0) { return; }
        lock (Gate)
        {
            if (active) { Write(new { error = "Overlapping xUnit tests. Disable parallel execution." }); }
            active = true;
            Write(new { start = Id(method), ns = Now() });
        }
    }

#if XUNIT_V3
    public override void After(MethodInfo method, IXunitTest test)
#else
    public override void After(MethodInfo method)
#endif
    {
        if (Log.Length == 0) { return; }
        lock (Gate)
        {
            if (pending != 0) { Write(new { error = "Await all HTTP calls before the test ends." }); }
            Write(new { end = Id(method), ns = Now() });
            active = false;
        }
    }

    public static HttpClient Client<T>(WebApplicationFactory<T> factory) where T : class
    {
        if (Log.Length == 0 || Environment.GetEnvironmentVariable("LESSTESTS_DOTNET_REPAIR") == "1")
        { return factory.CreateClient(); }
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
                if (!active) { Write(new { error = "HTTP outside an xUnit test method." }); }
                pending++;
            }
            try
            {
                var upload = request.Content == null ? [] : await request.Content.ReadAsByteArrayAsync(token);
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
                lock (Gate) { Write(new { error = "HTTP recording failed. Check the test log." }); }
                throw;
            }
            finally
            {
                lock (Gate) { pending--; }
            }
        }
    }
}
