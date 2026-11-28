# SPDX-License-Identifier: GPL-3.0-or-later
"""What Turbodoo inspects: an ``OdooTarget``.

A target is *what* is inspected; a connection profile is *how* an instance is
reached. Two kinds exist today, each with a use case:

- ``LOCAL_SOURCE``: a folder of addons on this machine (#5), no server, no profile;
- ``ODOO_INSTANCE``: a running Odoo reached through its API (#6), always through a profile.

Server-side access (a shell, PostgreSQL) is a future kind of its own, never
inferred from an instance (docs/architecture/targets-and-capabilities.md, 3).
In the CLI an ``ODOO_INSTANCE`` target is an *instance*: ``turbodoo instance info PROFILE``.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass

from turbodoo.core.profiles import ConnectionProfile


class TargetKind(enum.Enum):
    LOCAL_SOURCE = "local_source"
    ODOO_INSTANCE = "odoo_instance"


@dataclass(frozen=True)
class OdooTarget:
    """A target's identity as given: a path, or a profile's URL and database. Never a credential."""

    kind: TargetKind
    locator: str                 # the folder (as given), or the profile's normalised URL
    database: str | None = None  # an instance's database, when the profile names one
    profile: str | None = None   # the profile an instance is reached through

    @classmethod
    def local(cls, path: str) -> OdooTarget:
        return cls(TargetKind.LOCAL_SOURCE, locator=path)

    @classmethod
    def instance(cls, profile: ConnectionProfile) -> OdooTarget:
        return cls(TargetKind.ODOO_INSTANCE, locator=profile.url, database=profile.database, profile=profile.name)

    def describe(self) -> str:
        if self.kind is TargetKind.LOCAL_SOURCE:
            return self.locator
        where = f"{self.locator} (database {self.database})" if self.database else self.locator
        return f"{self.profile}: {where}"

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {"kind": self.kind.value, "locator": self.locator}
        if self.database is not None:
            data["database"] = self.database
        if self.profile is not None:
            data["profile"] = self.profile
        return data
