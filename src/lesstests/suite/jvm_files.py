"""Hash the compiled classes and resources of JVM tests the way the listener does."""

import hashlib
import os
import re
import zipfile
from collections.abc import Iterable, Iterator
from pathlib import Path


class JvmFiles:
    """The files of the tests in one module, as SuiteFiles in SuiteMark.java sees them."""

    PREFIX = "jvm/"
    _test = re.compile(
        rb"Lorg/(junit/(Test|jupiter/(api/(Test|RepeatedTest|TestFactory|TestTemplate|Nested)"
        rb"|params/ParameterizedTest))|testng/annotations/Test);"
    )
    _name = re.compile(rb"[\w/.$\x80-\xff]+")
    _library = re.compile(rb"org/(junit|testng)/|io/restassured/")
    _test_jar = re.compile(r"-(tests?|test-fixtures)\.jar$")
    # Each build writes a new date to these files of a jar.
    _dated = re.compile(r"META-INF/(MANIFEST\.MF|maven/.*)")
    _builds = ("pom.xml", "build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts")

    _settings = re.compile(
        r"(.*/)?(pom\.xml|(?!lesstests)[^/]*\.gradle(\.kts)?|(gradle(-wrapper)?|versions)\.properties"
        r"|[^/]*(\.versions\.toml|\.lockfile)|gradle/verification-metadata\.xml|(buildSrc|build-logic|\.mvn)/.*)"
    )
    _skipped = re.compile(r"\.(?!mvn$).*|node_modules")
    _output = frozenset({"target", "build", "out"})
    _packages = frozenset({"node_modules", ".m2", ".gradle", ".git", ".idea"})
    _script = re.compile(r"pom\.xml|.*\.gradle(\.kts)?")
    _place = re.compile(
        r"\$(rootDir|projectDir|\{(rootDir|projectDir|(project\.)?basedir|(rootProject|project)\.(rootDir|projectDir)"
        r"|maven\.multiModuleProjectDirectory|session\.executionRootDirectory)\})/"
    )
    _named = re.compile(r"""(?<=[>"'])[^<>"'$*?|:\\\0]{1,500}(?=[<"'])""")

    # A build or a compiler reads the sources. The rest comes from an editor or the system.
    _no_data = re.compile(r".*(\.(java|kt|groovy)|~)|\.DS_Store|Thumbs\.db")

    def __init__(self, project: Path, label: str) -> None:
        """Start from the folder with the compiled test classes, named from the project folder."""
        self.project, self.root = project, project / label
        self.prefix = f"{self.PREFIX}{label}//"

    @classmethod
    def _module(cls, folder: Path) -> bool:
        return any((folder / name).is_file() for name in cls._builds)

    @classmethod
    def modules(cls, opened: Iterable[str], folder: Path) -> list["JvmFiles"]:
        """Find the modules of a plan from any folder of the project.

        Returns:
            One object for each folder with compiled tests that the plan holds.
        """
        top = folder
        for place in (folder, *folder.parents):
            if cls._module(place):
                top = place
            if (place / ".git").exists():
                break
        labels = {name.removeprefix(cls.PREFIX).partition("//")[0] for name in opened if name.startswith(cls.PREFIX)}
        return [cls(top, label) for label in sorted(labels)]

    @classmethod
    def stopped_early(cls, project: Path, code: int) -> str:
        """Warn that a red build can leave out later modules. The marks cannot show what never ran.

        Returns:
            The warning, or an empty text for a project with one module.
        """
        found = {name: project / name for name in (*cls._builds, "build.sbt") if (project / name).is_file()}
        text = "".join(
            path.read_text("utf-8", errors="replace")
            for name, path in found.items()
            if name.startswith(("pom", "settings"))
        )
        text = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
        if not code or (found and not re.search(r"<module>|^\s*include\b", text, re.MULTILINE)):
            return ""
        return (
            f"Warning: The build exited with {code}. With several modules, later ones may not have run. "
            "To run them all, record again with -Dmaven.test.failure.ignore=true (Maven) or --continue (Gradle), "
            "unless this run had it."
        )

    def find(self, name: str) -> Path | None:
        """Find a compiled test class or a resource.

        Returns:
            The file in this module, if any.
        """
        return next((path for root in self._roots() if (path := root / name).is_file()), None)

    @staticmethod
    def _family(name: str) -> str:
        """Join the classes that one Java file gives, such as a nested class or a record.

        Returns:
            The path of the outer class without its suffix.
        """
        return re.sub(r"(\$[^/]*)?\.class$", "", name)

    @classmethod
    def source(cls, path: Path) -> str | None:
        """Hash a test class with its nested classes.

        Returns:
            The hash, or None without the class file.
        """
        if not path.is_file():
            return None
        family = cls._family(path.name)
        found = {
            file.name: hashlib.sha256(file.read_bytes()).hexdigest()
            for file in sorted(path.parent.glob("*.class"))
            if cls._family(file.name) == family
        }
        if len(found) == 1:
            return found[path.name]
        return hashlib.sha256("".join(f"{name}\0{digest}" for name, digest in found.items()).encode()).hexdigest()

    def _roots(self) -> list[Path]:
        """Gradle writes each language and the resources to a folder of their own.

        Returns:
            The folders of this test set.
        """
        classes = self.root.parent.parent
        if classes.name != "classes" or not classes.is_dir():
            return [self.root]
        roots = [folder / self.root.name for folder in sorted(classes.iterdir())]
        return [folder for folder in [*roots, classes.with_name("resources") / self.root.name] if folder.is_dir()]

    @classmethod
    def _files(cls, path: Path) -> Iterator[tuple[str, bytes]]:
        """Read a folder or a jar.

        Yields:
            The name and the content of each file.
        """
        if path.is_file():
            with zipfile.ZipFile(path) as jar:
                yield from ((name, jar.read(name)) for name in jar.namelist() if not name.endswith("/"))
        for folder, _, names in os.walk(path, followlinks=True):
            yield from (
                (file.relative_to(path).as_posix(), file.read_bytes()) for file in map(Path(folder).joinpath, names)
            )

    @classmethod
    def reasons(cls, names: Iterable[str], run: str) -> Iterator[str]:
        """Say which file brings back the tests of each module.

        Yields:
            One line for a module and one with advice for a file that the build itself writes.
        """
        folders = dict[str, list[str]]()
        for name in names:
            folder, _, file = name.removeprefix(cls.PREFIX).partition("//")
            folders.setdefault(folder, []).append(file)
        for folder, (file, *more) in folders.items():
            others = f" and {len(more)} other{'s' * (len(more) > 1)}" if more else ""
            reason = f"{file.replace('//', '/')}{others} changed" if file else "the plan does not hold this folder"
            yield f"All tests in {folder or 'the test folder'} {run}, since {reason}."
            if any(module.written(file) for module in cls.modules([cls.PREFIX + folder], Path.cwd())):
                yield (
                    f"The build itself writes {file}. If it changes in every build, for example by the build time, "
                    "no test can stay out. Give it a fixed value in test builds and record again."
                )

    def written(self, name: str) -> bool:
        """Tell a resource that the build made or filtered from one that it only copied.

        Returns:
            True if no resource folder of the module holds the same file.
        """
        copy = self.find(name)
        if not copy or copy.suffix == ".class":
            return False
        module = next((folder for folder in copy.parents if self._module(folder)), copy.parent)
        same = (
            path.is_file() and path.read_bytes() == copy.read_bytes() for path in module.glob(f"src/*/resources/{name}")
        )
        return not any(same)

    def edited(self, recorded: dict[str, str]) -> set[str]:
        """Compare this module with the plan. The daily run also checks jars outside the project.

        Returns:
            The files that differ now.
        """
        before = {name: digest for name, digest in recorded.items() if name.startswith(self.prefix)}
        parts = {name.removeprefix(self.prefix).rpartition("//")[0] for name in before} - {""}
        outside = {part for part in parts if "/" not in part and not (self.project / part).exists()}
        before = {n: d for n, d in before.items() if n.removeprefix(self.prefix).rpartition("//")[0] not in outside}
        return {name for name, _ in before.items() ^ self.opened(sorted(parts - outside)).items()}

    def settings(self) -> dict[str, str]:
        """Hash every build file of the project. A parent or another module can set a version or a property.

        Returns:
            The hash of each file.
        """
        found = dict[str, str]()
        named, home = set[str](), self._home()
        for place, folders, names in os.walk(self.project):
            output = self._output if self._module(Path(place)) else frozenset[str]()
            folders[:] = [
                name
                for name in folders
                if not self._skipped.fullmatch(name) and (name not in output or self._module(Path(place, name)))
            ]
            for path in (Path(place, name) for name in names):
                name = path.relative_to(self.project).as_posix()
                if self._settings.fullmatch(name) and path.is_file():
                    data = path.read_bytes()
                    found[f"build file {name}"] = hashlib.sha256(data).hexdigest()
                    if self._script.fullmatch(path.name):
                        text = self._place.sub("", data.decode(errors="replace"))
                        words = {os.path.normpath(match.strip()) for match in self._named.findall(text)}

                        # A parent can name a file that each module has in its own folder.
                        for folder in {path.parent, self.project, home}:
                            inside = {entry.casefold() for entry in os.listdir(folder)} | {"", ".", ".."}
                            named |= {
                                os.path.normpath(folder / word)
                                for word in words
                                if word.partition("/")[0].casefold() in inside
                            }
        for path in map(Path, named):
            if self._counts(path):
                name = path.relative_to(self.project).as_posix()
                found[f"build file {name}"] = hashlib.sha256(path.read_bytes()).hexdigest()
        return found

    def _counts(self, path: Path) -> bool:
        """Tell a file of the project from an output, a package or a file elsewhere.

        Returns:
            True if a build file that names this path makes it count.
        """
        # Path.is_file raises for a name that is too long.
        if not path.is_relative_to(self.project) or not os.path.isfile(path):  # noqa: PTH113
            return False
        folders = [self.project / part for part in path.relative_to(self.project).parents if part.name]
        return not any(
            folder.name in self._packages or (folder.name in self._output and not self._module(folder))
            for folder in folders
        )

    def _home(self) -> Path:
        """Find the folder of the module. In Gradle it may have no build file.

        Returns:
            The nearest folder with test sources, or the project.
        """
        folders = (folder for folder in (self.root, *self.root.parents) if folder.is_relative_to(self.project))
        return next((folder for folder in folders if (folder / "src/test").is_dir()), self.project)

    def _data(self) -> dict[str, str]:
        """Hash the files next to the test sources. No build copies them, but a test can read them by path.

        Returns:
            The hash of each file that is no source.
        """
        home = self._home()
        return {
            path.relative_to(home).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for language in ("java", "kotlin", "groovy")
            for folder, _, names in os.walk(home / "src/test" / language, followlinks=True)
            for path in map(Path(folder).joinpath, names)
            if not self._no_data.fullmatch(path.name) and path.is_file()
        }

    def opened(self, others: Iterable[str] = ()) -> dict[str, str]:
        """Hash all files but the test classes. A test class that another class names counts as well.

        Returns:
            The hash of each file, also of those that this module uses from the other folders and jars.
        """
        found: dict[str, str] = {}
        classes: dict[str, bytes] = {}
        resources: dict[str, bytes] = {}
        places = [("", root) for root in self._roots()] + [(f"{name}//", self.project / name) for name in others]
        for prefix, place in places:
            files = {
                prefix + name: data
                for name, data in self._files(place)
                if not prefix or not self._dated.fullmatch(name)
            }
            texts = {name: data for name, data in files.items() if name.endswith(".class")}
            last = place.name
            tests = self._test_jar.search(last) if last.endswith(".jar") else "test" in last.lower()
            if prefix and not tests and not any(map(self._library.search, texts.values())):
                continue
            for name, data in files.items():
                digest = hashlib.sha256(data).hexdigest()
                found[name] = hashlib.sha256((found[name] + digest).encode()).hexdigest() if name in found else digest
            for name, data in texts.items():
                classes[name] = classes.get(name, b"") + data
            for name, data in files.items():
                # A testng.xml only lists its test classes.
                if name not in texts and len(data) < 1 << 20 and b"<suite" not in data:
                    resources[name] = resources.get(name, b"") + data
        found |= self.settings() | self._data()
        tests = {self._family(name) for name, data in classes.items() if self._test.search(data)}
        names = {test.rpartition("//")[2].encode() for test in tests}
        used = set[bytes]()
        # A service file or spring.factories can name a class inside a test class.
        for name, data in (resources | classes).items():
            # A suite only lists its test classes.
            if b"/Suite;" in data:
                continue
            for word in {match.replace(b".", b"/") for match in self._name.findall(data)}:
                # The length of a name or an L can stand right before it.
                words = {re.sub(rb"\$[^/]*$", b"", word[i:]) for i in range(min(3, len(word)))}
                used |= (words & names) - {self._family(name).rpartition("//")[2].encode()}
        return {self.prefix: hashlib.sha256(b"").hexdigest()} | {
            self.prefix + name: digest
            for name, digest in found.items()
            if not name.endswith(".class")
            or (test := self._family(name)) not in tests
            or test.rpartition("//")[2].encode() in used
        }
