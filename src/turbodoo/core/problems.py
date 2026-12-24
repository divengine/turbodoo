# SPDX-License-Identifier: GPL-3.0-or-later
"""Structured failures: what went wrong, in a form every interface shows the same way.

A ``Problem`` never carries a secret: it names an instance, a route, a source,
a capability or a model, never a credential (docs/architecture/targets-and-capabilities.md, 9.3 and 13).
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Generic, TypeVar

T = TypeVar("T")


class ErrorCode(enum.Enum):
    """Why an operation did not give a result. The value is stable: it appears in ``--json`` output."""

    INVALID_SETTINGS = "invalid_settings"              # a settings file, instance or route is wrong; nothing ran
    CREDENTIAL_UNAVAILABLE = "credential_unavailable"  # the route's credential provider gave nothing
    AUTHENTICATION = "authentication"                  # the route refused the credential
    ACCESS_DENIED = "access_denied"                    # authenticated; this identity may not do this
    API_UNAVAILABLE = "api_unavailable"                # no usable API: absent, blocked by plan or proxy
    UNSUPPORTED = "unsupported"                        # this resource, route or version cannot do it
    CAPABILITY_UNKNOWN = "capability_unknown"          # not established yet: refused, never assumed
    NO_ROUTE = "no_route"                              # no configured route of the instance can run it
    NOT_TRUSTED = "not_trusted"                        # the route runs a program; the workspace is not trusted
    IDENTITY_MISMATCH = "identity_mismatch"            # two routes of one instance disagree on what it is
    READ_ONLY = "read_only"                            # a change on a route or a resource that allows none
    NETWORK = "network"                                # no answer, TLS failure, timeout, program not started
    UNEXPECTED_RESPONSE = "unexpected_response"        # an answer Turbodoo cannot interpret


@dataclass(frozen=True)
class Problem:
    code: ErrorCode
    message: str
    instance: str | None = None   # the logical instance
    route: str | None = None      # the access route of that instance
    source: str | None = None     # a source root of the workspace
    setting: str | None = None    # where in the settings, for example "instances.staging.routes[0].url"
    capability: str | None = None
    model: str | None = None
    method: str | None = None     # the Odoo method, with model
    operation: str | None = None  # the Turbodoo operation (OperationSpec.name)
    evidence: tuple = ()  # Evidence items (turbodoo.core.capabilities), kept as given

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {"code": self.code.value, "message": self.message}
        for key in ("instance", "route", "source", "setting", "capability", "model", "method", "operation"):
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
