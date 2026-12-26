"""Where the values of a Fineract request came from. Written by hand for Fineract's API."""

import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from lesstests.cases.case import Inputs, Origin, SentRequest
from lesstests.cases.origins import RunIds

# Collections whose create answers with a `resourceId` and whose id follows the name in later paths.
COLLECTIONS = frozenset({
    "centers", "charges", "clients", "codes", "collateral-management", "funds", "glaccounts", "groups", "jobs",
    "loanproducts", "loans", "offices", "paymenttypes",
    "reports", "roles", "savingsaccounts", "savingsproducts", "staff", "users",
    "working-capital-loans", "working-capital-loan-products",
})  # fmt: skip

# Body keys that hold an id of a known kind.
BODY_REFS = {
    "clientId": "clients", "fromClientId": "clients", "toClientId": "clients", "officeId": "offices",
    "fromOfficeId": "offices", "toOfficeId": "offices", "staffId": "staff", "loanId": "loans",
    "chargeId": "charges", "groupMembers": "groups", "roles": "roles", "collateralId": "collateral-management",
    "linkAccountId": "savingsaccounts", "taxGroupId": "taxes/group", "taxComponentId": "taxes/component",
    "delinquencyBucketId": "delinquency/buckets", "ranges": "delinquency/ranges", "paymentTypeId": "paymenttypes",
    "clientMembers": "clients",
}  # fmt: skip
PRODUCTS = {
    "loans": "loanproducts",
    "savingsaccounts": "savingsproducts",
    "working-capital-loans": "working-capital-loan-products",
}
CHILDREN = {
    "loans": frozenset({"charges", "transactions", "disbursements"}),
    "working-capital-loans": frozenset({"transactions"}),
}
CREDENTIALS = frozenset({"password", "repeatpassword", "token", "accesstoken", "secret"})

# Prefixes of Fineract's test helpers that add a random tail to a name, by collection and field.
HELPER_PREFIX = {
    ("charges", "name"): ("Charge_Loan_", "Charge_Savings_", "CHARGE_", "PENALTY_", "FEE_"),
    ("delinquency", "name"): ("DLQ_B_", "WC_DLQ_B_"),
    ("delinquency", "classification"): ("DLQ_R_",),
    ("glaccounts", "glCode"): ("GL_",),
    ("groups", "name"): ("Group_Name_",),
    ("offices", "name"): ("O_",),
    ("roles", "name"): ("TEST_ROLE_",),
    ("taxes", "name"): ("TAX_COMP_", "TAX_GRP_"),
    ("clients", "externalId"): ("EXT_",),
}

# Fields that Fineract's test helpers always fill with a random value, in every test class.
GENERATED = frozenset({
    ("glaccounts", "name"), ("loanproducts", "name"),
    ("loanproducts", "shortName"), ("working-capital-loan-products", "name"),
    ("working-capital-loan-products", "shortName"), ("savingsproducts", "shortName"),
})  # fmt: skip


@dataclass(frozen=True, slots=True)
class Slot:
    """A path position that holds an id of a known kind, under a parent when it is a child."""

    index: int
    kind: str
    parent: int | None = None


class FineractRoutes:
    """Finds the path positions that hold ids, from Fineract's route shapes."""

    PREFIX = ("", "fineract-provider", "api", "v1")

    @classmethod
    def parts(cls, sent: SentRequest) -> tuple[str, ...] | None:
        """Drop the server prefix.

        Returns:
            The path segments after `/fineract-provider/api`, like `("v1", "loans", "5")`, or None for a path
            outside `/fineract-provider/api/v1`.
        """
        parts = tuple(SentRequest.segment(part) for part in sent.parts)
        return parts[3:] if parts[:4] == cls.PREFIX else None

    @staticmethod
    def slots(parts: tuple[str, ...]) -> list[Slot]:
        """Find the id positions, like the loan and the charge in `v1/loans/5/charges/9`.

        Returns:
            The slots in path order.
        """
        if len(parts) < 3 or parts[0] != "v1":
            return []
        group, word = parts[1], parts[2]
        if group in COLLECTIONS and word not in {"template", "name", "external-id"}:
            found = [Slot(2, group)]
            if len(parts) > 4 and parts[3] in CHILDREN.get(group, ()) and parts[4] not in {"template"}:
                found.append(Slot(4, f"{group}/{parts[3]}", 2))
            return found
        if group == "taxes" and len(parts) == 4 and word in {"group", "component"}:
            return [Slot(3, f"taxes/{word}")]
        return []


