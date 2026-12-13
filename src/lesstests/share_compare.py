"""Compare complete client observations with independent isolated controls."""

import gzip
import json
from collections import defaultdict

from lesstests.http.exchange import Body
from lesstests.share import encoded, leaves


class Observations:
    """Compare leaf locations within the same invocation and response position."""

    @staticmethod
    def fields(record):
        """Decode HTTP observations without dropping differing status or body structure.

        Returns:
            A mapping whose keys identify a call and a field.
        """
        result: dict[tuple[str | int, ...], object] = {
            ("test",): record["test"],
            ("outcome",): record["outcome"],
            ("calls",): len(record["exchanges"]),
        }
        if "checks" in record:
            result["checks",] = tuple(record["checks"])
        for i, exchange in enumerate(record["exchanges"]):
            resp = exchange["response"]
            result[i, "status"] = resp["status"]
            result[i, "reason"] = resp["reason"]
            headers = defaultdict(list)
            for k, v in resp["headers"]:
                headers[k.lower()].append(v)
            for k, values in headers.items():
                result[i, "header", k] = tuple(values)
            data = Body.from_dict(resp["body"]).data
            if "gzip" in headers["content-encoding"]:
                data = gzip.decompress(data)
            try:
                body = json.loads(data)
            except (UnicodeDecodeError, ValueError):
                result[i, "body"] = data
            else:
                for path, value in leaves(body):
                    result[(i, "json", *path)] = encoded(value)
        return result

    @classmethod
    def differences(cls, original, current, repeated=None):
        """Identify changes and mask only independently unstable answer fields.

        Returns:
            Changed and masked locations without exposing their values.
        """
        a, b = cls.fields(original), cls.fields(current)
        second = cls.fields(repeated) if repeated is not None else {}
        aligned = set()
        if repeated is not None and original["test"] == repeated["test"]:
            for index, (a_call, b_call) in enumerate(zip(original["exchanges"], repeated["exchanges"], strict=False)):
                a_request, b_request = a_call["request"], b_call["request"]
                if (a_request["method"], a_request["target"], a_call["response"]["status"]) == (
                    b_request["method"],
                    b_request["target"],
                    b_call["response"]["status"],
                ):
                    aligned.add(index)
        absent = object()
        changed, masked = [], []
        for key in sorted(a.keys() | b.keys(), key=str):
            if a.get(key, absent) == b.get(key, absent):
                continue
            unstable = key[0] in aligned and a.get(key, absent) != second.get(key, absent)
            maskable = len(key) > 1 and key[1] in {"json", "body", "header"}
            (masked if unstable and maskable else changed).append(key)
        return {"changed": changed, "masked": masked}
