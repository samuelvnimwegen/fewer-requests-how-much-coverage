"""Hash the compiled classes and resources of JVM tests the way the listener does."""

import hashlib
import os
import re
from pathlib import Path


class JvmFiles:
    """The files of one test class folder, as SuiteFiles in SuiteMark.java sees them."""

    PREFIX = "jvm/"
    _test = re.compile(
        rb"Lorg/(junit/(Test|jupiter/(api/(Test|RepeatedTest|TestFactory|TestTemplate|Nested)"
        rb"|params/ParameterizedTest))|testng/annotations/Test);"
    )
    _name = re.compile(rb"[\w/.$\x80-\xff]+")
    _builds = ("pom.xml", "build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts")
    _settings = re.compile(
        r"(.*/)?(pom\.xml|(?!lesstests)[^/]*\.gradle(\.kts)?|gradle(-wrapper)?\.properties|[^/]*\.versions\.toml"
        r"|(buildSrc|build-logic|\.mvn)/.*)"
    )
    _skipped = re.compile(r"\.(?!mvn$).*|node_modules")

    def __init__(self, root: Path) -> None:
        """Start from the folder with the compiled test classes."""
        self.root = root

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
        if classes.name != "classes":
            return [self.root]
        roots = [folder / self.root.name for folder in sorted(classes.iterdir())]
        return [folder for folder in [*roots, classes.with_name("resources") / self.root.name] if folder.is_dir()]

    @classmethod
    def _module(cls, folder: Path) -> bool:
        return any((folder / name).is_file() for name in cls._builds)

    def _project(self) -> Path:
        """Find the outermost folder with a build file, but stay inside the repository.

        Returns:
            That folder, or the folder with the test classes without a build file.
        """
        top = self.root
        for place in (self.root, *self.root.parents):
            if self._module(place):
                top = place
            if (place / ".git").exists():
                break
        return top

    def settings(self) -> dict[str, str]:
        """Hash every build file of the project. A parent or another module can set a version or a property.

        Returns:
            The hash of each file.
        """
        top, found = self._project(), dict[str, str]()
        for place, folders, names in os.walk(top):
            output = {"target", "build", "out"} if self._module(Path(place)) else set[str]()
            folders[:] = [
                name
                for name in folders
                if not self._skipped.fullmatch(name) and (name not in output or self._module(Path(place, name)))
            ]
            for path in (Path(place, name) for name in names):
                name = path.relative_to(top).as_posix()
                if self._settings.fullmatch(name) and path.is_file():
                    found[f"{self.PREFIX}build file {name}"] = hashlib.sha256(path.read_bytes()).hexdigest()
        return found

    def opened(self) -> dict[str, str]:
        """Hash the build files and all test files but the test classes that no other class names.

        Returns:
            The hash of each file.
        """
        found: dict[str, str] = {}
        classes: dict[str, bytes] = {}
        for root in self._roots():
            for folder, _, names in os.walk(root, followlinks=True):
                for path in (Path(folder, name) for name in names):
                    data, name = path.read_bytes(), path.relative_to(root).as_posix()
                    digest = hashlib.sha256(data).hexdigest()
                    found[name] = (
                        hashlib.sha256((found[name] + digest).encode()).hexdigest() if name in found else digest
                    )
                    if name.endswith(".class"):
                        classes[name] = classes.get(name, b"") + data
        tests = {self._family(name).encode() for name, data in classes.items() if self._test.search(data)}
        used = set[bytes]()
        for name, data in classes.items():
            # A suite only lists its test classes.
            if b"/Suite;" in data:
                continue
            for word in {match.replace(b".", b"/") for match in self._name.findall(data)}:
                # The length of a name or an L can stand right before it.
                others = {re.sub(rb"\$[^/]*$", b"", word[i:]) for i in range(min(3, len(word)))}
                used |= (others & tests) - {self._family(name).encode()}
        return self.settings() | {
            self.PREFIX + name: digest
            for name, digest in found.items()
            if not name.endswith(".class") or self._family(name).encode() not in tests - used
        }
