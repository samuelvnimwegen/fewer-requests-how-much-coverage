"""Find changes in the answers that agree across reference recordings."""

import gzip
import json
import re
import warnings
import zlib
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field, replace
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from typing import Any, Protocol, Self, override

from lesstests.cases.case import Case, Inputs, Json, SentRequest
from lesstests.cases.origins import RunIds
from lesstests.cases.run import RecordingCases
from lesstests.http.coding import Brotli
from lesstests.http.exchange import Body, HttpResponse
from lesstests.privacy import CREDENTIAL
from lesstests.record.recording import RecordedTest, Recording

type LeafPath = tuple[str, ...]
type Bags = dict[LeafPath, Counter[str]]


class AnswerInputError(ValueError):
    """The recording cannot be used for this comparison."""


class Matching(Protocol):
    """Choose the request fields used to match exchanges."""

    @staticmethod
    def key(case: Case) -> Case:
        """Project the case to the inputs this mode compares.

        Returns:
            The case to count within the test.
        """
        ...


class LiteralMatch(Matching):
    """Match the literal case."""

    @staticmethod
    @override
    def key(case: Case) -> Case:
        return case


class ShapeMatch(Matching):
    """Match the field paths without their values."""

    @staticmethod
    @override
    def key(case: Case) -> Case:
        return replace(case, fields=tuple((name, "") for name, _ in case.fields))


MATCHING: dict[str, Matching] = {"literal": LiteralMatch(), "shape": ShapeMatch()}


@dataclass(frozen=True, slots=True)
class ExchangeKey:
    """A test, matching request case and number of earlier occurrences."""

    test: str
    case: Case
    occurrence: int

    def marks(self, answer: "Answer") -> list[set[tuple]]:
        """Identify route parts by their exchange position or an entire route seen again.

        Returns:
            Reference evidence for each printable part.
        """
        return [
            {(self.test, self.case.method, slot, i, p) for slot in (answer.number, self.case.route)}
            for i, p in enumerate(answer.display.route)
        ]


@dataclass(slots=True)
class ValueFilter:
    """Keep request literals and known credentials out of printed response values."""

    literals: set[str]
    route: tuple[str, ...]

    @classmethod
    def of(cls, sent: SentRequest, inputs: Inputs) -> Self:
        """Collect values used only for redaction.

        Returns:
            The filter for this exchange.
        """
        headers = (*sent.exchange.request.headers.pairs, *sent.exchange.response.headers.pairs)
        values = {v for _, v in headers} | {v if isinstance(v, str) else Json.text(v) for _, v in inputs.fields}
        if sent.command:
            values.add(sent.command)
        if sent.user:
            token = sent.user.split(" ", 1)[-1]
            values.update((token, *token.split(".")))
        if any(path == "$body" for path, _ in inputs.fields):
            values.update(sent.exchange.request.body.to_dict().values())
        route = tuple("{segment}" if p and cls.hidden(sent.segment(p), values) else p for p in inputs.route)
        return cls(values | {sent.segment(p) for p in sent.parts if p}, route)

    @staticmethod
    def hidden(text: str, values: set[str]) -> bool:
        """Check exact and embedded echoes.

        Returns:
            True if the text needs redaction.
        """
        return text in values or any(len(v) >= 4 and v in text for v in values)

    @staticmethod
    def _credential(key: str) -> bool:
        """Check common spellings of credential field names.

        Returns:
            Whether to hide values under this key.
        """
        return bool(CREDENTIAL.fullmatch(key))

    def path(self, parts: LeafPath) -> str:
        """Show a column without revealing protected object keys.

        Returns:
            The wildcard path with sensitive key segments replaced.
        """
        shown = parts[0]
        protected = False
        for part in parts[1:]:
            if part.startswith('"'):
                hide = protected or self.show(("$",), part) == "<redacted>"
                shown += '["<redacted>"]' if hide else f"[{part}]"
                protected |= self._credential(json.loads(part))
            else:
                shown += part
        return shown

    def show(self, path: LeafPath, value: str | None) -> str | None:
        """Redact leaf and projected item values only after comparison.

        Returns:
            The printable value.
        """
        if value is None or path[0] in {"status", "exchange"}:
            return value
        keys = [json.loads(p) for p in path if p.startswith('"')]
        words = [value]
        if path[-1] == "#item":
            for token in re.finditer(r'"(?:\\.|[^"\\])*"|[^{}\[\],:"\s]+', value):
                part = token.group()
                word = json.loads(part) if part.startswith('"') else part
                words.append(word)
                if value[token.end() : token.end() + 1] == ":":
                    keys.append(word)
        elif path[0] == "$" and value.startswith('"'):
            words.append(json.loads(value))
        if any(self._credential(k) for k in keys):
            return "<redacted>"
        return "<redacted>" if any(self.hidden(w, self.literals) for w in words) else value


