"""A pytest plugin that writes when every test started and ended, and how it ended.

Use `-p lesstests.suite.plugin` after installing the wheel. Without lesstests, add this folder to
`PYTHONPATH` and use `-p lesstests_marks`. Use `--lesstests-marks marks.jsonl` for the proxy
or `--lesstests-in-process suite.jsonl` for calls that stay in Python.
"""

import ast
import configparser
import contextlib
import hashlib
import json
import os
import re
import stat
import sys
import time
import warnings
from collections.abc import Iterator
from dataclasses import dataclass, field
from importlib import import_module
from pathlib import Path
from typing import Any, TextIO

OPTION = "--lesstests-marks"
DIRECT = "--lesstests-in-process"
CLIENTS = ".lesstests_inprocess" if __package__ else "lesstests_inprocess"
DAILY = "--lesstests-daily"


def valid_id(test: object) -> bool:
    """Check that the test can occupy one line in a saved list.

    Returns:
        True for a nonblank string without a line break.
    """
    return isinstance(test, str) and bool(test.strip()) and test.splitlines() == [test]


def coding(value: str | None) -> str:
    """Classify a content coding without copying arbitrary header values.

    Returns:
        A fixed label or an empty string for identity.
    """
    label = value.strip().lower() if isinstance(value, str) else ""
    if not label or label == "identity":
        return ""
    if "," in label:
        return "stacked"
    return label if label in {"br", "gzip", "deflate", "zstd"} else "other"


def private_file(path: Path, *, append: bool = False) -> TextIO:
    """Open a private log even when only the standalone plugin is installed.

    Returns:
        A line buffered stream for this process.
    """
    flags = os.O_WRONLY | os.O_CREAT | (os.O_APPEND if append else os.O_TRUNC)
    stream = os.fdopen(os.open(path, flags, 0o600), "a" if append else "w", buffering=1, encoding="utf-8")
    if hasattr(os, "fchmod") and stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
        with contextlib.suppress(PermissionError):
            os.fchmod(stream.fileno(), 0o600)
    return stream


