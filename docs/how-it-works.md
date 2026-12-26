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

The tool counts the eighth criterion, parameter values, itself. It reads the enum and boolean parameters of the API description and lists the documented values each test sends.

## 3. Select

At each budget, an integer program keeps the tests that reach the most coverage items, and among those the ones with the fewest requests. Random draws 30 suites of the same size. A second random baseline also matches how many tests send each number of requests. Two more baselines run when `--baselines` names them. Greedy keeps adding the test that reaches the most items not reached yet. FAST++ reads the test code and no coverage, and draws 30 suites that are spread over tests with different text. The tied picks are other suites that are exactly as good as Selected, with as many tests, items and requests. They show how much of a Selected number comes from the method and how much from the one answer the solver happened to return.

The same step builds a regression suite and a smoke suite for Selected, and for Greedy when Greedy is a baseline. They have no budget. The regression suite is the fewest tests that keep every RESTCov item, the smoke suite the fewest that keep every operation.

All of them pick from the recording. RESTCov measures every smaller suite once more on its own logs, and the tool stops if that differs from the joined items. The budget program sees the seven RESTCov criteria, and the parameter values too with `--parameter-values`.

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

A family can carry a rule that limits it to one case of its operation. Without a rule the proxy changes the first reply that the family matches. With a rule it changes the first matching reply that the rule allows, and leaves the others alone. There are two kinds of rule.

* **Request values.** The rule lists top level fields of the JSON request body with their values. It allows the reply to a request that has every one of them. More fields at the top level of the request do not matter. A value that is an object or a list must be equal as a whole. A request without a JSON object as body is never allowed, and a body with `NaN` or `Infinity` is no JSON. A gzip body is decoded first. A request that names another content encoding is never allowed, because the tool can't read its body.
* **True value.** The rule gives the value that the changed field has in the reply of the server. It only fits a change in the body. A family that changes the status has no field, so a true value rule never allows it.

A number equals the same number in another spelling, so 1200 fits 1200.0 and 0.1 fits 1e-1. Numbers are compared exactly, so 0.1 does not fit 0.10000000000000001. A boolean never equals a number, also inside an object or a list. A number in a rule must be one that the plan file can hold exactly. The tool refuses to load a plan with a rule that holds another number, `NaN` or `Infinity`, or that nests objects and lists deeper than 8 levels. Numbers outside a rule are read as before. For a family with a rule the proxy also reads the numbers of the reply exactly, so a true value rule can fit a number with more digits than the tool can otherwise hold. Such a number can be removed with its field but not changed.

When the field path runs through a list, one reply has several places with that path. A true value rule allows the reply as soon as one of the places that the family matches holds the value. The proxy then changes every place that the family matches in that reply, also the places with another value. A family matches a place by its path and its change, so a wrong number family leaves a text at the same path alone. With the path `[null, "v"]`, a wrong number change and the true value 1, the reply `[{"v": "active"}, {"v": 1}, {"v": 7}]` becomes `[{"v": "active"}, {"v": 2}, {"v": 8}]`. A true value rule also can't tell two cases apart that return the same value in the same field. A rule on a value that the server or the clock made, such as an ID or a date, fits no reply on another run, so such a family changes nothing.

`fault-run` resets the service before each test. The healthy control must pass and the selected test method must acknowledge the matching reply. The proxy then changes one matching reply on a fresh run and checks for a client receipt again. An assertion failure or client error counts as caught only if it repeats with the same failure kind and class under another passing control.

Catching a changed reply shows what the client checked. On two small datasets, FastAPI and Restful-Booker, response faults ranked small suites poorly against server faults, so a caught response fault is no proof of a server bug.

## Request cases

A request case is one request seen by its operation, its `command` query argument, the status it got and the inputs the test chose. The inputs are the path, the JSON body leaves and the query arguments. Path segments stay as sent, empty ones included. Arrays keep their order, and a repeated query argument keeps its position apart from its name. Numbers are read exactly, so `100` and `100.0` are the same input while two large numbers that differ in the last digit stay apart. A JSON string stays a string. A body that is not JSON counts by its hash. Credentials only count as a mark. The main user is the first visible, non empty `Authorization` value of the recording. Any other value is another user, and a request without one has no user. The HTTPS recorder hides every credential as `<redacted>`, and such a request counts as an unknown user.

`cases` builds the cases of two recordings and lists the cases of the original that the new one never sends. Coverage items count parameter names, so a rewritten suite and a cut one can look the same there. Cases also see the values.

### Where a value came from

Some values change from run to run without the test choosing them, such as an id the server hands out. Comparing them as literals would make two runs of the same suite differ. So each value can get an origin in place of its literal, and two values with the same origin are equal.

