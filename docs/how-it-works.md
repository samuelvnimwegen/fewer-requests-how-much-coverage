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

A family can carry a rule that limits it to one case of its operation. Without a rule the proxy changes the first reply that the family matches. With a rule it changes the first matching reply that the rule allows, and leaves the others alone. There are two kinds of rule.

* **Request values.** The rule lists top level fields of the JSON request body with their values. It allows the reply to a request that has every one of them. More fields at the top level of the request do not matter. A value that is an object or a list must be equal as a whole. A request without a JSON object as body is never allowed, and a body with `NaN` or `Infinity` is no JSON. A gzip body is decoded first. A request that names another content encoding is never allowed, because the tool can't read its body.
* **True value.** The rule gives the value that the changed field has in the reply of the server. It only fits a change in the body. A family that changes the status has no field, so a true value rule never allows it.

A number equals the same number in another spelling, so 1200 fits 1200.0 and 0.1 fits 1e-1. Numbers are compared exactly, so 0.1 does not fit 0.10000000000000001. A boolean never equals a number, also inside an object or a list. A number in a rule must be one that the plan file can hold exactly. The tool refuses to load a plan with a rule that holds another number, `NaN` or `Infinity`, or that nests objects and lists deeper than 8 levels. Numbers outside a rule are read as before. For a family with a rule the proxy also reads the numbers of the reply exactly, so a true value rule can fit a number with more digits than the tool can otherwise hold. Such a number can be removed with its field but not changed.

When the field path runs through a list, one reply has several places with that path. A true value rule allows the reply as soon as one of the places that the family matches holds the value. The proxy then changes every place that the family matches in that reply, also the places with another value. A family matches a place by its path and its change, so a wrong number family leaves a text at the same path alone. With the path `[null, "v"]`, a wrong number change and the true value 1, the reply `[{"v": "active"}, {"v": 1}, {"v": 7}]` becomes `[{"v": "active"}, {"v": 2}, {"v": 8}]`. A true value rule also can't tell two cases apart that return the same value in the same field. A rule on a value that the server or the clock made, such as an ID or a date, fits no reply on another run, so such a family changes nothing.

`fault-plan --cases` draws families with a rule from the recording. Half get a rule on request values and half a rule on a true value. A kind with too few cases gives its places to the other kind. Inside a kind every operation gets a turn before any gets a second. A status change is never drawn with a rule. A case can change any field of its reply, so the draw tries its fields and changes in a random order until one passes. Two spellings of one number, such as `1e23` and `100000000000000000000000`, are one case. The draw keeps a rule only when it passes three checks.

* **It narrows.** The rule must allow fewer replies than those in which the field can be changed at all. A reply without the field can't be changed, so it does not count. Without this check a rule can look narrow next to all replies of the operation and still hit every reply that has the field.
* **It is stable.** The rule must fit the same calls of every test in each other healthy recording: the same number of replies, at the same places among the calls of that test to the operation. This keeps out values that differ from run to run or that move between calls. The draw refuses to run without at least one such recording. It also refuses the recording of the draw itself and a recording that holds other tests. A test only receives a case family when it passed with no proxy errors in every recording.
* **A passing test receives it.** As for every family, only tests that passed with no proxy errors can enter the plan.

Some values never enter a rule. A request rule only takes numbers and booleans from the top level of the body, because a text is often a random name. A true value rule takes a number, or a text of letters with dots such as `loan.active`, from a field with a name. Both leave out a field whose name looks like an ID or a date: `id`, a name that ends in `Id`, `Ids`, `ID`, `_id`, `_ids`, `On` or `At`, and a name with `uuid`, `guid`, `date`, `time`, `created`, `updated`, `modified`, `day`, `month` or `year` in it. The filter goes by the name only. A made up value under another name still gets into a rule when it is the same in every recording, and a generated text with a dot in it, such as `fake.alice`, looks like a code to the draw. A subject can add names of its own. Fineract adds `version` and `args`.

`fault-run` resets the service before each test. The healthy control must pass and the selected test method must acknowledge the matching reply. The proxy then changes one matching reply on a fresh run and checks for a client receipt again. An assertion failure or client error counts as caught only if it repeats with the same failure kind and class under another passing control.

Catching a changed reply shows what the client checked. On two small datasets, FastAPI and Restful-Booker, response faults ranked small suites poorly against server faults, so a caught response fault is no proof of a server bug.
