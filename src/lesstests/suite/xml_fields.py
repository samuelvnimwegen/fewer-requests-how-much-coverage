"""Read field names from small XML bodies without expanding document entities."""

from xml.parsers import expat


class XmlFields:
    """Collect element and attribute paths, ignoring text and sibling positions."""

    def __init__(self) -> None:
        """Bound the work even for deep trees or very long namespace names."""
        self.parents = ["xml:"]
        self.paths: set[str] = set()
        self.remaining = 2 * 1024 * 1024

    @classmethod
    def read(cls, body: bytes) -> set[str]:
        """Read one complete XML document.

        Returns:
            Its paths, or an empty set for unsupported, invalid or oversized input.
        """
        if (
            not body
            or len(body) > 1024 * 1024
            or not body.lstrip().startswith((b"<", b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff", b"\0<"))
        ):
            return set()
        fields = cls()
        parser = expat.ParserCreate(namespace_separator="\x1f")
        parser.StartDoctypeDeclHandler = fields._reject
        parser.StartElementHandler = fields._start
        parser.EndElementHandler = fields._end
        try:
            parser.Parse(body, True)
        except (expat.ExpatError, ValueError, LookupError):
            return set()
        return fields.paths

    @staticmethod
    def _reject(*args: object) -> None:
        raise ValueError("Unsupported XML document")

    @staticmethod
    def _name(name: str) -> str:
        namespace, _, local = name.rpartition("\x1f")
        if not namespace:
            return local
        escaped = namespace.replace("~", "~0").replace("/", "~1").replace("}", "~2")
        return f"{{{escaped}}}{local}"

    def _add(self, path: str) -> None:
        self.remaining -= len(path)
        if self.remaining < 0 or len(path) > 4096:
            raise ValueError("XML paths too large")
        self.paths.add(path)

    def _start(self, name: str, attributes: dict[str, str]) -> None:
        if len(self.parents) > 64:
            raise ValueError("XML tree too deep")
        path = self.parents[-1] + "/" + self._name(name)
        if len(self.parents) > 1:
            self._add(path)
        elif name.rpartition("\x1f")[2].lower() in {"html", "head", "body"}:
            raise ValueError("HTML document")
        self.parents.append(path)
        for attribute in attributes:
            self._add(path + "/@" + self._name(attribute))

    def _end(self, name: str) -> None:
        self.parents.pop()