@dataclass(slots=True)
class Answer:
    """One response with its decoded body and original exchange number."""

    status: int
    root: str
    body: Any
    number: int
    display: ValueFilter

    @classmethod
    def read(cls, response: HttpResponse, number: int, display: ValueFilter) -> Self:
        """Read JSON, including gzip and Brotli, keeping unreadable bodies as one leaf.

        Returns:
            The response to compare.
        """
        data = response.body.data
        root = "$"
        try:
            coding = ",".join(v for k, v in response.headers.pairs if k.lower() == "content-encoding").strip().lower()
            if data and coding == "br":
                decoded = Brotli.read(data)
                if decoded is None:
                    warnings.warn("Could not decode a br answer. " + Brotli.HELP, stacklevel=2)
                    return cls(response.status, *next(iter(Body(data).to_dict().items())), number, display)
                data = decoded
            elif data.startswith(b"\x1f\x8b") or coding == "gzip":
                data = gzip.decompress(data)
            value = json.loads(data, parse_int=Decimal, parse_float=Decimal)
        except (ValueError, OSError, EOFError, zlib.error, RecursionError):
            root, value = next(iter(Body(data).to_dict().items()))
        return cls(response.status, root, value, number, display)

    def bags(self, project: set[LeafPath] | None = None) -> Bags:
        """Collect wildcard leaf bags or bags of items projected onto the given columns.

        Returns:
            The multiplicity of each canonical value at each path.
        """
        bags = defaultdict[LeafPath, Counter[str]](Counter)
        if project is None:
            bags[("status",)][str(self.status)] += 1
        if self.root != "$":
            if project is None:
                bags[(self.root,)][self.body] += 1
            return bags

        # Assemble child projections before their parents without recursing through deep JSON.
        work: list[tuple[LeafPath, Any, bool]] = [(("$",), self.body, False)]
        fragments: list[str | None] = []
        while work:
            path, node, visited = work.pop()
            if not isinstance(node, dict | list) or not node:
                value = Json.text(node)
                if project is None:
                    bags[path][value] += 1
                else:
                    fragments.append(value if path in project else None)
                continue
            array = isinstance(node, list)
            length = (*path, ".length")
            if not visited:
                if project is not None:
                    work.append((path, node, True))
                elif array:
                    bags[length][str(len(node))] += 1
                if array:
                    work.extend(((*path, "[*]"), child, False) for child in reversed(node))
                else:
                    work.extend(((*path, json.dumps(k)), node[k], False) for k in reversed(node))
                continue
            parts = fragments[-len(node) :]
            del fragments[-len(node) :]
            if array:
                kept = [v for v in parts if v is not None]
                bags[(*path, "[*]", "#item")].update(kept)
                if project is not None and length in project:
                    kept.extend("?" for v in parts if v is None)
                fragments.append("[" + ",".join(sorted(kept)) + "]" if kept else None)
            else:
                fields = sorted(json.dumps(k) + ":" + v for k, v in zip(node, parts, strict=True) if v is not None)
                fragments.append("{" + ",".join(fields) + "}" if fields else None)
        return bags


@dataclass(slots=True)
class RunAnswers:
    """Answers keyed by test, request and previous occurrence count."""

    suite: tuple[str, str]
    tests: set[str]
    answers: dict[ExchangeKey, Answer]

    @classmethod
    def read(cls, folder: Path, match: Matching) -> Self:
        """Read independent tests in recording order within each test.

        Returns:
            The indexed answers.

        Raises:
            AnswerInputError: If a file or required recording field cannot be read.
        """
        rec = Recording(folder)
        try:
            meta = rec.meta()
            records = []
            for file in sorted(rec.tests_folder.glob("*.json")):
                raw = json.loads(file.read_bytes())
                if not isinstance(raw, dict):
                    raise AnswerInputError(f"Expected a test record in {file}")
                try:
                    records.append(RecordedTest.from_dict(raw))
                except (KeyError, ValueError) as error:
                    raise AnswerInputError(f"Cannot read recording field in {file}") from error
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise AnswerInputError(f"Cannot read recording in {folder}") from error
        if not isinstance(meta, dict) or not isinstance(meta.get("suite"), str) or not meta["suite"]:
            raise AnswerInputError(f"{folder} has no suite name")
        tests = {record.test.id for record in records}
        if not tests or len(tests) != len(records):
            raise AnswerInputError(f"{folder} has missing or duplicate test records")

        answers: dict[ExchangeKey, Answer] = {}
        for record in records:
            counts = Counter[Case]()
            rule = RunIds()
            users = (ex.request.headers.get("Authorization") for ex in record.exchanges)
            main = next((user for user in users if user and user != RecordingCases.REDACTED), None)
            for n, ex in enumerate(record.exchanges, 1):
                sent = SentRequest(record.test.id, n, ex)
                inputs = rule.inputs(sent)

                # Only the caller's role within this test belongs to the case.
                if not sent.user or sent.user != main:
                    roles = {None: "no user", "": "no user", RecordingCases.REDACTED: "unknown user"}
                    inputs.fields.append(("$user", roles.get(sent.user, "another user")))

                # Status is compared as an answer leaf, so it must not split the request key.
                case = match.key(replace(Case.of(sent, inputs), status=0))
                key = ExchangeKey(record.test.id, case, counts[case])
                answers[key] = Answer.read(ex.response, n, ValueFilter.of(sent, inputs))
                counts[case] += 1
                rule.learn(sent)
        return cls((meta.get("subject", ""), meta["suite"]), tests, answers)


