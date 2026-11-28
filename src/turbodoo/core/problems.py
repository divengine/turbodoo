# SPDX-License-Identifier: GPL-3.0-or-later
"""Structured failures: what went wrong, in a form every interface shows the same way.

A ``Problem`` never carries a secret: it names a profile, a target, a
capability or a model, never a key (docs/architecture/targets-and-capabilities.md, 8.2 and 11).
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Generic, TypeVar

T = TypeVar("T")


class ErrorCode(enum.Enum):
    """Why an operation did not give a result. The value is stable: it appears in ``--json`` output."""

    INVALID_PROFILE = "invalid_profile"                # the profile itself is wrong; nothing was sent
    CREDENTIAL_UNAVAILABLE = "credential_unavailable"  # no source gave a key (and no prompt was allowed)
    AUTHENTICATION = "authentication"                  # the target refused the key
    ACCESS_DENIED = "access_denied"                    # the key is valid; this user may not do this
    API_UNAVAILABLE = "api_unavailable"                # no usable API: absent, blocked by plan or proxy
    UNSUPPORTED = "unsupported"                        # this target, version or protocol cannot do it
    CAPABILITY_UNKNOWN = "capability_unknown"          # not established yet: refused, never assumed
    READ_ONLY = "read_only"                            # a mutating operation; none is allowed yet
    NETWORK = "network"                                # no answer, TLS failure, timeout
    UNEXPECTED_RESPONSE = "unexpected_response"        # an answer Turbodoo cannot interpret


@dataclass(frozen=True)
class Problem:
    code: ErrorCode
    message: str
    profile: str | None = None
    capability: str | None = None
    model: str | None = None
    method: str | None = None     # the Odoo method, with model
    operation: str | None = None  # the Turbodoo operation (OperationSpec.name)
    evidence: tuple = ()  # Evidence items (turbodoo.core.capabilities), kept as given

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {"code": self.code.value, "message": self.message}
        for key in ("profile", "capability", "model", "method", "operation"):
            value = getattr(self, key)
            if value is not None:
                data[key] = value
        if self.evidence:
            data["evidence"] = [e.to_dict() for e in self.evidence]
        return data


@dataclass(frozen=True)
class Outcome(Generic[T]):
    """A result or the problems that prevented it; never both a value and an error code."""

    value: T | None = None
    problems: tuple[Problem, ...] = field(default=())

    @property
    def ok(self) -> bool:
        return not self.problems

    @classmethod
    def success(cls, value: T) -> Outcome[T]:
        return cls(value=value)

    @classmethod
    def failure(cls, *problems: Problem) -> Outcome[T]:
        if not problems:
            raise ValueError("a failure needs at least one problem")
        return cls(problems=tuple(problems))
