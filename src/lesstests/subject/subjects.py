"""The APIs of the study: where their suites live and how a run reaches each one."""

from collections.abc import Callable
from dataclasses import dataclass, field, is_dataclass, replace
from pathlib import Path
from typing import Any, Protocol

from lesstests.cases.origins import Origins, RunIds
from lesstests.coverage.jacoco import JaCoCo, NoServerCoverage, ServerCode, ServerCoverage
from lesstests.record.proxy import Address, InterceptingProxy, Proxy, RecordingProxy
from lesstests.record.recording_reset import EveryClass, EveryTest, ResetPolicy
from lesstests.record.tls import CertificateAuthority
from lesstests.subject.fineract_cases import FineractOrigins
from lesstests.subject.java import (
    BuiltProject,
    ClassNameFromFile,
    GradleProject,
    JavaSuite,
    JUnitLauncher,
    JUnitSuite,
    JvmRunner,
    JvmSettings,
    Launcher,
    MavenProject,
    MissingImports,
    Overlay,
    SourceFix,
    SuiteFinder,
    TestNgLauncher,
)
from lesstests.subject.lane import Lane
from lesstests.subject.service import (
    ContainerSpec,
    DatabaseService,
    DockerService,
    PostgresSpec,
    RemoteService,
    Service,
)


class Toolchain(Protocol):
    """How a subject's suite gets built, found and run: Maven with TestNG, or JUnit 5 under Gradle or Maven."""

    @property
    def mergeable(self) -> bool:
        """Whether the Merge step can rewrite these tests. It only knows the TestNG sources of Besjes et al."""
        ...

    def project(self, source: Path, workdir: Path, overlays: tuple[Overlay, ...]) -> BuiltProject:
        """Set up a copy of the project, without building it.

        Returns:
            The project.
        """
        ...

    def suite(self, project: BuiltProject, package: str, settings: JvmSettings) -> SuiteFinder:
        """Point at the tests of one package in a built copy.

        Returns:
            What finds the tests.
        """
        ...

    def launcher(self) -> Launcher:
        """Name the test framework's side of a test JVM.

        Returns:
            The launcher.
        """
        ...


@dataclass(frozen=True, slots=True)
class MavenTestNg:
    """Maven builds the copy, the sources name the tests and TestNG runs them."""

    @property
    def mergeable(self) -> bool:
        """Merge works on these sources."""
        return True

    def project(self, source: Path, workdir: Path, overlays: tuple[Overlay, ...]) -> BuiltProject:
        """Set up a Maven copy.

        Returns:
            The project.
        """
        return MavenProject(source, workdir, overlays)

    def suite(self, project: BuiltProject, package: str, settings: JvmSettings) -> SuiteFinder:
        """Read the tests from the sources.

        Returns:
            The suite.
        """
        return JavaSuite(project.workdir, package)

    def launcher(self) -> Launcher:
        """Run TestNG.

        Returns:
            The launcher.
        """
        return TestNgLauncher()


class JUnitToolchain:
    """The JUnit 5 side that every JUnit toolchain shares: `LesstestsJUnit` finds and runs the tests."""

    __slots__ = ()

    @property
    def mergeable(self) -> bool:
        """Merge can't rewrite these tests, since it reads the `Map.of` calls of TestNG sources."""
        return False

    def suite(self, project: BuiltProject, package: str, settings: JvmSettings) -> SuiteFinder:
        """Ask JUnit for the tests.

        Returns:
            The suite.
        """
        return JUnitSuite(project, package, settings)

    def launcher(self) -> Launcher:
        """Run JUnit through `LesstestsJUnit`.

        Returns:
            The launcher.
        """
        return JUnitLauncher()


@dataclass(frozen=True, slots=True)
class GradleJUnit(JUnitToolchain):
    """Gradle builds one module of the copy, and JUnit 5 finds and runs its tests. `env` goes to Gradle only."""

    module: str
    env: dict[str, str] = field(default_factory=dict)

    def project(self, source: Path, workdir: Path, overlays: tuple[Overlay, ...]) -> BuiltProject:
        """Set up a Gradle copy that also compiles `LesstestsJUnit`.

        Returns:
            The project.
        """
        return GradleProject(source, workdir, self.module, overlays, self.env, JUnitLauncher.HELPERS)


