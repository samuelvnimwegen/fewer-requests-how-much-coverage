# Java suites and thesis subjects

Use this page for the Java projects run by `lesstests record`. For your own project see [JUnit, TestNG and Spring](jvm.md) or [choose another runner](README.md#what-do-you-use).

See [the full run](commands.md#a-full-run) for the commands after setup.

## Workflow

This workflow runs on the PetStore, VAmPI, Restful Booker and Google Drive suites of Besjes et al. and on the integration tests of Apache Fineract. PetStore, VAmPI and Restful Booker also support [EvoMaster suites](commands.md#record) with JUnit 5 under Maven.

```mermaid
flowchart LR
    suite[Test suite] --> record[Record]
    record --> coverage[Coverage]
    record --> rerun[Rerun]
    rerun --> compare[Compare]
    coverage --> select[Select]
    select --> known[Known bugs]
    coverage --> merge[Merge]
    coverage --> plan[Plan]
    merge --> bench[Bench]
    plan --> bench
```

| Step | Command | What it does | Code |
|---|---|---|---|
| Record | `lesstests record` | Runs every test alone through a proxy and stores each request and answer. | `record/`, `subject/` |
| Coverage | `lesstests coverage` | Measures every test and the whole suite with RESTCov. | `coverage/` |
| Select | `lesstests select` | Builds smaller suites by coverage and compares them with random suites and, on request, Greedy, FAST++ and tied picks. | `select/` |
| Known bugs | `lesstests known-bugs` | Counts the hand labelled faults each smaller suite of Select keeps. | `labels/` |
| Merge | `lesstests merge` | Joins tests that hit the same operation and status into one test. | `merge/` |
| Plan | `lesstests plan` | Plans Original and Select for a suite that Merge can't rewrite. | `merge/merge_and_plan.py` |
| Bench | `lesstests bench` | Runs every version as one whole suite and times it. | `bench/` |
| Rerun | `lesstests rerun` | Runs the tests again in a chosen order, resetting the service only when a policy says so. | `rerun/`, `record/policies.py` |
| Compare | `lesstests compare` | Compares two runs test by test. | `rerun/compare.py` |

`record --code-coverage` adds server code coverage with JaCoCo to every step after it.

## What to install

* Python 3.12 or newer with [uv](https://docs.astral.sh/uv/)
* Java 21 and Maven
* Docker
* Java 25, only for Fineract

RESTCov is not part of this repo, because its license is CC BY-NC-SA 4.0. Clone it from [github.com/2tolgahan2/RESTCov](https://github.com/2tolgahan2/RESTCov) and point the tool at its `restcov.py`.

```bash
uv sync
export LESSTESTS_RESTCOV=/path/to/RESTCov/restcov.py
```

## Ports

| API | Proxy | Server | JaCoCo agent |
|---|---|---|---|
| PetStore | 8081 | 8082 | 8083 |
| VAmPI | 5001 | 5002 | none |
| Restful Booker | 3001 | 3002 | none |
| Fineract | 8091 | 8092 | 8093 |
| Google Drive | 8089 | live | none |

## PetStore

PetStore runs from the local image `petstore-local:f673af60-lf-20261005`. The proxy takes port 8081, where the tests send their requests, and the container takes port 8082.

## VAmPI and Restful Booker

Both run from public images, pinned by digest, so `docker run` pulls them the first time.

| API | Image | Digest |
|---|---|---|
| VAmPI | `erev0s/vampi` | `sha256:0a5a224b6e14ae7da6a6ea265178ff71286ff903aec74adee98f660bb0e4ca12` |
| Restful Booker | `mwinteringham/restfulbooker` | `sha256:a87ae093264caf64cad2557256921cbdb1fec466d6356b5e140e3f060b904f04` |

The compose file of Besjes et al. names `mwinteringham/restful-booker`, which does not exist on Docker Hub. The image without the dash is the one the Restful Booker project publishes.

The proxy takes the port the tests call, 5001 for VAmPI and 3001 for Restful Booker. A restart before each test resets both. Restful Booker keeps its bookings in memory and seeds ten random ones at start. VAmPI keeps a SQLite file, which the tool puts in tmpfs so a restart wipes it. VAmPI then has no tables until a test calls `/createdb`, which every test class of Besjes et al. does before its tests. Neither server runs on the JVM, so neither has code coverage.

`/createdb` fails by chance about 1 time in 25. It gives its seeded books random titles below 100, and when two are equal it answers 500. The class setup then fails and TestNG skips the test. So for VAmPI, Record resets and runs a skipped test again, up to 3 more times, and prints a line for each redo. Other subjects keep a skipped test as it is, since a test can be skipped on purpose. At the end `record` lists every test that is still skipped. To try those again, delete their files under `tests/` in the recording and run `record` on the same folder.

Every VAmPI record starts with that `GET /createdb`, so it counts once per test in the request numbers of `select`. A run of the whole suite sends it once per class. It adds the same coverage items to every test, so it does not change which tests Select keeps.

## Fineract

Fineract needs Java 25, since its build plugins load the server's classes. Run the tool with `JAVA_HOME` pointing at a JDK 25, and the tests run on the JDK that Gradle's toolchain picks.

Build the server image once from the same commit as the source, with git versioning switched off since a shallow clone has no tags:

```bash
cd /path/to/fineract
JAVA_HOME=/path/to/jdk-25 VERSIONING_DISABLE=true ./gradlew :fineract-provider:jibDockerBuild -Djib.to.image=fineract-local:feb1ba4 -x test
```

Fineract runs from `fineract-local:feb1ba4` next to `postgres:18.3`, on a Docker network of their own. Tests that need LocalStack or the OAuth2 mock server of Fineract's CI fail, since the tool only starts Fineract and Postgres.

## Google Drive

Google Drive needs an OAuth client of a Google account you don't mind losing data in. The tests create files and empty the Drive trash.

Put `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` and `GOOGLE_REFRESH_TOKEN` in a file only you can read and pass it with `--env-file`. The Drive client prints its token request and every access token it gets, so the tool replaces every bearer token and every value of 8 characters or more from that file with `<redacted>` in the TestNG console logs it keeps.

The proxy's certificate authority is in `~/.cache/lesstests/ca`.

## Code coverage

Code coverage needs the `lib` folder of a JaCoCo release with `jacocoagent.jar` and `jacococli.jar` (0.8.14 or newer, for Fineract's Java 25 classes), given with `--jacoco` or `LESSTESTS_JACOCO`.

The helper runs on the `java` on the PATH, which needs to be 16 or newer, so the Java 21 above works. Google Drive has no code coverage, since its server isn't ours to run.

## Parallel runs

Set `LESSTESTS_LANE` to a nonnegative whole number before running a command.
For example, `LESSTESTS_LANE=1 lesstests record ...` uses ports 8191, 8192
and 8193 for Fineract. Each lane adds 100 times its number to every local
port. Docker container and network names end in `-lane1` in that example.
An unset value or zero uses the default ports and names. An empty value is an
error, so a script with an empty variable can't land in lane zero by accident.
Give concurrent runs different lanes and separate output folders.

A lane must keep every port under 65536, which for Fineract means lane 574 at
most. The command stops before it starts anything when the lane is too high.

In a lane above zero the PetStore tests still call their fixed port. A test
listener sends REST Assured requests to the lane's proxy instead. A test that
opens its own connection without REST Assured still reaches the port of lane
zero, so keep such a suite in lane zero.

Lanes only move what the tool starts. Three things stay shared.

* A test that opens a fixed port of its own on the host collides with the same
  test in another lane. Fineract's `CreditBureauTest` does this with a mock
  server.
* Two commands that read the same recording at the same time can write the
  same cache files inside it. Give each one its own copy of the recording.
* Two Google Drive runs with the same account see each other's files and
  trash. Each lane has its own certificate authority folder, which ends in
  `-lane1` for lane 1, but the account is still one.

With Fineract in a lane above zero, the env file must not set the backend
address to another value than the lane's. The command stops when it does.

Recorded paths of a live API changed with this feature in one small way. A
request target is only cut down to its path and query when it starts with
`http://` or `https://`. A path that carries a URL in its query now stays whole.
