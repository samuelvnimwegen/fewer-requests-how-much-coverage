# How it works

The tool works in six steps. This page says what each step does and why. The [overview](README.md) shows how they connect.

## 1. Record

The tool copies the Maven or Gradle project and compiles it once. It then runs every test alone in a fresh JVM. The test code is never changed. It stores every request and answer, plus whether the test passed.

How the tool gets between the tests and the API differs per API.

### PetStore

PetStore runs in a local container that restarts before each test. The tests call it on a fixed port, so the tool listens on that port and passes each request on.

### Fineract

* **Reset.** Fineract keeps its data in Postgres, so it runs in a local container next to a Postgres container. After the first start the tool copies each database to a template. A reset stops Fineract, makes each database again from its template and starts Fineract, which takes about 48 seconds.
* **Reset per class.** That's too slow before each of its 3,053 tests, so Fineract resets before the first test of each class instead. The tests of one class still run alone, each in its own JVM, but see what the earlier ones of that class left behind. A run that stopped halfway through a class records that whole class again.
* **Address.** The tests read the server's address from `BACKEND_PROTOCOL`, `BACKEND_HOST` and `BACKEND_PORT`, so the tool points those at its proxy.
* **Build.** Fineract's tests are JUnit 5 and its build is Gradle. The tool adds an init script to its Gradle run that writes the test classpath, the java binary of the module's toolchain and the JVM flags of the module's test task.
* **Finding and running the tests.** A small Java class of the tool, `LesstestsJUnit`, gets compiled next to the copy. It lists the tests through the project's own JUnit Platform, which also finds package private, inherited, nested and parameterized tests, and leaves `@Disabled` ones out. It also runs a list of tests and writes one outcome per method, the worst one over the runs of a parameterized test.

### Google Drive

Google Drive is a live HTTPS API that can't be reset.

* **Proxy.** The tool runs an intercepting proxy with its own certificate authority, and adds a TestNG listener to its copy of the project that points RestAssured at that proxy. RestAssured builds its own HTTP client, which ignores the JVM's proxy settings, so the listener is the only way in without touching a test.
* **Secrets.** The token request to `oauth2.googleapis.com` is passed on but never stored, and every `Authorization` and cookie header is stored as `<redacted>`.

## 2. Coverage

RESTCov measures every test alone and the whole suite. The tool reads the covered items out of RESTCov's report. It checks that the items give the same counts as RESTCov, and that the tests together add up to the whole suite.

## 3. Select

At each budget, an integer program keeps the tests that reach the most coverage items, and among those the ones with the fewest requests. Random draws 30 suites of the same size. A second baseline also matches how many tests send each number of requests.

All three pick from the recording. RESTCov measures every smaller suite once more on its own logs, and the tool stops if that differs from the joined items.

## 4. Merge

RESTCov counts parameter names, not values, and one request only gets one status back. So the tool groups the tests that send one request by operation, real status and content types.

* **Check first.** The tool checks that its own matching of each request to an operation agrees with RESTCov, and stops when it doesn't.
* **Build the merged test.** In each group, the test that sends the most documented parameter names becomes the base. A copy of the base also sends the names the other tests send, with one value each, taken as plain literals from their `Map.of` calls.
* **Try it.** The copy is added to the base's class, compiled and recorded alone. It only stays when it sent one request and got the group's status back. When it doesn't, its donors split in two halves and both halves get tried again, for at most four rounds.
* **Plan the versions.** A smallest cover program picks two versions that keep every RESTCov item of the full suite: Select from the original tests only, and Select + Merge from the original tests plus the merged copies.

Merge only rewrites the TestNG suites. Fineract's tests go through a generated client, so `lesstests plan` plans Original and Select for it without a Merge step, and counts the tests that sent exactly one request.

## 5. Bench

Original, Select and Select + Merge each run as one whole suite in one JVM, through the proxy, once per round. The order rotates every round, so no version always runs first, and one Original run warms up before the first round.

Every run gets measured again with RESTCov, and kept coverage compares a run with the Original run of the same round. The report gives the median runtime, the change against Original, a paired Wilcoxon signed rank test, and the RESTCov items and value items each version kept. A value item is one value a request sent for a documented query or header parameter.

## 6. Code coverage

With `record --code-coverage`, the PetStore or Fineract server runs with the JaCoCo agent, which counts the lines, branches and methods of the server's own package that ran.

* **Agent.** The agent joins the container's `JAVA_TOOL_OPTIONS` and listens on a TCP port, so the image stays the same. After every reset the tool sets the counters back to zero, and after every test it saves them to one dump file per test.
* **Idle code.** Fineract runs scheduled jobs in the background, one of them every minute, and their code would end up in whatever test ran at that moment. So before the first test the tool lets a fresh Fineract run alone for 16 minutes and saves that idle dump, and every count leaves out the probes the idle dump hit.
* **Class files.** After the run the tool copies the class files out of the image, since JaCoCo matches a class by the exact bytes that ran.
* **Counting.** A small Java helper next to the tool counts any group of dumps: it joins their probes, leaves out the idle ones and lets JaCoCo count. Before the first count it checks itself once against JaCoCo's own report on all dumps, and stops when they differ.
* **Code kept.** The code a version keeps of a reference is what both cover, which is the version plus the reference minus both joined, since JaCoCo joins coverage probe by probe. A line counts as kept when both reached it, even through other branches.

Select still picks tests on RESTCov only. `select`, `plan` and Bench then report lines, branches and methods kept next to the RESTCov items, and Bench compares each run with the Original run of its round.

## Testing what a client catches in a response

`faults` groups matching responses by API operation, command query value, original status, field path and edit. For example, dropping the ID from a successful pet lookup is one family. A receiver is a test whose recording contains a reply the proxy could change that way.

`fault-plan` gives each eligible kind of change a turn. Within a kind, each operation gets a turn before any gets a second, while it still has families left. One seed controls the family order and a separate random draw of passing receivers. The time estimate counts a healthy run and a changed run for each pair. It estimates reset time from gaps in the recording and leaves out compilation and repeats.

`fault-run` resets the service before each test. The healthy control must pass and the selected test method must acknowledge the matching reply. The proxy then changes one matching reply on a fresh run and checks for a client receipt again. An assertion failure or client error counts as caught only if it repeats with the same failure kind and class under another passing control.

Catching a changed reply shows what the client checked. On two small datasets, FastAPI and Restful-Booker, response faults ranked small suites poorly against server faults, so a caught response fault is no proof of a server bug.

## Where the requests come from

`hooks` sorts the exchanges and the frames by time. Each exchange goes to the innermost frame open when the proxy got it, which is the one that started last, or the one that ends first when two start together. A frame holds its start time but not its end time, so a request at the very end of a body belongs to what comes next. When two frames start and end at the same time, the kind decides in the order `body`, `before-test`, `after-test`, `shared`, then the names, never the order in the file. A request outside every frame is its own place, `outside`.

The proxy knows no thread or test, so the join trusts the clock alone. A request close to a frame edge can land in the wrong frame, for example when the helper reads the clock a little late or the request runs on a worker thread. So the report counts the requests within 5 ms of any frame edge.