@dataclass(frozen=True, slots=True)
class MavenJUnit(JUnitToolchain):
    """Maven builds the copy, and JUnit 5 finds and runs its tests.

    The project needs `junit-platform-launcher` on its test classpath, since `LesstestsJUnit` compiles against it.
    """

    def project(self, source: Path, workdir: Path, overlays: tuple[Overlay, ...]) -> BuiltProject:
        """Set up a Maven copy that also compiles `LesstestsJUnit`.

        Returns:
            The project.
        """
        return MavenProject(source, workdir, overlays, JUnitLauncher.HELPERS)


@dataclass(frozen=True, slots=True)
class SuiteSource:
    """Where a suite lives. `folder` is a project folder whose files take the place of the package folder.

    `fixes` mend files of `folder` that do not compile as shipped. A `toolchain` replaces the subject's own.
    """

    package: str
    folder: str | None = None
    fixes: tuple[SourceFix, ...] = ()
    toolchain: Toolchain | None = None

    def overlays(self, project: Path) -> tuple[Overlay, ...]:
        """Put the suite's files where Maven compiles them.

        Returns:
            One overlay when the suite lives outside its package folder, otherwise none.
        """
        if self.folder is None:
            return ()
        target = str(Path("src", "test", "java", *self.package.split(".")))
        return (Overlay(project / self.folder, target, self.fixes),)


@dataclass(frozen=True, slots=True)
class Timeouts:
    """How long one test alone, one whole suite run and one answer through the proxy may take, in seconds."""

    test: float = 300.0
    suite: float = 1800.0
    request: float = 60.0


@dataclass(slots=True)
class Connection:
    """Everything a run needs to reach the API: the service, its proxy, the JVM settings and the code counters."""

    service: Service
    proxy: Proxy
    settings: JvmSettings
    code: ServerCoverage = field(default_factory=NoServerCoverage)


class Subject(Protocol):
    """An API of the study: where its suites live and how a run reaches it."""

    @property
    def name(self) -> str:
        """The name on the command line, like `petstore`."""
        ...

    @property
    def spec_file(self) -> str:
        """The API description, relative to the project."""
        ...

    @property
    def restcov_base_path(self) -> str | None:
        """A prefix RESTCov strips on top of the description's servers."""
        ...

    @property
    def suites(self) -> dict[str, SuiteSource]:
        """The suites by name."""
        ...

    @property
    def toolchain(self) -> Toolchain:
        """How the suite gets built, found and run."""
        ...

    @property
    def reset_policy(self) -> ResetPolicy:
        """Before which tests Record resets the service."""
        ...

    @property
    def timeouts(self) -> Timeouts:
        """How long tests, suites and answers may take."""
        ...

    @property
    def redo_skipped(self) -> int:
        """How often Record resets and runs a skipped test again. Zero, unless a setup fails by chance."""
        ...

    @property
    def case_origins(self) -> Callable[[], Origins]:
        """Makes the class that says where the values of a request came from, for `cases`."""
        ...

    @property
    def server_code(self) -> ServerCode | None:
        """What JaCoCo measures of the server, or None when the tool can't run the server, like a live API."""
        ...

    def spec_path(self, source: Path, copy: Path) -> Path:
        """Find the API description, in the source project or, when the build makes it, in the built copy.

        Returns:
            The path.
        """
        ...

    def overlays(self, project: Path, suite: str) -> tuple[Overlay, ...]:
        """The files to place into the project copy before it compiles.

        Returns:
            The overlays.
        """
        ...

    def connect(self, env: dict[str, str], jacoco: JaCoCo | None = None) -> Connection:
        """Set up the service, the proxy and the JVM settings without starting anything.

        With `jacoco`, the server runs with the JaCoCo agent.

        Returns:
            The connection.
        """
        ...

    def meta(self) -> dict[str, Any]:
        """The facts a recording stores so a resumed run can check it still talks to the same API.

        Returns:
            The facts.
        """
        ...


