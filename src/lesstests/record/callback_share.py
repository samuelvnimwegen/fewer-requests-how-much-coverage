"""How many requests of a recording the test bodies sent, and how many came from outside any test body."""

from collections import Counter
from dataclasses import dataclass
from typing import Self

from lesstests.record.recording import Recording


@dataclass(frozen=True, slots=True)
class ClassShare:
    """The requests of one test class, split into those of its test bodies and those outside them."""

    class_name: str
    body: int
    outside: int

    @property
    def total(self) -> int:
        """All requests of the class."""
        return self.body + self.outside

    @property
    def outside_share(self) -> float:
        """The part of the requests sent outside a test body, 0 when the class sent none."""
        return self.outside / self.total if self.total else 0.0


@dataclass(frozen=True, slots=True)
class Sender:
    """One callback or fixture of one test class, with the requests it sent."""

    class_name: str
    callback: str
    requests: int


class CallbackShare:
    """Counts body and outside requests per test class and per callback.

    A request counts as outside when the recording keeps it apart from every test body. Nothing is guessed from
    the path of a request.
    """

    NO_CLASS = "(no class)"

    def __init__(self, classes: list[ClassShare], senders: list[Sender]) -> None:
        """Keep the counts. `senders` should come with the biggest first."""
        self.classes = classes
        self.senders = senders

    @classmethod
    def of(cls, recording: Recording) -> Self:
        """Count a recording.

        Returns:
            The counts, classes in name order and senders with the biggest first.
        """
        body: Counter[str] = Counter()
        class_of: dict[str, str] = {}
        for record in recording.records():
            class_of[record.test.id] = record.test.class_name
            class_of[record.test.class_name] = record.test.class_name
            body[record.test.class_name] += record.requests
        outside: Counter[str] = Counter()
        senders: Counter[tuple[str, str]] = Counter()
        for record in recording.outside_records():
            owner = class_of.get(record.owner, record.owner) or cls.NO_CLASS
            outside[owner] += record.requests
            senders[owner, record.callback] += record.requests
        names = sorted(set(body) | set(outside))
        classes = [ClassShare(name, body[name], outside[name]) for name in names]
        ranked = sorted(senders.items(), key=lambda item: (-item[1], item[0]))
        return cls(classes, [Sender(name, callback, count) for (name, callback), count in ranked if count])

    @property
    def body(self) -> int:
        """The requests of all test bodies."""
        return sum(share.body for share in self.classes)

    @property
    def outside(self) -> int:
        """The requests sent outside any test body."""
        return sum(share.outside for share in self.classes)

    def report(self, top: int = 10) -> str:
        """Write the counts as text: the biggest senders, then one line per class, then the sum.

        Returns:
            The report.
        """
        lines = [f"{'requests':>8}  biggest senders outside a test body"]
        lines += [f"{sender.requests:8}  {sender.class_name}  {sender.callback}" for sender in self.senders[:top]]
        lines += ["", f"{'body':>8} {'outside':>8} {'share':>6}  class"]
        total = ClassShare("sum", self.body, self.outside)
        for share in [*self.classes, total]:
            lines.append(f"{share.body:8} {share.outside:8} {share.outside_share:6.1%}  {share.class_name}")
        return "\n".join(lines)
