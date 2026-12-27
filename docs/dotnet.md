# ASP.NET Core with WebApplicationFactory

The factory can call the API in memory. Run these commands from one VSTest project
with lesstests installed in your Python environment. The examples use xUnit.
For [NUnit or MSTest](#nunit-and-mstest), choose the runner before installing the hook.

```sh
dotnet restore
python -m lesstests.suite.dotnet --install
```

This adds `LessTests.cs` to the tests. For xUnit v3 put `#define XUNIT_V3`
on its first line. For xUnit v3 before version 4 also add `#define XUNIT_V3_BEFORE_4`
on the next line. Keep only one assembly attribute that disables parallel tests.
Replace `factory.CreateClient()` in the tests or their shared helper with
`LessTests.MarkAttribute.Client(factory)`. Leave the API alone.
If a helper calls `factory.CreateDefaultClient(new AuthHandler())`, use
`LessTests.MarkAttribute.Client(factory, new AuthHandler())` with the same handlers.
The recording then holds the requests as those handlers send them.
Use ordinary buffered HTTP bodies. The hook reads both bodies into memory. Avoid streaming.
After this, [one `auto` command](commands.md#suite-wrappers) can replace the steps below.

```sh
python -m lesstests.suite.dotnet --record run
lesstests join --run run
lesstests reduce --recording run/suite.jsonl --out pick
lesstests repair --order pick/order.txt --kept pick/cover.txt --out checked --ids junit \
    --run 'python -m lesstests.suite.dotnet --file {file} --report {report}'
```

[Run the finished list](commands.md#run-the-finished-list) with this command, also in a CI job.

```sh
python -m lesstests.suite.dotnet --file checked/repaired.txt --report report.xml
```

Use a new folder. To record part of the project, add a VSTest filter such as
`--filter FullyQualifiedName~Conduit.IntegrationTests.ApiTests`. Wait for every
call in its test method. Calls from constructors and fixture cleanup are outside
the marks. Overlapping tests, retried tests and inconsistent TRX results stop the recording.
Only clients you changed record calls. Keep the files private. A call that ends in an
exception, a timeout or a cancellation is kept without an answer and counts as unanswered.
Run `--install` again in a project with an older `LessTests.cs`, after you remove the old file.

In xUnit, one id covers every row of a theory. A failure in any row excludes the method.
Skipped cases leave no mark. Use ordinary namespace, class and method names.
Repair checks which methods ran. xUnit chooses their order. The client runs
without the recorder during repair.

I ran .NET SDK 8.0.428, 9.0.321 and 10.0.405 with xUnit 2.9.3, xunit.v3 3.2.2 and
xunit.v3.mtp-off 4.0.4, and .NET SDK 11.0.101 with xunit.v3.mtp-off 4.0.4. The parallelism
attribute depends on the xUnit version. I did not check v3 releases before 3.2.

## NUnit and MSTest

Check that `python -m lesstests.suite.dotnet --help` lists `--runner`.
Add `--runner nunit` or `--runner mstest` to each Python command above, including
`--install` and the command in `--run`. Make the test classes or their common base
inherit `LessTests.MarkAttribute`. Use its client and run serially as above.
In MSTest keep the inherited `TestContext` and `IDisposable` implementation.

Give each data row a unique stable name on one line. Repair checks the exact
rows and their order. A skip after setup keeps its mark. I used VSTest with
.NET SDK 8, 9, 10 and 11, NUnit 3.14, 4.4, 4.6 and 5.0 and MSTest 3.7 and 4.5.
The hook needs MSTest 3.7 or newer, since older versions do not tell a test its display name.
Microsoft.Testing.Platform needs [a switch to VSTest](#microsofttestingplatform).

## Microsoft.Testing.Platform

The wrapper reads VSTest results. It stops when the nearest `global.json` has
`Microsoft.Testing.Platform` as its test runner. To use lesstests, make these
changes in a copy of the project:

1. Remove the `test` section from `global.json`.
2. Remove `TestingPlatformDotnetTestSupport` from project and props files.
   With `MSTest.Sdk`, set `UseVSTest` to `true`.
3. Reference `Microsoft.NET.Test.Sdk` and the VSTest adapter of your framework.
   For xUnit v3 use `xunit.v3.mtp-off` with `xunit.runner.visualstudio`. On .NET SDK 10
   the plain `xunit.v3` 4 package stops `dotnet test` before any test runs.
4. Drop packages that extend the other platform, such as `coverlet.MTP`.

The hook also needs the `WebApplicationFactory` itself. A base class that keeps
its factory private, such as `AppFixture` in FastEndpoints.Testing, gives you only
finished clients. Those tests cannot use this guide.

For a separate HTTP server, see [xUnit with the control port](control.md#net-and-xunit-run-with-net-sdk-100405-and-xunit-293).