class Runners:
    """Builds the test runner a subject needs, with its framework and its timeouts."""

    @staticmethod
    def of(subject: "Subject", project: BuiltProject, output: Path, settings: JvmSettings) -> JvmRunner:
        """Build the runner.

        Returns:
            The runner.
        """
        timeouts = subject.timeouts
        launcher = subject.toolchain.launcher()
        if isinstance(subject, LocalSubject) and isinstance(project, MavenProject) and Lane.current().number:
            # A fault run writes its flags into this properties dict for every trial, so the dict must stay shared.
            settings = replace(settings, classpath=(*settings.classpath, project.compile_listener(output)))
        return JvmRunner(project, output, timeouts.test, settings, launcher, timeouts.suite)


class SuiteCatalog:
    """Looks up a suite of a subject."""

    @classmethod
    def subject(cls, name: str, suite: str | None) -> Subject:
        """Find a subject by name, with the toolchain of one of its suites in place of its own.

        Returns:
            The subject as that suite runs. Without a suite it is the subject as it is.

        Raises:
            TypeError: If a suite needs its own toolchain on a subject that is no dataclass.
        """
        subject = SUBJECTS[name]
        toolchain = None if suite is None else cls.source(subject, suite).toolchain
        if toolchain is None:
            return subject
        if not is_dataclass(subject) or isinstance(subject, type):
            raise TypeError(f"{name} can't take the toolchain of its suite {suite!r}")
        return replace(subject, toolchain=toolchain)

    @classmethod
    def recorded(cls, meta: dict[str, Any]) -> Subject:
        """Find the subject a recording ran on, as its suite runs. Code that reads a recording uses this.

        Returns:
            The subject.
        """
        return cls.subject(meta["subject"], meta.get("suite"))

    @staticmethod
    def source(subject: Subject, suite: str) -> SuiteSource:
        """Find a suite by name.

        Returns:
            The suite.

        Raises:
            KeyError: If the subject has no such suite.
        """
        if suite not in subject.suites:
            raise KeyError(f"{subject.name} has no suite {suite!r}. Known suites: {', '.join(subject.suites)}")
        return subject.suites[suite]


class ServerAgent:
    """Puts the JaCoCo agent into a subject's server container when a run asks for code coverage."""

    @staticmethod
    def attach(
        subject: Subject, container: ContainerSpec, jacoco: JaCoCo | None
    ) -> tuple[ContainerSpec, ServerCoverage]:
        """Add the agent to the container, or leave it as it is without `jacoco`.

        Returns:
            The container to run, and the counters of its server.

        Raises:
            ValueError: If the subject has no server code the tool can measure.
        """
        if jacoco is None:
            return container, NoServerCoverage()
        code = subject.server_code
        if code is None:
            raise ValueError(f"{subject.name} has no JVM server the tool can attach JaCoCo to")
        code = replace(code, port=Lane.current().port(code.port))
        return code.container(container, jacoco), code.agent(jacoco, container.image)


