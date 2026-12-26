import json
import os
import shutil
import subprocess
import time
from base64 import b64decode
from pathlib import Path

import pytest

from lesstests.suite.watch import Watch

# Small stand-ins for xunit 2 and the MVC test server. They show which handlers a client got.
STUBS = """
using System;
using System.Linq;
using System.Net.Http;
using System.Reflection;
using System.Threading;
using System.Threading.Tasks;
using LessTests;
using Microsoft.AspNetCore.Mvc.Testing;

namespace Xunit {
    public class CollectionBehaviorAttribute : Attribute { public bool DisableTestParallelization { get; set; } }
}
namespace Xunit.Sdk {
    public class BeforeAfterTestAttribute : Attribute {
        public virtual void Before(MethodInfo method) { }
        public virtual void After(MethodInfo method) { }
    }
}
namespace Microsoft.AspNetCore.Mvc.Testing {
    public class WebApplicationFactoryClientOptions {
        public bool AllowAutoRedirect = true, HandleCookies = true;
        public int MaxAutomaticRedirections = 7;
        public Uri BaseAddress = new("http://localhost");
    }
    public class WebApplicationFactory<T> where T : class {
        public WebApplicationFactoryClientOptions ClientOptions = new();
        public HttpClient CreateClient() => CreateDefaultClient(ClientOptions.BaseAddress);
        public HttpClient CreateDefaultClient(params DelegatingHandler[] own) =>
            CreateDefaultClient(ClientOptions.BaseAddress, own);
        public HttpClient CreateDefaultClient(Uri address, params DelegatingHandler[] own) {
            HttpMessageHandler inner = new Server();
            foreach (var handler in own.Reverse()) { handler.InnerHandler = inner; inner = handler; }
            return new HttpClient(inner) { BaseAddress = address };
        }
    }
}
namespace Microsoft.AspNetCore.Mvc.Testing.Handlers {
    public class RedirectHandler(int most) : Named("redirect" + most);
    public class CookieContainerHandler() : Named("cookies");
}
public class Named(string name) : DelegatingHandler {
    protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token) {
        request.Headers.Add("Through", name);
        return base.SendAsync(request, token);
    }
}
public class Server : HttpMessageHandler {
    protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token) {
        if (request.RequestUri!.AbsolutePath == "/broken") { throw new ArgumentException(); }
        if (request.RequestUri.AbsolutePath == "/slow") { await Task.Delay(-1, token); }
        var through = request.Headers.TryGetValues("Through", out var names) ? string.Join(",", names) : "";
        return new HttpResponseMessage { Content = new StringContent(through) };
    }
}
public class Pets {
    public static async Task Main(string[] args) {
        var mark = new MarkAttribute();
        var method = typeof(Pets).GetMethod("Main")!;
        var factory = new WebApplicationFactory<Pets>();
        var client = MarkAttribute.Client(factory);
        if (args[0] == "outside") { await client.GetAsync("/early"); }
        mark.Before(method);
        if (args[0] == "overlap") { mark.Before(method); }
        if (args[0] == "pending") { _ = client.GetAsync("/slow"); }
        var answer = await client.PostAsync("/pets?limit=2", new StringContent("Tom"));
        Console.WriteLine(await answer.Content.ReadAsStringAsync());
        try { await client.GetAsync("/broken"); } catch (ArgumentException) { }
        answer = await MarkAttribute.Client(factory, new Named("own")).GetAsync("/own");
        Console.WriteLine(await answer.Content.ReadAsStringAsync());
        mark.After(method);
        mark.Before(method);
        factory.ClientOptions.AllowAutoRedirect = factory.ClientOptions.HandleCookies = false;
        answer = await MarkAttribute.Client(factory).GetAsync("/plain");
        Console.WriteLine("plain" + await answer.Content.ReadAsStringAsync());
        mark.After(method);
        var behavior = typeof(Pets).Assembly.GetCustomAttribute<Xunit.CollectionBehaviorAttribute>()!;
        Console.WriteLine(behavior.DisableTestParallelization);
    }
}
"""


