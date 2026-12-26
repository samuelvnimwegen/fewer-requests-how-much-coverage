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

    def opened(self) -> dict[str, str]:
        """Hash all files but the test classes. A test class that another class names counts as well.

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
        return {
            self.PREFIX + name: digest
            for name, digest in found.items()
            if not name.endswith(".class") or self._family(name).encode() not in tests - used
        }