@dataclass(frozen=True, slots=True)
class LocalSubject:
    """An API that runs in a local container. A reverse proxy takes the port the tests call."""

    name: str
    container: ContainerSpec
    listen: Address
    service_port: int
    spec_file: str
    suites: dict[str, SuiteSource] = field(default_factory=dict)
    restcov_base_path: str | None = None
    toolchain: Toolchain = field(default_factory=MavenTestNg)
    reset_policy: ResetPolicy = field(default_factory=EveryTest)
    timeouts: Timeouts = field(default_factory=Timeouts)
    server_code: ServerCode | None = None
    case_origins: Callable[[], Origins] = RunIds
    redo_skipped: int = 0

    def spec_path(self, source: Path, copy: Path) -> Path:
        """The description sits in the source project.

        Returns:
            The path.
        """
        return source / self.spec_file

    def overlays(self, project: Path, suite: str) -> tuple[Overlay, ...]:
        """Only the suite's own files, since the tests already call the proxy's port.

        Returns:
            The overlays.
        """
        return SuiteCatalog.source(self, suite).overlays(project)

    def connect(self, env: dict[str, str], jacoco: JaCoCo | None = None) -> Connection:
        """Use a fresh container and the reverse proxy.

        Returns:
            The connection.

        Raises:
            ValueError: If a Maven JUnit suite would need the TestNG proxy listener.
        """
        lane = Lane.current()
        if lane.number and isinstance(self.toolchain, MavenJUnit):
            raise ValueError("Maven JUnit suites need LESSTESTS_LANE=0 because their proxy port is fixed")
        container, code = ServerAgent.attach(self, self.container, jacoco)
        listen = replace(self.listen, port=lane.port(self.listen.port))
        service = DockerService(container, lane.port(self.service_port), lane.name(f"lesstests-{self.name}"))
        proxy = RecordingProxy(listen, service.address, self.timeouts.request)
        settings = JvmSettings(env=dict(env))
        if lane.number:
            settings = settings.merged(
                JvmSettings(
                    properties={"lesstests.proxy.host": listen.host, "lesstests.proxy.port": str(listen.port)},
                    listeners=(MavenProject.LISTENER,),
                )
            )
        return Connection(service, proxy, settings, code)

    def meta(self) -> dict[str, Any]:
        """The image the container runs.

        Returns:
            The facts.
        """
        return {"image": self.container.image}


@dataclass(frozen=True, slots=True)
class LiveSubject:
    """A live HTTPS API. The tests reach it through an intercepting proxy that a TestNG listener switches on.

    The service can't be reset, so every test sees whatever the account holds at that moment.
    """

    name: str
    spec_file: str
    host: str
    listen: Address
    passthrough: frozenset[str]
    required_env: tuple[str, ...]
    suites: dict[str, SuiteSource] = field(default_factory=dict)
    restcov_base_path: str | None = None
    ca_folder: Path = field(default_factory=lambda: Path.home() / ".cache" / "lesstests" / "ca")
    toolchain: Toolchain = field(default_factory=MavenTestNg)
    reset_policy: ResetPolicy = field(default_factory=EveryTest)
    timeouts: Timeouts = field(default_factory=Timeouts)
    case_origins: Callable[[], Origins] = RunIds
    redo_skipped: int = 0

    TRUSTSTORE_PASSWORD = "lesstests"

    @property
    def server_code(self) -> ServerCode | None:
        """None, since the server isn't ours to measure."""
        return None

    def spec_path(self, source: Path, copy: Path) -> Path:
        """The description sits in the source project.

        Returns:
            The path.
        """
        return source / self.spec_file

    def overlays(self, project: Path, suite: str) -> tuple[Overlay, ...]:
        """The suite's files plus the listener that points RestAssured at the proxy.

        Returns:
            The overlays.
        """
        return (*SuiteCatalog.source(self, suite).overlays(project), MavenProject.support_overlay())

    def connect(self, env: dict[str, str], jacoco: JaCoCo | None = None) -> Connection:
        """Use the intercepting proxy and hand the JVM the proxy address, the truststore and the credentials.

        Returns:
            The connection.

        Raises:
            ValueError: If a credential the tests read is missing from `env`, or code coverage was asked for.
        """
        if jacoco is not None:
            raise ValueError(
                f"{self.name} is a live API whose server isn't ours to measure, so it has no code coverage"
            )
        missing = [name for name in self.required_env if not env.get(name)]
        if missing:
            raise ValueError(f"{self.name} needs {', '.join(missing)}. Pass them with --env-file")
        lane = Lane.current()
        listen = replace(self.listen, port=lane.port(self.listen.port))
        ca_folder = self.ca_folder.with_name(lane.name(self.ca_folder.name))
        authority = CertificateAuthority.load_or_create(ca_folder)
        truststore = authority.java_truststore(ca_folder / "truststore.p12", self.TRUSTSTORE_PASSWORD)
        proxy = InterceptingProxy(listen, authority, self.passthrough)
        settings = proxy.jvm_settings(truststore, self.TRUSTSTORE_PASSWORD).merged(JvmSettings(env=dict(env)))
        return Connection(RemoteService(self.host), proxy, settings)

    def meta(self) -> dict[str, Any]:
        """Say that the API is live, so nobody mistakes a recording for a reset run.

        Returns:
            The facts.
        """
        return {"image": "live API"}


