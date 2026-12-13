# Setup

## What to install

* Python 3.12 with [uv](https://docs.astral.sh/uv/)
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
| Fineract | 8091 | 8092 | 8093 |
| Google Drive | 8089 | live | none |

## PetStore

PetStore runs from the local image `petstore-local:f673af60-lf-20261005`. The proxy takes port 8081, where the tests send their requests, and the container takes port 8082.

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