@dataclass(slots=True)
class Stability:
    """Minimum leaf and projected item counts shared by the references for one exchange."""

    leaves: Bags
    projections: list[tuple[set[LeafPath], Bags]] = field(default_factory=list)

    @staticmethod
    def common(samples: list[Bags]) -> Bags:
        """Intersect bags, including duplicate counts.

        Returns:
            Only values present in every sample.
        """
        shared = samples[0].copy()
        for sample in samples[1:]:
            shared = {p: v & sample[p] for p, v in shared.items() if p in sample}
        return {p: v for p, v in shared.items() if v}

    @classmethod
    def learn(cls, refs: list[RunAnswers]) -> dict[ExchangeKey, Self]:
        """Learn shared values and mask volatile columns across requests of the same shape.

        Returns:
            Expectations for keys represented in all references.
        """
        samples = defaultdict[ExchangeKey, list[Answer]](list)
        for ref in refs:
            for key, answer in ref.answers.items():
                samples[key].append(answer)
        masked = defaultdict[Case, set[LeafPath]](set)
        rules: dict[ExchangeKey, Self] = {}
        agreed: dict[ExchangeKey, set[LeafPath]] = {}
        for key, answers in samples.items():
            bags = [a.bags() for a in answers]
            shared = cls.common(bags)
            equal = {p for p in shared if all(b.get(p) == shared[p] for b in bags)}
            for path in set().union(*bags) - equal:
                floor = shared.get(path, Counter()).total()
                if "[*]" not in path or floor < min(b.get(path, Counter()).total() for b in bags):
                    masked[ShapeMatch.key(key.case)].add(path)
            if len(answers) == len(refs):
                rules[key] = cls(shared)
                agreed[key] = equal

        for key, rule in rules.items():
            mask = masked[ShapeMatch.key(key.case)]
            rule.leaves = {
                p: v for p, v in rule.leaves.items() if p not in mask or ("[*]" in p and p not in agreed[key])
            }
            members = {p for p in rule.leaves if "[*]" in p and p not in mask}

            # Whole bags may differ only by optional items. Shared complete items are still witnesses.
            for fields in (members & agreed[key], members):
                if fields and all(fields != seen for seen, _ in rule.projections):
                    items = cls.common([a.bags(fields) for a in samples[key]])
                    if items:
                        rule.projections.append((fields, items))
        return rules

    def differences(self, answer: Answer | None) -> list[tuple[LeafPath, str, str | None]]:
        """Compare leaf bags and projected item bags independently of list order.

        Returns:
            Missing reference values paired with available run values, or a missing exchange.
        """
        if answer is None:
            return [(("exchange",), "present", None)]
        differences = Counter[tuple[LeafPath, str, str | None]]()
        for fields, required in [(None, self.leaves), *self.projections]:
            actual = answer.bags(fields)
            changes = Counter[tuple[LeafPath, str, str | None]]()
            for path, minimum in sorted(required.items()):
                current = actual.get(path, Counter())
                added = iter(sorted((current - minimum).elements()))
                changes.update((path, v, next(added, None)) for v in sorted((minimum - current).elements()))
            differences |= changes
        return list(differences.elements())


@dataclass(slots=True)
class Location:
    """A safe route and an exchange number for tracing one case."""

    case: str
    route: str
    occurrence: int
    exchange: int
    reference_number: int | None

    @classmethod
    def of(cls, key: ExchangeKey, answer: Answer, reference: int | None, agreed: set[tuple]) -> Self:
        """Identify the exchange without showing request values or headers.

        Returns:
            A location in a reference or the run.
        """
        case = key.case
        route = "/".join(
            p if p in {"", "{id}"} or marks & agreed else "{segment}"
            for p, marks in zip(answer.display.route, key.marks(answer), strict=True)
        )
        fingerprint = sha256(repr(case).encode("utf-8", "backslashreplace")).hexdigest()
        return cls(fingerprint, f"{case.method} {route}", key.occurrence, answer.number, reference)