@dataclass(frozen=True, slots=True)
class AddressVariables:
    """The environment variables a suite reads the server's address from, like Fineract's `BACKEND_HOST`."""

    protocol: str
    host: str
    port: str

    def env(self, address: Address) -> dict[str, str]:
        """Point the tests at an address over plain HTTP.

        Returns:
            The variables.
        """
        return {self.protocol: "http", self.host: address.host, self.port: str(address.port)}


@dataclass(frozen=True, slots=True)
class ServerSubject:
    """An API whose server keeps its data in Postgres, both in local containers, like Fineract.

    The tests read the server's address from environment variables, so they call the reverse proxy with their code
    unchanged. The build makes the API description, so it sits in the built copy.
    """

    name: str
    app: ContainerSpec
    database: PostgresSpec
    listen: Address
    service_port: int
    spec_file: str
    address: AddressVariables
    toolchain: Toolchain
    suites: dict[str, SuiteSource] = field(default_factory=dict)
    test_env: dict[str, str] = field(default_factory=dict)
    reset_policy: ResetPolicy = field(default_factory=EveryTest)
    timeouts: Timeouts = field(default_factory=Timeouts)
    restcov_base_path: str | None = None
    server_code: ServerCode | None = None
    case_origins: Callable[[], Origins] = RunIds
    redo_skipped: int = 0

    def spec_path(self, source: Path, copy: Path) -> Path:
        """The description sits in the built copy.

        Returns:
            The path.
        """
        return copy / self.spec_file

    def overlays(self, project: Path, suite: str) -> tuple[Overlay, ...]:
        """Only the suite's own files, since environment variables point the tests at the proxy.

        Returns:
            The overlays.
        """
        return SuiteCatalog.source(self, suite).overlays(project)

    def connect(self, env: dict[str, str], jacoco: JaCoCo | None = None) -> Connection:
        """Use both containers and the reverse proxy, and point the tests at the proxy.

        Returns:
            The connection.

        Raises:
            ValueError: If a lane above zero is set and `env` points the tests at another address.
        """
        app, code = ServerAgent.attach(self, self.app, jacoco)
        lane = Lane.current()
        listen = replace(self.listen, port=lane.port(self.listen.port))
        address = self.address.env(listen)

        # The secret env wins over the public one in the test JVM, so a stale port there would reach another lane.
        clash = sorted(key for key in address if lane.number and env.get(key, address[key]) != address[key])
        if clash:
            raise ValueError(f"LESSTESTS_LANE={lane.number} sets {', '.join(clash)}, so the env file must not")
        name = f"lesstests-{self.name}"
        service = DatabaseService(
            app, self.database, lane.port(self.service_port), lane.name(name), db_name=lane.name(f"{name}-db")
        )
        proxy = RecordingProxy(listen, service.address, self.timeouts.request)
        settings = JvmSettings(env=dict(env), public_env={**address, **self.test_env})
        return Connection(service, proxy, settings, code)

    def meta(self) -> dict[str, Any]:
        """Both images, since a rebuilt app image can keep its tag.

        Returns:
            The facts.
        """
        return {"image": self.app.image, "database_image": self.database.image}


PETSTORE = LocalSubject(
    name="petstore",
    container=ContainerSpec(
        image="petstore-local:f673af60-lf-20261005",
        port=8080,
        health_path="/v2/store/inventory",
        env={"SWAGGER_BASE_PATH": "/v2"},
    ),
    listen=Address("127.0.0.1", 8081),
    service_port=8082,
    spec_file="specification-petstore.json",
    suites={
        "single-agent": SuiteSource("generations.single_agent"),
        "multi-agent": SuiteSource("generations.multi_agent_chain"),
        "evomaster": SuiteSource("evomaster.petstore", toolchain=MavenJUnit()),
    },
    # The swagger libraries in WEB-INF/lib share `io.swagger`, so only the sample's own package counts.
    server_code=ServerCode("io.swagger.sample", ("/petstore/webapp/WEB-INF/classes",), port=8083),
)

