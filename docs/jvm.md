# Recording a Java, Kotlin or Scala suite

[Install lesstests](quick-start.md#install) and run the suite once to cache the jars.
For a single pick, choose your client below. For [every push](daily.md#junit-and-testng),
set `LESSTESTS_SOURCES=1` on the printed Maven or Gradle recording command.

* For MockMvc, WebTestClient or REST Assured, start with [Spring Boot without a proxy](#spring-boot-without-a-proxy).
* For Ktor's `testApplication`, start with [Ktor without a proxy](#ktor-without-a-proxy).
* For ScalaTest, start with [ScalaTest with sbt](#scalatest-with-sbt).
* For RestTestClient or a client calling a separate HTTP server, see [server ports](#java-test-server-ports) and use the proxy below.
* For [the thesis subjects](setup.md), use their separate setup.

## Use a proxy

Use a JDK from 11 onwards and a fresh run folder.
Point the suite at the proxy port and start `watch`,
with `testng` for TestNG 7 or `junit` for JUnit 5 and JUnit 4 through Vintage.
For JUnit 4 add `org.junit.vintage:junit-vintage-engine` to the test classpath. In Gradle also add
`org.junit.platform:junit-platform-launcher` and `useJUnitPlatform()`, then run the suite once.

```bash
lesstests watch --runner junit --listen 7700 --upstream 7701 --out run
```

It compiles a listener using the Maven or Gradle cache. Give `--classpath` with the runner jars
if needed. For JUnit include the platform launcher, engine and commons. Run **one** of the
two commands it prints. With Surefire 3.5.2 or Gradle 8.12 the commands start like this.

```bash
LESSTESTS_MARKS="$PWD/run/marks.jsonl" mvn test -DforkCount=1 \
    -Dmaven.test.additionalClasspath="$PWD/run/lesstests.jar" -Djunit.jupiter.execution.parallel.enabled=false
LESSTESTS_MARKS="$PWD/run/marks.jsonl" ./gradlew -I run/lesstests.gradle test --rerun-tasks
```

`-Dmaven.test.additionalClasspath` replaces `<additionalClasspathElements>` in your pom, here and in `daily-jvm`. If your
tests need such a folder, list it as a `<testResource>` in the pom, next to `src/test/resources`.
Run one test task at a time. The modules of one build can share the run folder. Keep tests, data rows and forks serial.
If a test fails, the build may stop before later modules. To record them all, add
`-Dmaven.test.failure.ignore=true` for Maven or `--continue` for Gradle.
The Gradle script turns off failFast while recording so that a failure cannot hide later tests.
If your build sets `environment = ...` in a `doFirst` of the test task, `join` finds no marks. Set it outside `doFirst`.
Keep the `.status` files with the logs so join can spot an interrupted test plan or a changed log.
Each serial fork checks the earlier logs and reads them again at the end.
If a fork starts while another still owns the log, join refuses the whole run.
Use one fork and a fresh folder even if the build reports some passing tests.
Use the full command from `watch`, including the part that saves the exit code in `build.status`.
Keep it with `lesstests.jar`. A stop between plans can leave valid logs. With the exit code, `join`
accepts 0 or 1 and refuses other codes. If the file is missing, check that the whole build finished.
The listener appends across forks. Never reuse the marks file. Stop `watch` and run
`lesstests join --run run`, then `lesstests reduce --recording run/suite.jsonl --out pick`.
Disable Surefire `skipAfterFailureCount` when recording. JUnit Platform 6 can
report tests left after cancellation as skipped. If the skip reason is exactly
`Execution cancelled`, join refuses the run. Other skip reasons still count as skips.
Kotest is not supported, since its tests have no `Class#method` name that a build can select. If they
send requests, join warns that a picked run leaves them out.
Overlapping windows stop the join. Shared setup and cleanup such as `BeforeAll` and
`AfterAll` stay outside the tests. Each `Class#method` covers all its rows or dynamic tests.
A failed or skipped row keeps the method out of the pool. Only the last attempt of each retried row owns requests.
If older logs do not distinguish rows from retries, join warns and keeps all their requests. Tests the runner omits
entirely, such as disabled TestNG methods, leave no mark.

## Check the pick

Point the tests back at the API. Reset it before each run with [`--before`](commands.md#repair)
if it keeps state. These Maven commands use the default report folder.

```bash
lesstests repair --order pick/order.txt --kept pick/cover.txt --out checked --ids junit \
    --run 'mvn clean test -Dmaven.test.failure.ignore=true -Dtest="$(paste -sd, {file})" && cp target/surefire-reports/TEST-*.xml {reports}/' &&
mvn test -Dtest="$(paste -sd, checked/repaired.txt)"
```

With several Maven modules, add `-Dsurefire.failIfNoSpecifiedTests=false` to both commands, since a module without a picked test fails otherwise.
Copy the reports with `cp */target/surefire-reports/TEST-*.xml {reports}/`.
See [where a CI job runs the finished list](commands.md#run-the-finished-list).

The Gradle script uses `Class.method` filters and writes XML with method names in place of display names.

```bash
lesstests repair --order pick/order.txt --kept pick/cover.txt --out checked --ids junit \
    --run 'LESSTESTS_TESTS={file} LESSTESTS_REPORTS={reports} ./gradlew -I run/lesstests.gradle test --rerun-tasks' &&
LESSTESTS_TESTS="$PWD/checked/repaired.txt" ./gradlew -I run/lesstests.gradle test --rerun-tasks
```

The runner decides the order. Use standard XML names that include the method.
Spock features keep their full names, with all rows of a `where` block under one name.
Custom display names can prevent a match. Check the report before trusting the pick.
Repair counts a test as red when it [passes only on a retry](commands.md#how-repair-works)
that the full run did not need. Turn retries off or run that test apart from the pick.

### Retries

Surefire `rerunFailingTestsCount` runs only the failed rows of a JUnit test again. The recording keeps the last
attempt of every row. Two cases do not tell which row sent a request:

* A test runs its rows at the same time. Run them one after another when you record.
* An older development version of the listener made the recording. Record again.

If such a test needed a retry, `join` names it and every pick keeps it.

I checked this with JUnit 5.8, 5.14 and 6.1 and with Surefire 3.0 and 3.7. Surefire 3.0 can report the attempts in
the wrong order, and then repair calls a retried test red. Surefire 2.22 does not run failed JUnit 5 tests again and
cannot run JUnit 6. Gradle test-retry runs the whole method again.

Surefire 3.6 also runs a failed TestNG method again, with all its data rows. Only the last attempt owns requests there.

### Java test server ports

A test can pass while calling its own server directly. If `join` shows zero requests
in all three counts, check where the client connects. The listener only marks tests.
For the proxy example above, the server must listen on 7701 and the client must
call 7700. Use two free ports and change both examples to match. Add the options
below to the Maven command that `watch` prints.

**Spring Boot.** In the Spring testing web guide with Boot 4.0.10 and RestTestClient,
`@SpringBootTest(webEnvironment = WebEnvironment.RANDOM_PORT)` ignored
`-Dserver.port`. I changed `RANDOM_PORT` to `DEFINED_PORT` and used these options.

```bash
-Dserver.port=7701 '-DargLine=-Dhttp.proxyHost=127.0.0.1 -Dhttp.proxyPort=7700 -Dhttp.nonProxyHosts='
```

**Quarkus.** In the getting started example with Quarkus 4.0.2.1 and REST Assured
6.3.0 I needed no project edit.

```bash
-Dquarkus.http.test-port=7701 '-DargLine=-Dhttp.proxyHost=127.0.0.1 -Dhttp.proxyPort=7700 -Dhttp.nonProxyHosts='
```

Both examples clear the Java proxy bypass for localhost. Use these settings only
when the test JVM sends plain HTTP to this one API. Other clients in the same JVM
can send traffic to the same proxy, which forwards everything to one server.
Merge the options into an existing `argLine` if needed.

**Micronaut.** In the first application guide with Micronaut Platform 5.2.0 and
Netty HttpClient I found no setting that redirected `@Client("/")`. The
[fixed address guide](fixed-address.md) explains how to use Netty CONNECT
for plain HTTP. For a configurable client URL, I changed the annotation to
`@Client("${api.url:/}")` and used these options.

```bash
-Dmicronaut.server.port=7701 -Dapi.url=http://127.0.0.1:7700
```

For direct reruns remove the proxy options and `-Dapi.url`. I used
`-Dserver.port=0` for Spring Boot, `-Dquarkus.http.test-port=0` for Quarkus and
`-Dmicronaut.server.port=-1` for Micronaut.

### Spring Boot without a proxy

I ran Spring Boot 3.5.3 with Spring 6.2.8 on JDK 21. I checked JUnit 5.12.2
and TestNG 7.10.2 with both Maven Surefire 3.5.3 and Gradle 8.12.
Run the tests once to put the jars in the Maven or Gradle cache. For TestNG use
`--runner testng`. One command can record, pick and check.

```bash
lesstests auto --in-process --out run --runner junit --repair -- mvn test
```

To take the steps by hand, use a fresh folder and run one of the two commands this prints.

```bash
lesstests watch --runner junit --in-process --out run
```

This command exits after building a test agent and the listener in one jar.
The agent uses ASM from Spring Core. With a custom `--classpath` include Spring Core
as well as the runner jars. Keep Surefire's default system class loader. The agent goes in through
`maven.surefire.debug` and `maven.failsafe.debug`, so the JVM options in your pom stay as they are, also with `@{argLine}`.
Forks and time limits stay the same. Leave these two options out of your own command, `MAVEN_OPTS`, `MAVEN_ARGS` and
the `.mvn` folder. JVM options that your pom gives in one of these two properties stay in front of the agent. A value
in a profile, in a module or with a `${...}` does not reach the test JVM during the recording, and a warning says so.

This works differently when a pom of the project sets `debugForkedProcess`. Maven then ignores the two options, so the
agent goes in through `-DargLine` for every module. A module whose plugin has its own `argLine` loses the agent and all its
requests, also with `@{argLine}`. A warning names its pom. Write `${argLine}` in that `argLine` to keep the agent.

The Gradle init script adds the agent to each test worker when the listener jar
contains it. No project edit is needed with the default setup.

```bash
lesstests join --run run
lesstests reduce --recording run/suite.jsonl --out pick
```

Use the [Maven or Gradle repair command](#check-the-pick) without the agent. Keep tests serial and finish
reading each response in its test.

* MockMvc supplies the result before its default assertions. Async dispatch updates the
  same request. If a filter or controller throws and MockMvc returns no result, `join`
  counts one unanswered request. See [how it counts](any-suite.md#the-items).
  For GET with no query string, I encode the MockMvc parameters as a query.
* WebTestClient works with a controller or a server. The agent reads Spring's own saved
  bytes after the test. A call through MockMvcWebTestClient counts only once.
* I ran REST Assured 5.5.5 on a random port with Apache HttpCore 4.4.16. The agent
  follows each HTTP exchange, including redirects, and copies response bytes as they
  are read. Ordinary calls from the app through Apache HttpClient are excluded.
* A body can be missing or partial for an unread or cancelled stream, a MockMvc multipart
  upload or a request that cannot be read twice. The recorder warns about known gaps
  and sets `incomplete` in `exchanges.jsonl`. Join counts those requests and keeps
  the bytes available.
* A WebTestClient or REST Assured call that fails, such as a timeout or a closed connection,
  counts as unanswered. So does an answer that comes after its test ended. A REST Assured
  call that cannot connect sends no request and is not recorded.
* The agent uses internal client methods and fields. If a method it needs is missing,
  it warns and `join` rejects that run. Check counts and warnings on other versions. It holds bodies in memory until the test ends. Keep the files private.

### Ktor without a proxy

`testApplication` opens no port, so a proxy sees nothing. Run the tests once with
`useJUnitPlatform()` in the build, then use a fresh folder and one of the two printed commands.

```bash
lesstests watch --runner junit --in-process ktor --out run
```

With a custom `--classpath` include the Kotlin compiler jar, since the agent uses its ASM.
Continue with [join and reduce](#spring-boot-without-a-proxy) and the usual [repair command](#check-the-pick).

* I checked Ktor 2.3.12, 3.1.3 and 3.6.3. If a hook is missing in another version, `join` refuses the run.
* Requests may run in parallel inside one test. Finish them before it returns, and keep the tests serial.
* Calls to `externalServices` are left out.
* A WebSocket and a request that gets no answer count as unanswered. With Ktor 2 this includes a server error that no handler catches.
* A large upload that the server never reads and an answer that breaks off are marked `incomplete`. Ktor 3.6 hides such a break from the client, and then the recording holds what the client got.

## ScalaTest with sbt

An agent follows ScalaTest itself, so the project needs no edit. Run the tests once to cache the
Scala compiler, since the agent uses its ASM. For route tests with the test kit of Akka HTTP or Pekko HTTP
use a fresh folder and run the command this prints.

```bash
lesstests watch --runner scalatest --in-process --out run
lesstests join --run run
lesstests reduce --recording run/suite.jsonl --out pick
```

For tests that call a server, give `--listen` and `--upstream` in place of `--in-process`, as with [the proxy](#use-a-proxy).
Keep `--server` and `testOnly` with sbt 2. Its background server keeps the variables of an earlier run, so a new recording
would land in the old folder, and its plain `test` leaves out suites that passed before. With a start script
older than sbt 1.5 leave out `--server`.
To run one project or some suites, replace `testOnly *` in the printed command with a task such as `server/testOnly *Routes*`.
For a cross built project use `+testOnly *`. A test then counts once and holds the requests of all Scala versions.
Repair starts the same agent without a recording. It leaves out every test that is not in the list.

```bash
lesstests repair --order pick/order.txt --kept pick/cover.txt --out checked --ids junit \
    --run 'rm -f target/test-reports/*.xml; LESSTESTS_TESTS={file} JAVA_TOOL_OPTIONS="-javaagent:$PWD/run/lesstests.jar" \
    sbt --server "set every fork := true" "testOnly *"; cp target/test-reports/TEST-*.xml {reports}/'
```

[Run the finished list](commands.md#run-the-finished-list) with this command, also in a CI job.

```bash
LESSTESTS_TESTS="$PWD/checked/repaired.txt" JAVA_TOOL_OPTIONS="-javaagent:$PWD/run/lesstests.jar" \
    sbt --server "set every fork := true" "testOnly *"
```

* A test starts before its `beforeEach`. Requests in `afterEach`, `beforeAll` and `afterAll` stay outside the tests.
* A route test that rejects a request has no status, so it counts as unanswered and stays in the pick.
* Requests that call an http4s route or a Play controller directly are not recorded. Join then shows zero requests.
  Let these tests call a server on a port and record them with the proxy.
* Keep suites and async tests serial. `join` refuses overlapping tests.