Origins come from a class that follows the `Origins` protocol. Each recording gets a fresh one. Each subject names its class, and the default below is the fallback for a subject without one, a recording without a subject or a subject the tool does not know.

A recording does not keep the order its tests ran in, so the order is a guess. It comes from the `Date` header of each test's first answer. A test without a readable `Date` uses the time its record was saved in its place. Equal times go by the save time, then by the test id. A copied recording loses the save times, and a recorder clock that differs from the server clock can turn the order around when both kinds of time are mixed.

The default knows only what holds for any API. A successful answer that holds a whole number or a string under a key named `id`, or ending in `Id`, `ID` or `_id`, issues that value as an id. A later request that sends it as a path segment, or under such a key, uses an id made by the run. The ids of one request are numbered, like `<id 1 from the run>` and `<id 2 from the run>`, so a request that sends one id twice stays apart from one that sends two ids. Every other value stays as sent.

This default can't know a few things.

* A generated name, a random string or today's date stays a literal, so two runs of the same suite can differ on it. Only a profile written for the API can say which helper made such a value.
* It doesn't know which kind of resource an id points to. A client id and a loan id from the run look the same.
* A fixed literal that happens to equal an issued id gets the origin by mistake. A plain number in a path is taken for an id as soon as the run issued that number.
* An id the server hands out under another name, or only in a header, stays a literal.
* Tests that start in the same second are read in the order of their ids, which may not be the order they ran.

### The Fineract profile

Fineract has its own origins, written by hand for this one API from its routes and its test helpers. Nothing checks them against the test source, so they can be wrong in a few ways. They only apply under `/fineract-provider/api/v1`. Any other path gets the default rule.

* **Typed ids.** A create of a known collection, like `POST /v1/loans`, issues a `resourceId` of that kind, and so do list and paged reads of a loan's charges and transactions. A charge or transaction of a loan belongs to that loan, and a paid charge is looked up under its loan. A path slot or a known body key, like `clientId` or `paymentTypeId`, only gets an origin when the run issued the same number as that kind. So a client id and a loan id with the same number stay apart, and a client id sent where a loan id belongs stays a literal.
* **Numbered ids.** Ids are numbered by kind and parent within one request, so roles `[5, 5]` and `[5, 6]` stay apart. A number in the path or under an id key of a kind the profile does not know falls back to the default rule with the same numbering. Words in a path never do.
* **Generated values.** A few fields count as made by the run on a successful create body, such as GL account names and product names. Others count by the prefix the helpers put in front of a random tail, such as `TAX_GRP_` or `EXT_`, and the prefix stays in the case. A test that chooses such a value on purpose loses that choice.
* **Credentials.** Fields named like `password` or `token` count only as a credential.
* **What it misses.** Client names, generators that only some test classes use, such as random user names, and dates taken from the clock still count as literals. The table of routes and keys also misses routes it was never written for.

### Against removal of whole tests

`cases --removal` asks what simply cutting whole original tests would keep with the same number of requests as the new recording. A test costs the requests it sent and keeps every case it sent. An integer program finds the set of whole tests with the most cases within that budget, and among those the one with the fewest requests. It uses the same reach constraint as Select and checks its answer by counting the cases of the chosen tests again. The random baseline shuffles the tests with a seed and keeps each one that still fits, once per draw. These are random greedy fills, not uniform samples of the sets that fit.

The comparison is only fair when a value that changes from run to run has an origin. With the default origins a random name or a date stays a literal. A second recording of the same tests then already loses cases, while a set of whole original tests keeps its own literals. On an API whose tests make such values, read the numbers only with origins written for that API.

Removal is scored on the original recording. A kept test gets every case it sent in the full run, and nobody runs the kept tests again, so a test that needed an earlier test's data could send other traffic on its own. Each test pays for its own requests. A class setup that a whole class shares would be paid once, but the tool runs every test alone, so its recordings hold no shared setup and the program has none.

A case says nothing about server state, about what the test asserts on the answer, or about headers other than credentials.

## Where the requests come from

`hooks` sorts the exchanges and the frames by time. Each exchange goes to the innermost frame open when the proxy got it, which is the one that started last, or the one that ends first when two start together. A frame holds its start time but not its end time, so a request at the very end of a body belongs to what comes next. When two frames start and end at the same time, the kind decides in the order `body`, `before-test`, `after-test`, `shared`, then the names, never the order in the file. A request outside every frame is its own place, `outside`.

The proxy knows no thread or test, so the join trusts the clock alone. A request close to a frame edge can land in the wrong frame, for example when the helper reads the clock a little late or the request runs on a worker thread. So the report counts the requests within 5 ms of any frame edge.