VAMPI = LocalSubject(
    name="vampi",
    container=ContainerSpec(
        image="erev0s/vampi@sha256:0a5a224b6e14ae7da6a6ea265178ff71286ff903aec74adee98f660bb0e4ca12",
        port=5000,
        health_path="/",
        # VAmPI keeps its SQLite file on the container's disk, which a restart keeps. In tmpfs a restart wipes it,
        # and every test class of Besjes et al. fills the database again through `/createdb`.
        docker_args=("--tmpfs", "/vampi/database"),
    ),
    listen=Address("127.0.0.1", 5001),
    service_port=5002,
    spec_file="specification.json",
    suites={
        # Six files of the shipped folder use `Map` and `HashMap` without importing them.
        "single-agent": SuiteSource(
            "generations", "single_agent", (MissingImports(("java.util.HashMap", "java.util.Map")),)
        ),
        "multi-agent": SuiteSource("generations"),
        "evomaster": SuiteSource("evomaster.vampi", toolchain=MavenJUnit()),
    },
    # `/createdb` gives its seeded books random titles below 100, and two can be equal. Then it answers 500, the
    # `@BeforeClass` fails and TestNG skips the test. That hit 8 of 193 tests, so 3 redos leave next to none.
    redo_skipped=3,
)

RESTFUL_BOOKER = LocalSubject(
    name="restful-booker",
    # Docker Hub has no `mwinteringham/restful-booker`, the name in the compose file of Besjes et al.
    container=ContainerSpec(
        image="mwinteringham/restfulbooker@sha256:a87ae093264caf64cad2557256921cbdb1fec466d6356b5e140e3f060b904f04",
        port=3001,
        # `/ping` answers 201, and the health check waits for a 200.
        health_path="/booking",
    ),
    listen=Address("127.0.0.1", 3001),
    service_port=3002,
    spec_file="specification.json",
    suites={
        # The shipped classes are `AuthTest`, `PingTest` and twice `BookingTest`. Besjes et al. report them as
        # `Auth`, `Ping`, `Booking` and `Bookingid`, the names of their files.
        "single-agent": SuiteSource("generations", "single-agent", (ClassNameFromFile(),)),
        "multi-agent": SuiteSource("generations"),
        "evomaster": SuiteSource("evomaster.restfulbooker", toolchain=MavenJUnit()),
    },
)

GOOGLE_DRIVE = LiveSubject(
    name="google-drive",
    spec_file="openapi.json",
    host="www.googleapis.com",
    listen=Address("127.0.0.1", 8089),
    passthrough=frozenset({"oauth2.googleapis.com"}),
    required_env=("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REFRESH_TOKEN"),
    suites={
        "single-agent": SuiteSource("generations", "single-agent/fixed-tests"),
        "multi-agent": SuiteSource("generations"),
    },
    # The description's only server is `https://storage.googleapis.com/`, but the multi agent tests call
    # `https://www.googleapis.com/drive/v3`, so RESTCov has to strip that prefix too.
    restcov_base_path="/drive/v3",
)

FINERACT_DATABASE = PostgresSpec("postgres:18.3", ("fineract_tenants", "fineract_default"))
FINERACT_TENANTS, FINERACT_DEFAULT_TENANT = FINERACT_DATABASE.databases
FINERACT_JVM_FLAGS = " ".join(
    [
        "-Xmx2G",
        "--add-exports=java.naming/com.sun.jndi.ldap=ALL-UNNAMED",
        *(
            f"--add-opens={module}=ALL-UNNAMED"
            for module in (
                "java.base/java.lang",
                "java.base/java.lang.invoke",
                "java.base/java.io",
                "java.base/java.security",
                "java.base/java.util",
                "java.management/javax.management",
                "java.naming/javax.naming",
            )
        ),
    ]
)