class FineractOrigins(RunIds):
    """Tells ids apart by the kind of resource that issued them, and marks Fineract's generated names.

    A client id and a loan id with the same number stay apart. An id the run never issued stays a literal. An id
    of a kind this class does not know falls back to the default rule.
    """

    def __init__(self) -> None:
        """Start with no issued id."""
        super().__init__()
        self.kinds: dict[tuple[str, str], set[str]] = defaultdict(set)

    def kind_of(self, kind: str, value: str, parent: str = "") -> tuple[str, str, str] | None:
        """Look up an id of one kind.

        Returns:
            The kind, parent and id when the run issued this id as that kind, else None.
        """
        return (kind, parent, value) if value in self.kinds[kind, parent] else None

    def inputs(self, sent: SentRequest) -> Inputs:
        """Put typed slots in the route and mark typed ids, generated names and credentials.

        Ids are numbered by kind and parent within one request, so `[5, 5]` and `[5, 6]` stay apart. A path
        outside the API gets the default rule.

        Returns:
            The inputs.
        """
        parts = FineractRoutes.parts(sent)
        if parts is None:
            return super().inputs(sent)
        route, fields, origins = list(parts), [], {}
        numbers: dict[tuple[str, str], dict[str, int]] = defaultdict(dict)

        def numbered(found: tuple[str, str, str]) -> Origin:
            kind, parent, value = found
            seen = numbers[kind, parent]
            return Origin("id", (kind, str(seen.setdefault(value, len(seen) + 1)), "from the run"))

        slots = {slot.index: slot for slot in FineractRoutes.slots(parts)}
        for index, part in enumerate(parts):
            slot = slots.get(index)

            # Only a number can be an id of an unknown kind, so fixed words of a route stay as they are.
            if slot is None and not (part.isdigit() and part in self.issued):
                continue
            name = f"@{index}"
            fields.append((name, part))
            if slot is None:
                origins[name] = numbered(("unknown kind", "", part))
                route[index] = "{id}"
                continue
            parent = parts[slot.parent] if slot.parent is not None else ""
            if found := self.kind_of(slot.kind, part, parent):
                origins[name] = numbered(found)
            route[index] = "{" + slot.kind.rsplit("/", 1)[-1] + "}"
        for path, key, value in sent.fields():
            fields.append((path, value))
            found = self.field(sent, parts, path, key, value)
            if isinstance(found, tuple):
                origins[path] = numbered(found)
            elif found is not None:
                origins[path] = found
        return Inputs(("", *route), fields, origins)

    def field(
        self, sent: SentRequest, parts: tuple[str, ...], path: str, key: str | None, value: Any
    ) -> Origin | tuple[str, str, str] | None:
        """Find the origin of one body or query value.

        Returns:
            An origin, an issued id as its kind, parent and value, or None to keep the literal.
        """
        if key is None:
            return None
        if key.lower() in CREDENTIALS:
            return Origin("credential")
        group = parts[1] if len(parts) > 1 else ""
        create = sent.method == "POST" and len(parts) == 2 and not path.startswith("?")
        if isinstance(value, str) and create and 200 <= sent.status < 300 and value and (group, key) in GENERATED:
            return Origin("generated", (group, key))
        prefix = next(
            (p for p in HELPER_PREFIX.get((group, key), ()) if isinstance(value, str) and value.startswith(p)), None
        )
        if prefix is not None and create and 200 <= sent.status < 300:
            return Origin("generated", (group, key, prefix))
        kind = PRODUCTS.get(group) if key == "productId" else BODY_REFS.get(key)
        parent = ""
        if (
            key == "chargeId"
            and sent.command == "pay"
            and group == "loans"
            and len(parts) > 3
            and parts[3] == "charges"
        ):
            kind, parent = "loans/charges", parts[2]
        if kind is None and key.endswith("AccountId") and group in {"loanproducts", "savingsproducts", "taxes"}:
            kind = "glaccounts"
        text = self.as_id(value)
        external = path.startswith("?") and key == "externalId"
        if kind is None and self.names_id(key) and not external and text in self.issued:
            return ("unknown kind", "", text)
        return self.kind_of(kind, text, parent) if kind and text else None

    def learn(self, sent: SentRequest) -> None:
        """Remember the ids that v1 creates and reads issued, by kind and as the default does."""
        parts = FineractRoutes.parts(sent)
        if parts is None:
            return
        super().learn(sent)
        if not 200 <= sent.status < 300:
            return
        answer = sent.answer if isinstance(sent.answer, dict) else {}
        if sent.method == "POST" and sent.command is None and len(parts) == 2 and parts[1] in COLLECTIONS:
            self._add(parts[1], answer.get("resourceId"))
        if sent.method == "POST" and len(parts) == 3 and parts[1] in {"taxes", "delinquency"}:
            self._add(f"{parts[1]}/{parts[2]}", answer.get("resourceId"))
        slots = FineractRoutes.slots(parts)
        if slots and parts[1] in CHILDREN and len(parts) == 4 and parts[3] in CHILDREN[parts[1]]:
            kind, parent = f"{parts[1]}/{parts[3]}", parts[2]
            if sent.method == "POST":
                self._add(kind, answer.get("resourceId"), parent)
            rows = sent.answer if isinstance(sent.answer, list) else answer.get("pageItems") or answer.get("content")
            rows = rows if isinstance(rows, list) else ()
            for row in rows:
                self._add(kind, row.get("id") if isinstance(row, dict) else None, parent)
        if sent.method == "POST" and slots and parts[1] in CHILDREN and len(parts) == 3:
            self._add(f"{parts[1]}/transactions", answer.get("subResourceId"), parts[2])

    def _add(self, kind: str, value: Any, parent: str = "") -> None:
        """Remember one issued id of a kind."""
        if (text := self.as_id(value)) is not None and not re.fullmatch(r"0+", text):
            self.kinds[kind, parent].add(text)