def _compile(folder: Path) -> list[str]:
    """Compile the hook without a project, so no package is needed.

    Returns:
        The command that runs the program.
    """
    dotnet = shutil.which("dotnet")
    if dotnet is None:
        pytest.skip("needs the .NET SDK")
    lists = [subprocess.check_output([dotnet, f"--list-{kind}"], text=True) for kind in ("sdks", "runtimes")]
    sdks = [line.split(" ", 1) for line in lists[0].splitlines()]
    runtimes = [line.split(" ", 2)[1:] for line in lists[1].splitlines() if line.startswith("Microsoft.NETCore.App ")]
    if not sdks or not runtimes or int(runtimes[-1][0].split(".")[0]) < 9:
        pytest.skip("needs .NET 9 or newer")
    compiler = Path(sdks[-1][1].strip("[]"), sdks[-1][0], "Roslyn/bincore/csc.dll")
    version, place = runtimes[-1]
    (folder / "Stubs.cs").write_text(STUBS)
    libraries = [f"-r:{path}" for path in Path(place.strip("[]"), version).glob("System*.dll")]
    sources = [str(folder / "Stubs.cs"), str(Watch.plugin_folder() / "LessTests.cs")]
    command = [dotnet, "exec", str(compiler), "-nologo", "-nullable+", f"-out:{folder / 'hook.dll'}"]
    subprocess.run([*command, *libraries, *sources], check=True)
    framework = {"name": "Microsoft.NETCore.App", "version": version}
    (folder / "hook.runtimeconfig.json").write_text(json.dumps({"runtimeOptions": {"framework": framework}}))
    return [dotnet, "exec", str(folder / "hook.dll")]


def test_the_dotnet_hook_records_each_call_and_refuses_a_run_it_cannot_split(tmp_path: Path) -> None:
    program = _compile(tmp_path)

    def run(mode: str, **env: str) -> tuple[list[str], list[dict]]:
        events = tmp_path / mode
        env = {**os.environ, "LESSTESTS_DOTNET": str(events), "LESSTESTS_DOTNET_REPAIR": "0", **env}
        output = subprocess.check_output([*program, mode], env=env, text=True)
        return output.split(), [json.loads(line) for line in events.open()] if events.exists() else []

    before = time.time_ns()
    output, rows = run("record")
    assert output == ["redirect7,cookies", "own", "plain", "True"]
    times = [row.pop("ns") for row in rows]
    assert times == sorted(times) and before - 10**9 < times[0] < times[-1] < time.time_ns() + 10**9
    call, broken, own = rows[1:4]
    assert (call["method"], call["target"], call["status"]) == ("POST", "/pets?limit=2", 200)
    assert (b64decode(call["request_body"]), b64decode(call["answer_body"])) == (b"Tom", b"redirect7,cookies")
    assert (broken["target"], broken["error"], broken["incomplete_upload"]) == ("/broken", "No HTTP response", False)
    assert (own["target"], b64decode(own["answer_body"])) == ("/own", b"own")
    assert [row.get("target") for row in rows[4:]] == [None, None, "/plain", None]
    assert [rows[i] for i in (0, 4, 5, 7)] == [{"start": "Pets#Main"}, {"end": "Pets#Main"}] * 2

    # Outside a recording the client comes from the factory itself, which adds no handlers here.
    output, rows = run("repair", LESSTESTS_DOTNET_REPAIR="1")
    assert (output, len(rows)) == (["own", "plain", "True"], 4)
    assert run("off", LESSTESTS_DOTNET="") == (output, [])
    for mode, error in (("outside", "outside a test"), ("overlap", "Overlapping"), ("pending", "Await all")):
        assert error in next(row["error"] for row in run(mode)[1] if "ns" not in row)