FINERACT = ServerSubject(
    name="fineract",
    app=ContainerSpec(
        image="fineract-local:feb1ba4",
        port=8080,
        health_path="/fineract-provider/actuator/health",
        # The settings of `config/docker/env/fineract*.env` and `docker-compose-postgresql-test.yml` in Fineract,
        # without TLS, LocalStack, the OAuth2 mock and the debug agent.
        env={
            "FINERACT_NODE_ID": "1",
            "FINERACT_SERVER_PORT": "8080",
            "FINERACT_SERVER_SSL_ENABLED": "false",
            "FINERACT_HIKARI_DRIVER_SOURCE_CLASS_NAME": "org.postgresql.Driver",
            "FINERACT_HIKARI_JDBC_URL": f"jdbc:postgresql://{PostgresSpec.HOST}:5432/{FINERACT_TENANTS}",
            "FINERACT_HIKARI_USERNAME": FINERACT_DATABASE.user,
            "FINERACT_HIKARI_PASSWORD": FINERACT_DATABASE.password,
            "FINERACT_DEFAULT_TENANTDB_HOSTNAME": PostgresSpec.HOST,
            "FINERACT_DEFAULT_TENANTDB_PORT": "5432",
            "FINERACT_DEFAULT_TENANTDB_UID": FINERACT_DATABASE.user,
            "FINERACT_DEFAULT_TENANTDB_PWD": FINERACT_DATABASE.password,
            "FINERACT_DEFAULT_TENANTDB_CONN_PARAMS": "",
            "FINERACT_DEFAULT_TENANTDB_TIMEZONE": "Asia/Kolkata",
            "FINERACT_DEFAULT_TENANTDB_IDENTIFIER": "default",
            "FINERACT_DEFAULT_TENANTDB_NAME": FINERACT_DEFAULT_TENANT,
            "FINERACT_DEFAULT_TENANTDB_DESCRIPTION": "Default Demo Tenant",
            "FINERACT_DEFAULT_MASTER_PASSWORD": "fineract",
            "FINERACT_MANAGEMENT_ENDPOINT_WEB_EXPOSURE_INCLUDE": "health,info",
            "FINERACT_REMOTE_JOB_MESSAGE_HANDLER_SPRING_EVENTS_ENABLED": "true",
            "FINERACT_INSECURE_HTTP_CLIENT": "true",
            "FINERACT_CONTENT_FILESYSTEM_ROOT_FOLDER": "/tmp",
            "FINERACT_EXTERNAL_EVENTS_ENABLED": "true",
            "EXECUTE_STANDING_INSTRUCTIONS_PARTITION_SIZE": "1",
            "EXECUTE_STANDING_INSTRUCTIONS_CHUNK_SIZE": "2",
            "SPRING_PROFILES_ACTIVE": "test,diagnostics",
            "JAVA_TOOL_OPTIONS": FINERACT_JVM_FLAGS,
        },
        # Some tests start a WireMock server in the test JVM and let Fineract call it.
        docker_args=("--add-host=host.docker.internal:host-gateway",),
    ),
    database=FINERACT_DATABASE,
    listen=Address("127.0.0.1", 8091),
    service_port=8092,
    spec_file="fineract-provider/build/resources/main/static/fineract.json",
    address=AddressVariables("BACKEND_PROTOCOL", "BACKEND_HOST", "BACKEND_PORT"),
    toolchain=GradleJUnit(":integration-tests", {"VERSIONING_DISABLE": "true"}),
    suites={"integration-tests": SuiteSource("org.apache.fineract.integrationtests")},
    test_env={"FINERACT_TEST_EXTERNAL_HOST": "host.docker.internal"},
    reset_policy=EveryClass(),
    timeouts=Timeouts(test=1800.0, suite=12 * 3600.0, request=600.0),
    # The most frequent jobs run every minute, 10 minutes and 15 minutes, so 16 minutes alone sees each of them.
    server_code=ServerCode(
        "org.apache.fineract", ("/app/classes", "/app/libs/fineract-*.jar"), port=8093, idle_seconds=16 * 60.0
    ),
    case_origins=FineractOrigins,
)

SUBJECTS: dict[str, Subject] = {
    subject.name: subject for subject in (PETSTORE, VAMPI, RESTFUL_BOOKER, GOOGLE_DRIVE, FINERACT)
}