class HelperImports:
    """Find the project files that only tests import, for tests that live beside application code."""

    _loaders = frozenset({"import_module", "__import__", "importorskip", "pytest_plugins"})
    # Frameworks and servers name modules in text, such as "shop.urls" or "main:app".
    _named = rb"""["']([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+|[A-Za-z_][\w.]*(?=:\w))(?::\w+)?["']"""
    _opaque = frozenset({"spec_from_file_location", "run_path", "run_module", "exec_module", "load_module"})
    _text = re.compile(
        rb'''"""(?:[^"\\]|\\.|"(?!""))*"""|\'\'\'(?:[^'\\]|\\.|'(?!\'\'))*\'\'\''''
        rb"""|"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|\#[^\n]*""",
        re.DOTALL,
    )
    _statement = re.compile(rb"(?:\bfrom\b([^\n;()]*?))?\bimport\b[ \t]*(\([^)]*\)|[^\n;]*)")
    _alias = re.compile(rb"([\w.]+|\*)(?:\s+as\s+\w+)?")
    # Python 2, a template or old line ends need the parser. One pattern with a choice is far slower.
    _unusual = tuple(
        map(re.compile, (rb"print\s+[^\s(=.,)\]:]", rb"except\s[^\n:(]*,", rb"\{\{", rb"\{%", rb"\r(?!\n)"))
    )

    _makers = ("Flask", "FastAPI", "Starlette", "Litestar", "Sanic", "Quart", "Bottle")
    _makers += ("web.Application", "falcon.App", "falcon.asgi.App", "falcon.API")
    _frameworks = frozenset({"flask", "apiflask", "fastapi", "starlette", "litestar", "sanic", "quart", "bottle"})
    _frameworks |= {"aiohttp", "falcon"}
    # Tests can build a stand in for another service with the same calls. Missing a change of it hides a failure.
    _stand_in = re.compile(r"test|mock|fake|stub|fixture|dummy|helper|support")
    # Python 3.10 has no tomllib, and all versions have to give the same hash.
    _scripts = re.compile(r"^\[(?:project|tool\.poetry)\.scripts\][^\n]*((?:\n(?!\s*\[)[^\n]*)*)", re.MULTILINE)
    _start = re.compile(r"([A-Za-z_][\w./]*?)(?:\.py\b|:[A-Za-z_])")
    # Only what follows these words starts. An image, a volume or a copied file is no application.
    _commands = {
        "Procfile": re.compile(r"^[\w-]+:([^\n]*)", re.MULTILINE),
        "Dockerfile*": re.compile(r"^[ \t]*(?:CMD|ENTRYPOINT)\b([^\n]*)", re.MULTILINE | re.IGNORECASE),
        "*compose*.y*ml": re.compile(
            r"^([ \t]*)(?:command|entrypoint)[ \t]*:([^\n]*(?:\n\1(?:[ \t]+\S|-[ \t])[^\n]*|\n[ \t]*(?=\n))*)",
            re.MULTILINE,
        ),
    }
    # Other programs also take words such as seed:data.
    _python = re.compile(r"\b(?:python[\d.]*|uvicorn|gunicorn|hypercorn|daphne|granian|waitress|flask|fastapi|uwsgi)\b")

    def __init__(self, root: Path, tests: set[Path], patterns: list[str]) -> None:
        """Index the Python files and tell helpers from application code."""
        self.root, self.names, self.words = root, dict[str, set[Path]](), {""}
        self.files, self.known = set[Path](), dict[tuple[Path, bool], tuple[set[Path], bool]]()
        for folder, folders, files in os.walk(root):
            venv, skip = "pyvenv.cfg" in files, {"node_modules", "site-packages", "__pycache__"}
            folders[:] = [f for f in folders if not venv and f[0] != "." and f not in skip]
            self.files.update(p for n in files if n[-3:] == ".py" and not venv and (p := Path(folder, n)).is_file())
        # Tuples of names are looked up far faster than paths.
        self.modules, self.folders = dict[tuple[str, ...], set[Path]](), dict[tuple[str, ...], set[Path]]()
        self.parts = {path: self._module(path) for path in self.files}
        self.wanted = dict[Path, tuple[list[tuple[list[str], int]], bool]]()
        self.found = dict[tuple[Path, tuple[str, ...], int, bool], set[Path]]()
        self.broken = dict[Path, bool]()
        self.inits = dict[tuple[str, ...], set[Path]]()
        for path, parts in self.parts.items():
            self.names.setdefault(parts[-1], set()).add(path)
            self.words.update(parts)
            self.modules.setdefault(parts, set()).add(path)
            self.folders.setdefault(parts[:-1], set()).add(path)
            if path.name == "__init__.py":
                self.modules.setdefault((*parts, "__init__"), set()).add(path)
                self.folders.setdefault(parts, set()).add(path)
        names = [*patterns, "conftest.py", "test_*.py", "*_test.py", "*_tests.py", "tests.py"]
        self.tests = {p for p in self.files if p in tests or any(p.match(n) for n in names)}
        self.tests.update(p for p in self.files if {"test", "tests"} & set(p.relative_to(root).parts[:-1]))
        reached = self._follow(self.tests, self.files)
        # Only a file that names a reached module, or any neighbour in its package, needs parsing.
        words = [rb"\b" + re.escape(self._module(p)[-1].encode()) + rb"\b" for p in reached] + [rb"from\s+\."]
        named = re.compile(b"|".join(sorted(set(words))))
        users = {p for p in self.files - reached if named.search(p.read_bytes())}
        self.helpers = reached - (self._follow(users, reached - self.tests, code=True) - self.tests)
        outside = self.helpers - self.tests
        self.helpers -= self._follow(self._applications(outside), outside, code=True)

    def _applications(self, helpers: set[Path]) -> set[Path]:
        """Find the application in a project where only the tests import it and a server starts it by name.

        Returns:
            The files that make an application or that a start file names, without a possible stand in for a service.
        """
        beside, started = {p.parent for p in self.tests} - {self.root}, self._started()
        own = {p for p in helpers if beside.isdisjoint(p.parents)}
        own -= {p for p in own if self._stand_in.search(p.relative_to(self.root).as_posix().lower())}
        return {p for p in own if p in started or self._makes(p)}

    def _makes(self, path: Path) -> bool:
        source = path.read_bytes()
        if not any(name.encode() in source for name in self._makers):
            return False
        with contextlib.suppress(SyntaxError, ValueError, RecursionError):
            nodes = list(ast.walk(ast.parse(source)))
            origins = self._origins(path, nodes)
            for node in nodes:
                if isinstance(node, ast.ClassDef):
                    built = any(self._is_maker(base, origins) for base in node.bases)
                    own = node.name in origins or node.name in self._makers
                    origins[node.name] = "flask" if built and not own else ""
            return any(isinstance(node, ast.Call) and self._is_maker(node.func, origins) for node in nodes)
        return False

    def _origins(self, path: Path, nodes: list[ast.AST]) -> dict[str, str]:
        """Read which package each name in a file comes from.

        Returns:
            The package per name. It is empty for a name from this project and for one that the file binds itself.
        """
        origins = dict[str, str]()
        for node in nodes:
            if isinstance(node, ast.Import):
                found = [(alias.asname or alias.name.partition(".")[0], alias.name) for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                found = [(alias.asname or alias.name, "." * node.level + (node.module or "")) for alias in node.names]
            else:
                continue
            for name, module in found:
                package = module.partition(".")[0]
                if self._find(path, (module, package), 0, code=False):
                    package = ""
                origins[name] = package if origins.get(name, package) == package else ""
        for node in nodes:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                origins[node.name] = ""
            elif isinstance(node, ast.arg):
                origins[node.arg] = ""
            elif isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
                origins[node.id] = ""
        return origins

    def _is_maker(self, called: ast.expr, origins: dict[str, str]) -> bool:
        # A class with another name, such as Payments(Flask), can stand in for a service, so it counts as a helper.
        name = ast.unparse(called)
        return name.endswith(self._makers) and origins.get(name.partition(".")[0]) in self._frameworks

    def _started(self) -> set[Path]:
        starts = list[str]()
        for pattern, command in self._commands.items():
            for path in self.root.glob(pattern):
                if path.is_file() and not self._stand_in.search(path.name.lower()):
                    text = re.sub(r"(?m)^[ \t]*#[^\n]*\n?|[ \t]#[^\n]*", "", path.read_text("utf-8", "replace"))
                    text = re.sub(r"\\[ \t]*\n", " ", text)
                    found = [match[match.lastindex or 0] for match in command.finditer(text)]
                    # A Dockerfile can name the program in ENTRYPOINT and the file in CMD.
                    found = [" ".join(found)] if pattern == "Dockerfile*" else found
                    starts += [start for start in found if self._python.search(start)]
        if (config := self.root / "pyproject.toml").is_file():
            starts += self._scripts.findall(config.read_text("utf-8", "replace"))
        names = {name.replace("/", ".") for start in starts for name in self._start.findall(start)}
        return set[Path]().union(*(self._find(self.root / "Procfile", (name,), 0, code=True) for name in names))

    def of(self, inputs: set[Path]) -> set[Path]:
        """List what these files import, without application code.

        Returns:
            The helpers and other test files.

        Raises:
            ValueError: If an import cannot be known without running the code.
        """
        found = self.named_by(inputs)
        if any(self._imports(path, code=False)[1] or self._broken(path) for path in found):
            raise ValueError("Expected imports with fixed names.")
        return found - inputs

    def _broken(self, path: Path) -> bool:
        # The scan does not see a syntax error. Few files need this check.
        if path not in self.broken:
            self.broken[path] = True
            with contextlib.suppress(SyntaxError, ValueError, RecursionError):
                ast.parse(path.read_bytes())
                self.broken[path] = False
        return self.broken[path]

    def named_by(self, inputs: set[Path]) -> set[Path]:
        """Follow the imports that the code itself names.

        Returns:
            The files given, their helpers and other test files.
        """
        packages = {init for path in inputs for init in self._packages(path)}
        return self._follow(inputs | (packages & self.helpers), self.helpers)

    @staticmethod
    def _module(path: Path) -> tuple[str, ...]:
        return path.parent.parts if path.name == "__init__.py" else (*path.parent.parts, path.stem)

    def _packages(self, path: Path) -> set[Path]:
        return self._outer(path.parent.parts)

    def _outer(self, folder: tuple[str, ...]) -> set[Path]:
        if folder not in self.inits:
            found = self.modules.get((*folder, "__init__"), set())
            self.inits[folder] = found | self._outer(folder[:-1]) if found else found
        return self.inits[folder]

    def _follow(self, start: set[Path], within: set[Path], *, code: bool = False) -> set[Path]:
        found, pending = set[Path](), set(start)
        while pending:
            found.add(path := pending.pop())
            pending |= (self._imports(path, code=code)[0] & within) - found
        return found

    def _find(self, path: Path, names: tuple[str, ...], level: int, *, code: bool) -> set[Path]:
        key = path.parent, names, level, code
        if key not in self.found:
            self.found[key] = self._search(path.parent.parts, names, level, code=code)
        return self.found[key]

    def _search(self, folder: tuple[str, ...], names: tuple[str, ...], level: int, *, code: bool) -> set[Path]:
        found, first = set[Path](), names[0].partition(".")[0]
        if not level and first not in self.words:
            return found
        bases = [folder[:i] for i in range(len(folder), len(self.root.parts) - 1, -1)]
        for parts in (tuple(p for p in name.split(".") if p) for name in names):
            places = [base + parts for base in (bases[level - 1 : level] if level else bases)]
            hits = set[Path]().union(*(self.modules.get(place, ()) for place in places))
            if not parts:
                hits = {p for p in hits if p.name == "__init__.py"}
            if parts[-1:] == ("*",) and not code:
                hits.update(*(self.folders.get(place[:-1], ()) for place in places))
            # An unclear name in application code must not hide a helper.
            found.update(hits if not code or len(hits) == 1 else ())
        if not found and not level and first not in sys.stdlib_module_names:
            for parts in (tuple(name.split(".")) for name in names):
                hits = {p for p in self.names.get(parts[-1], ()) if self.parts[p][-len(parts) :] == parts}
                found.update(hits if not code or (len(hits) == 1 and len(parts) > 1) else ())
        return found.union(*(self._packages(p) for p in found))

    def _imports(self, path: Path, *, code: bool) -> tuple[set[Path], bool]:
        if (path, code) in self.known:
            return self.known[path, code]
        source = path.read_bytes()
        if path not in self.wanted:
            self.wanted[path] = self.statements(source) or self._parsed(source)
        wanted, unsure = self.wanted[path]
        if code:
            named = {n.decode() for n in re.findall(self._named, source)}
            wanted = wanted + [([name, name.rpartition(".")[0] or name], 0) for name in named]
        found = set[Path]().union(*(self._find(path, tuple(names), level, code=code) for names, level in wanted))
        return self.known.setdefault((path, code), (found, unsure))

    @staticmethod
    def _blank(text: re.Match[bytes]) -> bytes:
        """Drop a string or a comment.

        Returns:
            An empty string, or a sign that no Python 3 code holds if a quote inside an f string ends it too early.
        """
        source, start = text.string, text.start()
        formatted = source[start - 1 : start] in b"fFtT" or source[start - 2 : start].lower() in {b"fr", b"tr"}
        return b"`" if formatted and text[0].count(b"{") != text[0].count(b"}") else b'""'

    @classmethod
    def statements(cls, source: bytes) -> tuple[list[tuple[list[str], int]], bool] | None:
        """Read the import statements without the parser, which takes over ten times as long.

        Returns:
            The names and the level of each statement, or None if only the parser can tell.
        """
        if any(word.encode() in source for word in {*cls._loaders, *cls._opaque}) or re.search(rb"exec\b", source):
            return None
        if any(pattern.search(source) for pattern in cls._unusual):
            return None
        wanted = []
        code = cls._text.sub(cls._blank, source).replace(b"\r\n", b"\n").replace(b"\\\n", b" ")
        if re.search(rb"[`']", code) or b'"' in code.replace(b'""', b""):
            return None
        for module, names in cls._statement.findall(code):
            items = [item.strip() for item in names.strip(b"() \t").replace(b'""', b"").split(b",")]
            aliases = [cls._alias.fullmatch(item) for item in items if item]
            base = b"".join(module.split()).decode("ascii", "replace")
            if not aliases or None in aliases or "\ufffd" in base:
                return None
            texts = [match[1].decode() for match in aliases if match]
            if base:
                name = base.lstrip(".")
                wanted.append(([name, *(f"{name}.{text}" for text in texts)], len(base) - len(name)))
            else:
                wanted += [([text], 0) for text in texts]
        return wanted, False

    def _parsed(self, source: bytes) -> tuple[list[tuple[list[str], int]], bool]:
        nodes, fixed = list[ast.AST](), set[int]()
        with contextlib.suppress(SyntaxError, ValueError, RecursionError):
            nodes.append(ast.parse(source))
        unsure = not nodes
        wanted = list[tuple[list[str], int]]()
        # Only a loader can hide an import in an expression, and most files have none.
        deep = any(word.encode() in source for word in {*self._loaders, *self._opaque, "exec"})
        while nodes:
            node = nodes.pop()
            if deep or not isinstance(node, ast.expr):
                nodes.extend(ast.iter_child_nodes(node))
            if isinstance(node, ast.Import):
                wanted += [([alias.name], 0) for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                wanted.append(([module, *(f"{module}.{alias.name}" for alias in node.names)], node.level))
                unsure |= any(alias.asname and alias.name in self._loaders for alias in node.names)
            elif isinstance(node, (ast.Call, ast.Assign)):
                target = node.func if isinstance(node, ast.Call) else node.targets[0]
                value = node.args[0] if isinstance(node, ast.Call) and node.args else getattr(node, "value", None)
                if getattr(target, "attr", getattr(target, "id", "")) in self._loaders:
                    with contextlib.suppress(ValueError, TypeError):
                        text = ast.literal_eval(value) if value else ""
                        names = [text] if isinstance(text, str) else list(text)
                        fixed.update({id(target)} if all(n[:1].isidentifier() for n in names) else ())
                        wanted += [([n], 0) for n in names if isinstance(n, str) and n]
            elif isinstance(node, (ast.Name, ast.Attribute)) and id(node) not in fixed:
                name = node.id if isinstance(node, ast.Name) else node.attr
                unsure |= name in self._loaders | self._opaque or (name == "exec" and isinstance(node, ast.Name))
        return wanted, unsure


class PytestSources:
    """Bind each test file to its fixture chain and the shared test inputs."""

    def __init__(self, root: Path, tests: set[Path], plugins: Any = None) -> None:
        """Index shared helpers and follow imports within each test folder."""
        self.root, self.tests, self.plugins = root, tests, plugins
        self.shared: dict[Path | None, tuple[Any, set[Path], set[Path]]] = {}
        self.imports: dict[Path, set[Path]] = {}
        self.hashes: dict[Path, bytes] = {}
        self.patterns = plugins.getplugin("pytestconfig").getini("python_files") if plugins else self._patterns()
        self.helpers: HelperImports | None = None

    def _patterns(self) -> list[str]:
        defaults = ["test_*.py", "*_test.py"]
        configs = ("pytest.toml", ".pytest.toml", "pytest.ini", ".pytest.ini", "pyproject.toml", "tox.ini", "setup.cfg")
        for name in configs:
            path = self.root / name
            if not path.is_file() or path.is_symlink():
                continue
            try:
                if name.endswith(".toml"):
                    # Python 3.10 has no tomllib, and pytest answers for itself where this file runs as its plugin.
                    import tomllib

                    table = tomllib.loads(path.read_text(encoding="utf-8"))
                    if name == "pyproject.toml":
                        table = table["tool"]
                    table = table["pytest"]
                    value = table.get("ini_options", table).get("python_files", defaults)
                    if isinstance(value, list) and all(isinstance(item, str) for item in value):
                        return value
                    return value.split() if isinstance(value, str) else []
                parser = configparser.RawConfigParser()
                parser.read(path, encoding="utf-8")
                section = "tool:pytest" if name == "setup.cfg" else "pytest"
                if section in parser:
                    return parser[section].get("python_files", " ".join(defaults)).split()
            except KeyError:
                continue
            except (OSError, ValueError, TypeError, AttributeError, configparser.Error):
                return []
        return defaults

    def _references(self, path: Path) -> set[Path] | None:
        if path not in self.imports:
            if not path.resolve().is_relative_to(self.root) or not path.is_file():
                return None
            names: set[Path] = set()
            source = path.read_bytes()
            ancestors = [p for p in path.parents if p.is_relative_to(self.root)]
            if scan := HelperImports.statements(source):
                for modules, level in scan[0]:
                    if modules[-1].endswith("*") or (len(modules) > 1 and modules[0] == "importlib"):
                        return None
                    bases = ancestors[level - 1 : level] if level else ancestors
                    files = [name.strip(".").replace(".", "/") + ".py" for name in modules if name.strip(".")]
                    names.update(base / name for name in files for base in bases)
                return self.imports.setdefault(path, names)
            try:
                tree = ast.parse(source)
            except (SyntaxError, ValueError, RecursionError):
                return None
            loaders = {"__import__", "import_module", "spec_from_file_location", "pytest_plugins"}
            loaders.update({"run_path", "run_module", "exec_module", "load_module"})
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and node.attr in loaders:
                    return None
                if isinstance(node, ast.Name) and node.id in loaders:
                    return None
                if isinstance(node, ast.alias) and node.name in loaders:
                    return None
                if not isinstance(node, (ast.Import, ast.ImportFrom)):
                    continue
                bases = ancestors
                if isinstance(node, ast.ImportFrom):
                    if any(n.name == "*" for n in node.names) or node.module == "importlib":
                        return None
                    if node.level:
                        bases = bases[node.level - 1 : node.level]
                    module = node.module or ""
                    modules = [module, *(f"{module}.{n.name}".strip(".") for n in node.names)]
                else:
                    modules = [n.name for n in node.names]
                names.update(
                    (base / name.replace(".", "/")).with_suffix(".py") for name in modules if name for base in bases
                )
            self.imports[path] = names
        return self.imports[path]

    def _dependencies(self, paths: set[Path], candidates: set[Path]) -> set[Path]:
        found: set[Path] = set()
        pending = paths.copy() if candidates else set()
        while pending:
            imports = self._references(pending.pop())
            if imports is None:
                return candidates
            new = (imports & candidates) - found
            pending.update(new)
            found.update(new)
        return found

    @staticmethod
    def _below(folder: Path, digest: Any) -> Iterator[Path]:
        """List a test folder with the folders that it links to, and add the links to the digest.

        Yields:
            The files, each target of a link once.

        Raises:
            ValueError: If a link leads to a folder around the test folder.
        """
        seen = set[Path]()
        for place, folders, files in os.walk(folder, followlinks=True):
            yield from (Path(place, name) for name in files)
            folders.sort()
            for link in [Path(place, name) for name in folders if Path(place, name).is_symlink()]:
                target = link.resolve()
                if folder != target and folder.is_relative_to(target):
                    raise ValueError("Expected a link that does not hold the test folder.")
                # A link inside installed packages leads to other packages.
                packages = "node_modules" in link.parts
                if not packages:
                    digest.update(f"{link.relative_to(folder)}\0{os.path.relpath(target, folder)}\0".encode())
                if packages or target in seen or target.is_relative_to(folder):
                    folders.remove(link.name)
                seen.add(target)

    def _shared(self, folder: Path | None) -> tuple[Any, set[Path], set[Path]]:
        if folder not in self.shared:
            digest = hashlib.sha256(b"lesstests pytest v3\0")
            candidates, helpers = set(), set()
            if folder:
                if folder.resolve() != folder:
                    raise ValueError("Expected a test folder inside the project.")
                files = folder.glob("*.py") if folder == self.root else self._below(folder, digest)
                suffixes = {".py", ".json", ".yaml", ".yml", ".csv"}
                for path in sorted(p for p in files if p.suffix.lower() in suffixes):
                    if path.name != "conftest.py" and not path.is_dir():
                        if path in self.tests or (path.suffix == ".py" and any(path.match(p) for p in self.patterns)):
                            candidates.add(path)
                        else:
                            digest.update(self._input(path))
                            if path.suffix == ".py":
                                helpers.add(path)
            self.shared[folder] = digest, candidates, self._dependencies(helpers, candidates)
        return self.shared[folder]

    def _input(self, path: Path) -> bytes:
        # Many test files share the same helpers, and one run reads one state of the project.
        if path not in self.hashes:
            if not path.resolve().is_relative_to(self.root) or not path.is_file():
                raise ValueError("Expected a file inside the project.")
            digest = hashlib.sha256()
            with path.open("rb") as file:
                while part := file.read(1 << 20):
                    digest.update(part)
            self.hashes[path] = path.relative_to(self.root).as_posix().encode() + b"\0" + digest.digest()
        return self.hashes[path]

    def digest(self, path: Path) -> str | None:
        """Include only the ancestor fixtures that pytest loaded when running.

        Returns:
            The source hash or None if an input could not be read.
        """
        try:
            test = self._input(path)
            folders = [p for p in reversed(path.parents) if p.is_relative_to(self.root)]
            suite = next((p for p in folders[1:] if p.name in {"test", "tests"}), None)
            shared, candidates, common = self._shared(self.root if path.parent == self.root else suite)
            digest = shared.copy()
            inputs = {path}
            for folder in folders:
                conf = folder / "conftest.py"
                loaded = self.plugins.hasplugin(str(conf)) if self.plugins is not None else conf.is_file()
                if loaded:
                    digest.update(self._input(conf))
                    inputs.add(conf)
            needed = common | self._dependencies(inputs, candidates)
            # Parsing repeats the warnings of the project's own code, which pytest can turn into errors.
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                self.helpers = self.helpers or HelperImports(self.root, self.tests, self.patterns)
                if suite is None:
                    needed |= self.helpers.of(inputs)
                else:
                    # The digest already holds the test folder, also when an import there has no fixed name.
                    needed |= {p for p in self.helpers.named_by(inputs) - inputs if not p.is_relative_to(suite)}
            for imported in sorted(needed - {path}):
                digest.update(self._input(imported))
            digest.update(test)
            return digest.hexdigest()
        except (OSError, RuntimeError, ValueError):
            return None


class PlainIds:
    """Keeps the group that xdist before 3.9 adds to an id on its worker out of the recording."""

    def __init__(self) -> None:
        """Start without groups."""
        self.found: dict[str, str] = {}

    @staticmethod
    def of(item: Any) -> str:
        """Leave out the group, since pytest cannot select an id with it.

        Returns:
            The id of the test in a run without workers.
        """
        if "@" not in item.nodeid or not item.config.getoption("loadgroup", False):
            return item.nodeid
        plain = f"{item.parent.nodeid}::{item.name}"
        return plain if item.nodeid.startswith(f"{plain}@") else item.nodeid

    def learn(self, items: list[Any]) -> None:
        """Note the ids with a group. An item hashes by its id, so a project loses an item that is renamed."""
        self.found = {item.nodeid: plain for item in items if (plain := self.of(item)) != item.nodeid}

    def name(self, nodeid: str) -> str:
        """Look up an id that pytest reports.

        Returns:
            The id without the group.
        """
        return self.found.get(nodeid, nodeid)


def sources(items: list[Any]) -> dict[str, str | None]:
    """Hash each test file once, treating duplicate ids and missing files as unknown.

    Returns:
        The digest for each unambiguous node id.
    """
    if not items:
        return {}
    config = items[0].config
    inputs = PytestSources(config.rootpath, {item.path for item in items}, config.pluginmanager)
    files = {}
    found = {}
    for item in items:
        if item.path not in files:
            files[item.path] = inputs.digest(item.path)
        name = PlainIds.of(item)
        found[name] = files[item.path] if name not in found else None
    return found


class OpenedFiles:
    """Note the project's Python files that the suite reads as data and the test folders it lists."""

    # The name in helpers.cjs that tells a new JavaScript plan from an old one.
    rule = "lesstests rule 3"
    _events = frozenset({"open", "os.listdir", "os.scandir"})
    _skipped = re.compile(r"\..*|node_modules|dist|build|coverage")
    _library = Path(os.__file__).parent.as_posix()
    # An import is no data. Python reads through updatecache to show the source of code that it already loaded.
    _code = frozenset({"get_code", "_fill_cache", "updatecache"})
    # Looking up a package version lists every folder that Python imports from.
    _tools = ("/_pytest/", "/coverage/", "/importlib/metadata/", Path(__file__).parent.as_posix() + "/")

    def __init__(self, root: Path) -> None:
        """Start before the first conftest. Python cannot remove an audit hook, so it goes quiet at the end."""
        self.root = os.path.realpath(root)
        self.found: dict[str, str] = {}
        self._seen: set[str] = set()
        self._watched = self._events
        sys.addaudithook(self._note)

    @classmethod
    def start(cls, config: Any) -> None:
        """Watch only recordings that can become a daily plan."""
        if os.getenv("LESSTESTS_SOURCES") == "1":
            config.pluginmanager.register(cls(config.rootpath), "lesstests-opened")

    @classmethod
    def of(cls, config: Any) -> dict[str, str]:
        """Give the live table of this process.

        Returns:
            The noted paths with their hashes.
        """
        opened = config.pluginmanager.getplugin("lesstests-opened")
        return opened.found if opened else {}

    @classmethod
    def digest(cls, root: str | Path, name: str) -> str:
        """Hash a file, or the names of the Python files in a folder.

        Returns:
            The hash. A missing path and a link out of the project have one of their own.
        """
        path = os.path.realpath(os.path.join(root, name))
        data = b"missing"
        if name.endswith("/**"):
            return hashlib.sha256("\0".join(sorted(cls._data(Path(root), Path(root, name[:-3])))).encode()).hexdigest()
        with contextlib.suppress(OSError, ValueError):
            if not name.startswith("../") and not path.startswith(os.path.join(os.path.realpath(root), "")):
                pass
            elif name.endswith("/"):
                data = "\0".join(sorted(n for n in os.listdir(path) if n.endswith(".py"))).encode()
            else:
                file, _, part = path.partition("package.json#")
                if part and (value := json.loads(Path(file, "package.json").read_bytes()).get(part)) not in (None, ""):
                    data = b"part\0" + json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
                else:
                    data = b"file\0" + Path(path).read_bytes()
        return hashlib.sha256(data).hexdigest()

    @classmethod
    def _data(cls, root: Path, folder: Path, above: tuple[Path, ...] = ()) -> Iterator[str]:
        """List what helpers.cjs lists below a JavaScript test folder and the folders that it links to.

        Yields:
            The names of its data files and its mocks.
        """
        real = folder.resolve()
        if not os.path.isdir(folder) or any(place.is_relative_to(real) for place in above):
            return
        try:
            names = os.listdir(folder)
        except PermissionError:
            # The tests cannot read such a folder either. The data of a database container is one.
            return
        for path in (folder / name for name in names):
            name = path.relative_to(root).as_posix()
            if os.path.isdir(path) and not cls._skipped.fullmatch(path.name):
                yield from cls._data(root, path, (*above, real))
            elif os.path.isfile(path) and (name.endswith((".json", ".yaml", ".yml", ".csv")) or "__mocks__/" in name):
                yield name

    @staticmethod
    def merge(found: dict[str, str], other: dict[str, str]) -> None:
        """Add the files of another worker. A file that changed in between never matches again."""
        for name, digest in other.items():
            known = found.setdefault(name, digest)
            if known != digest:
                found[name] = hashlib.sha256(f"{known}{digest}".encode()).hexdigest()

    def pytest_sessionfinish(self) -> None:
        """Ignore reports that read the sources after the last test."""
        self._watched = frozenset()

    def _note(self, event: str, args: tuple[Any, ...]) -> None:
        if event not in self._watched:
            return
        # An error in a hook would reach the suite, for example after it removed its working directory.
        with contextlib.suppress(OSError, TypeError, ValueError):
            path = os.fsdecode("." if args[0] is None else args[0])
            if event != "open":
                self._add(path, "/", 0)
            elif path.endswith(".py"):
                self._add(path, "", args[2])

    def _add(self, path: str, end: str, flags: int) -> None:
        path = os.path.realpath(path)
        name = path[len(self.root) + 1 :].replace(os.sep, "/") + end
        if not path.startswith(self.root + os.sep) or name in self._seen:
            return
        if flags & (os.O_TRUNC | os.O_EXCL):
            # The suite made this content itself.
            self._seen.add(name)
            return
        if flags & os.O_WRONLY or (end and not {"test", "tests"} & set(name.split("/"))) or self._loads_code():
            return
        self._seen.add(name)
        self.found[name] = self.digest(self.root, name)

    def _loads_code(self) -> bool:
        frame = sys._getframe(3)
        while frame:
            file = frame.f_code.co_filename.replace(os.sep, "/")
            if any(part in file for part in self._tools):
                return True
            if not file.startswith((self._library, "<frozen ")) or "/site-packages/" in file:
                return False
            if frame.f_code.co_name in self._code:
                return True
            frame = frame.f_back
        return False


@dataclass
class TestWindow:
    """Track one attempt from fixture setup through cleanup."""

    test: str
    start_ns: int = field(default_factory=time.time_ns)
    outcome: "str | None" = None
    websockets: list[str] = field(default_factory=list)

    def report(self, report: Any) -> None:
        """Only a successful call can establish a pass. Worse outcomes take precedence."""
        if report.outcome == "rerun":
            self.outcome = None
        elif report.failed:
            self.outcome = "failed"
        elif report.skipped and self.outcome != "failed":
            self.outcome = "skipped"
        elif self.outcome is None and report.when == "call" and report.passed:
            self.outcome = "passed"


class LogStatus:
    """Track complete writes without changing the raw log format."""

    def __init__(self, path: Path) -> None:
        """Track the rows of one log."""
        self.path = path.with_name(path.name + ".status")
        self.count = 0
        self.digest = hashlib.sha256()

    def start(self) -> None:
        """Invalidate an earlier finish before opening the log."""
        with private_file(self.path) as file:
            file.write("started\n")

    def record(self, line: str) -> str:
        """Count each row as it passes.

        Returns:
            The same line.
        """
        self.count += 1
        self.digest.update(line.encode("utf-8"))
        return line

    def _end(self) -> str:
        return f"complete {self.count} {self.digest.hexdigest()}\n"

    def finish(self) -> None:
        """Publish the count only after the log has closed."""
        with private_file(self.path, append=True) as file:
            file.write(self._end())

    @classmethod
    def rows(cls, path: Path) -> Iterator[dict[str, Any]]:
        """Read a log, including older files without a status.

        Yields:
            One row at a time.

        Raises:
            ValueError: If the writer did not finish or the file changed.
        """
        status = cls(path)
        tracked = status.path.exists()
        with path.open(encoding="utf-8") as file:
            for line in file:
                if line.strip():
                    yield json.loads(status.record(line) if tracked else line)
        if tracked and status.path.read_text(encoding="utf-8") != "started\n" + status._end():
            raise ValueError(
                f"{path.name} does not match {status.path.name}. The writer may have been interrupted, "
                "the disk may have filled up or the files came from different runs. Record again in a fresh folder."
            )


class WorkerLog:
    """Finish the shared marks file once, on the xdist controller."""

    def __init__(self, path: Path) -> None:
        """Invalidate the previous run before workers start."""
        self.path = path
        self.status = LogStatus(path)
        self.status.start()
        self.completed = 0
        self.retrying: set[str] = set()
        self.lost = False
        private_file(path).close()

    def pytest_testnodedown(self, error: object) -> None:
        """A lost worker and a red test can both give pytest exit code one."""
        if error is not None:
            self.lost = True

    def pytest_runtest_logstart(self, nodeid: str) -> None:
        """A new attempt replaces the one that asked for a retry."""
        self.retrying.discard(nodeid)

    def pytest_runtest_logreport(self, report: Any) -> None:
        """Ignore attempts that pytest will run again."""
        if report.outcome == "rerun":
            self.retrying.add(report.nodeid)

    def pytest_runtest_logfinish(self, nodeid: str) -> None:
        """Count only attempts that wrote a final result."""
        if nodeid not in self.retrying:
            self.completed += 1

    def pytest_sessionfinish(self, exitstatus: int, session: Any) -> None:
        """Check that all reported tests left a mark before publishing a finish."""
        if self.lost or self.retrying or exitstatus not in (0, 1, 5) or self.completed < session.testscollected:
            return
        with self.path.open(encoding="utf-8") as file:
            for line in file:
                self.status.record(line)
        if self.status.count == self.completed:
            self.status.finish()


class MarkWriter:
    """Writes one line per test: its id, its start and end on this machine's clock and its outcome."""

    def __init__(self, path: str, worker: str | None = None, opened: dict[str, str] | None = None) -> None:
        """Open the marks file, line buffered so a killed run still leaves the finished tests."""
        self._opened, self._written = {} if opened is None else opened, 0
        self._status = LogStatus(Path(path)) if worker is None else None
        if self._status:
            self._status.start()
        self._complete = False
        self._worker = worker
        self._file = private_file(Path(path), append=bool(worker))
        self._sources: dict[str, str | None] = {}
        self._running: dict[str, TestWindow] = {}
        self._remaining: set[str] = set()
        self._before: list[str] = []
        self._ids = PlainIds()

        # Pytest-rerunfailures starts and ends every attempt, and only the last one gets a row.
        self._retried: set[str] = set()

    def websocket(self, target: str) -> None:
        """Note a WebSocket that the suite opens. A hash keeps secrets in the address out of the marks."""
        noted = next((mark.websockets for mark in self._running.values()), self._before)
        noted.append(hashlib.sha256(target.encode()).hexdigest())

    def pytest_collection_finish(self, session: Any) -> None:
        """Capture the file contents before the first test runs."""
        self._ids.learn(session.items)
        self._remaining = {self._ids.name(item.nodeid) for item in session.items}
        self._sources = sources(session.items) if os.getenv("LESSTESTS_SOURCES") == "1" else {}

    def pytest_runtest_logstart(self, nodeid: str) -> None:
        """Note the start, before the first fixture of the test is set up."""
        test = self._ids.name(nodeid)
        self._running[test] = TestWindow(test)

    def pytest_runtest_logreport(self, report: Any) -> None:
        """Keep the worst outcome of setup, call and teardown."""
        test = self._ids.name(report.nodeid)
        if mark := self._running.get(test):
            mark.report(report)
            if report.outcome == "rerun":
                self._sources.pop(test, None)
                self._retried.add(test)

    def pytest_runtest_logfinish(self, nodeid: str) -> None:
        """Write the mark, after the last fixture of the test is torn down."""
        test = self._ids.name(nodeid)
        self._remaining.discard(test)
        mark = self._running.pop(test, None)
        if mark is not None and mark.outcome is not None:
            row: dict[str, Any] = {
                "test": test,
                "start_ns": mark.start_ns,
                "outcome": mark.outcome,
                "end_ns": time.time_ns(),
            }
            if test in self._retried:
                row["retried"] = True
            if test in self._sources:
                row["source"] = self._sources[test]
            if fresh := list(self._opened.items())[self._written :]:
                row["opened"] = dict(fresh)
                self._written += len(fresh)
            if mark.websockets:
                row["websockets"] = mark.websockets
            if self._before:
                row["websockets_before"], self._before = self._before, []
            if self._status:
                self._file.write(self._status.record(json.dumps(row) + "\n"))
                return
            import fcntl

            row["worker"] = self._worker
            fcntl.flock(self._file, fcntl.LOCK_EX)
            try:
                self._file.write(json.dumps(row) + "\n")
            finally:
                fcntl.flock(self._file, fcntl.LOCK_UN)

    def pytest_sessionfinish(self, exitstatus: int) -> None:
        """Accept passing, failing and empty suites, but never an interrupted run."""
        self._complete = exitstatus in (0, 1, 5) and not self._running and not self._remaining

    def pytest_unconfigure(self) -> None:
        """Close the file."""
        self._file.close()
        if self._complete and self._status:
            self._status.finish()


def pytest_addoption(parser: Any) -> None:
    """Declare the recording and daily options."""
    parser.addoption(DAILY, help="leave out unchanged covered tests from a lesstests daily file")
    parser.addoption("--lesstests-openapi", action="store_true", help="save the observed app description")
    parser.addoption(DIRECT, help="record direct HTTP test client calls in this suite file")
    parser.addoption(OPTION, help="write the start, end and outcome of every test to this file")
    parser.addoption("--lesstests-urls", help="proxy URLs for the controller and each local xdist worker")
    parser.addoption("--lesstests-url-env", default="API_URL", help="variable the suite reads for its API URL")


def pytest_load_initial_conftests(early_config: Any) -> None:
    """Attach clients and set the API URL before pytest imports the first conftest.

    Raises:
        UsageError: If the worker has no dedicated proxy.
    """
    options = early_config.known_args_namespace
    if options.lesstests_in_process or options.lesstests_marks:
        OpenedFiles.start(early_config)
    if direct := options.lesstests_in_process:
        import_module(CLIENTS, __package__).observe(early_config, Path(direct))
    if not options.lesstests_marks or not options.lesstests_urls:
        return
    from pytest import UsageError

    urls = options.lesstests_urls.split(",")
    workers = {f"gw{index}": url for index, url in enumerate(urls[1:])}
    worker = os.environ.get("PYTEST_XDIST_WORKER")
    if len(set(urls)) != len(urls) or not all(urls) or (worker and worker not in workers):
        raise UsageError("Use the distinct proxy URLs printed by watch for each xdist worker.")
    os.environ[options.lesstests_url_env] = workers[worker] if worker else urls[0]


def pytest_configure(config: Any) -> None:
    """Register the requested plugin.

    Raises:
        UsageError: For incompatible options, distributed workers or an inaccessible file.
    """
    path = config.getoption(OPTION)
    daily = config.getoption(DAILY)
    direct = config.getoption(DIRECT)
    from pytest import UsageError

    urls = config.getoption("--lesstests-urls")
    worker = getattr(config, "workerinput", {}).get("workerid")
    if (root := os.environ.get("LESSTESTS_PYTEST_ROOT")) and (path or direct) and not worker:
        # A test can start pytest itself. Only the first start is the suite.
        with contextlib.suppress(OSError), open(root, "x", encoding="utf-8") as file:
            file.write(str(config.rootpath))
    if path or daily:
        count = config.getoption("numprocesses", default=0)
        dist = config.getoption("dist", default="no")
        if daily and (worker or count or dist != "no"):
            raise UsageError(f"{DAILY} needs a serial run. Disable pytest-xdist with -n 0.")
        if not urls and (worker or count or dist != "no"):
            raise UsageError(f"{OPTION} needs a serial run. Disable pytest-xdist with -n 0 or use watch --workers.")
        if urls and dist == "each":
            raise UsageError("Disable xdist --dist=each. It repeats every test on every worker.")
        if urls and not worker and (not count or count != urls.count(",") or os.getenv("PYTEST_XDIST_WORKER")):
            raise UsageError("Use the xdist worker count and URLs printed by watch --workers.")
        if daily:
            if path:
                raise UsageError(f"Do not combine {DAILY} with {OPTION}.")
            from lesstests.suite.plugin.daily import Daily

            config.pluginmanager.register(Daily(Path(daily)), "lesstests-daily")
            if direct and Path(direct).resolve() == Path(daily).resolve():
                raise UsageError(f"Choose different files for {DAILY} and {DIRECT}.")
        if path and direct and Path(direct).resolve() == LogStatus(Path(path)).path.resolve():
            raise UsageError(f"Choose different files for the {OPTION} status and {DIRECT}.")
    if direct:
        import_module(CLIENTS, __package__).install(config, direct)
    if path:
        try:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            if urls and not worker:
                # Only the controller truncates the file. It also receives copies of worker events.
                config.pluginmanager.register(WorkerLog(Path(path)), "lesstests-worker-log")
                return
            writer = MarkWriter(path, worker, OpenedFiles.of(config))
        except OSError as error:
            raise UsageError(f"Cannot write {OPTION} file: {error}") from error
        config.pluginmanager.register(writer, "lesstests-mark-writer")
        import_module(CLIENTS, __package__).WebSocketOpens(config, writer.websocket)