@dataclass(slots=True)
class Change:
    """The location and both values of a changed leaf or missing exchange."""

    location: Location
    path: str
    reference: str | None
    new: str | None


@dataclass(slots=True)
class AnswerReport:
    """Differences and gaps in the comparison, grouped by test."""

    match: str
    compared_keys: int
    omitted_tests: list[str]
    changes: dict[str, list[Change]] = field(default_factory=dict)
    unjudged_references: dict[str, list[Location]] = field(default_factory=dict)
    extra_run_exchanges: dict[str, list[Location]] = field(default_factory=dict)

    @classmethod
    def compare(cls, paths: list[Path], run_path: Path, match: str = "literal") -> Self:
        """Compare reference recordings with a run of the same suite.

        Returns:
            The stable differences and alignment counts.

        Raises:
            AnswerInputError: If the recordings cannot be compared.
        """
        distinct = {p.resolve() for p in paths}
        if len(distinct) < 2 or len(distinct) != len(paths):
            raise AnswerInputError("Provide at least two distinct reference recordings")
        refs = [RunAnswers.read(path, MATCHING[match]) for path in paths]
        first, run = refs[0], RunAnswers.read(run_path, MATCHING[match])
        if any(ref.suite != first.suite for ref in [*refs[1:], run]):
            raise AnswerInputError("Recordings belong to different suites")
        if any(ref.tests != first.tests for ref in refs):
            raise AnswerInputError("Reference recordings have different test sets")
        if unknown := run.tests - first.tests:
            raise AnswerInputError(f"Run has tests absent from references: {', '.join(sorted(unknown))}")

        stable = Stability.learn(refs)
        agreed = set.intersection(
            *[{m for k, a in ref.answers.items() for marks in k.marks(a) for m in marks} for ref in refs]
        )
        report = cls(match, len(stable.keys() & run.answers.keys()), sorted(first.tests - run.tests))
        for index, recording in enumerate([run, *refs]):
            gaps = report.unjudged_references if index else report.extra_run_exchanges
            for key, answer in recording.answers.items():
                if key not in stable:
                    gaps.setdefault(key.test, []).append(Location.of(key, answer, index or None, agreed))
        for key, rule in stable.items():
            test = key.test
            original, current = first.answers[key], run.answers.get(key)
            if test in run.tests and (differences := rule.differences(current)):
                where = Location.of(key, original, 1, agreed)
                display = ValueFilter(original.display.literals | (current.display.literals if current else set()), ())
                for path, old, new in differences:
                    reference = display.show(path, old)
                    observed = display.show(path, new)
                    report.changes.setdefault(test, []).append(Change(where, display.path(path), reference, observed))
        return report

    def json(self) -> dict[str, Any]:
        """Serialize counts and locations.

        Returns:
            The machine readable report.
        """
        data = asdict(self)
        for changes in data["changes"].values():
            for change in changes:
                change.update(change.pop("location"))
                change["reference_exchange"] = change.pop("exchange")
        counts = {test: len(rows) for test, rows in self.changes.items()}
        return {
            **data,
            "counts": counts,
            "changed_tests": len(counts),
            "changed_leaves_or_keys": sum(counts.values()),
            "unjudged_reference_exchanges": sum(map(len, self.unjudged_references.values())),
            "unmatched_run_keys": sum(map(len, self.extra_run_exchanges.values())),
        }

    def lines(self) -> list[str]:
        """List the changes and every exchange outside the comparison.

        Returns:
            Short lines with recording and exchange numbers.
        """
        lines = []
        for test, changes in self.changes.items():
            shown = ", ".join(dict.fromkeys(f"#{c.location.exchange} ({c.location.route})" for c in changes))
            lines.append(f"{test}: {len(changes)} differences at reference 1 exchange {shown}")
        for test, refs in self.unjudged_references.items():
            lines.extend(
                f"{test}: unjudged reference {r.reference_number} exchange {r.exchange} ({r.route})" for r in refs
            )
        for test, extras in self.extra_run_exchanges.items():
            lines.extend(f"{test}: unmatched run exchange {r.exchange} ({r.route})" for r in extras)
        count = sum(map(len, self.changes.values()))
        unjudged = sum(map(len, self.unjudged_references.values()))
        extras = sum(map(len, self.extra_run_exchanges.values()))
        lines.append(
            f"Changed tests: {len(self.changes)}, differences: {count}, matched exchanges: {self.compared_keys}, "
            f"omitted tests: {len(self.omitted_tests)}, unjudged reference exchanges: {unjudged}, "
            f"unmatched run exchanges: {extras}"
        )
        return lines
