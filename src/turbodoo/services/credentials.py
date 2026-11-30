# SPDX-License-Identifier: GPL-3.0-or-later
"""Credential providers: where each route's secret comes from, without a fallback and without plaintext (#11).

``turbodoo.core.instances.credential_plan`` chooses **one** provider per route
(docs/architecture/targets-and-capabilities.md, 5); this module carries the
plan out:

- ``session``: asked in the interface with an input that does not echo, and
  kept in this process's memory for this run only, per instance and route.
  An automation run never asks (the plan already refused it).
- ``os_store``: the operating system's secure store, through the optional
  ``keyring`` package (``pip install 'turbodoo[keyring]'``), under the route's
  own slot (``secret_slot``). Without ``keyring``, or with a backend that is
  not a secure store (the ``fail`` and ``null`` backends, ``keyrings.alt``'s
  files), the provider says it is unavailable; nothing falls back to another
  provider or to a file.
- ``env``: the environment variable the settings (or ``--credential-env``)
  name, read when the route is used; nothing else is ever read.
- ``system``: the tool authenticates itself (docker, ssh-agent): no secret.
- ``vault``: planned; until it exists it is unavailable, never served by
  another provider.

A secret never enters settings, a ``Problem``, a report, a notification or a
log: ``Secrets.redact`` removes the ones in use from any text an adapter
produced before it is shown.
"""

from __future__ import annotations

import os
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace

from turbodoo.core.instances import CredentialPlan, CredentialProvider, InstanceDef, RouteDef, secret_slot
from turbodoo.core.problems import ErrorCode, Outcome, Problem

SERVICE = "turbodoo"  # the OS store's service name; the user name is the route's slot
INSTALL_KEYRING = "pip install 'turbodoo[keyring]'"
MASK = "********"
INSECURE_BACKENDS = ("keyring.backends.fail", "keyring.backends.null", "keyrings.alt")

Ask = Callable[[InstanceDef, RouteDef], Awaitable[str | None]]  # a prompt that does not echo; None: cancelled


@dataclass(frozen=True)
class StoreState:
    """Whether the OS store can be used here, and why not."""

    available: bool
    detail: str  # the backend, or what is missing (shown to the user)


def keyring_module():
    """The ``keyring`` package, or None when the optional extra is not installed."""
    try:
        import keyring  # noqa: PLC0415 - optional: turbodoo[keyring]
    except ImportError:
        return None
    return keyring


def os_store_state(module=None) -> StoreState:
    module = module if module is not None else keyring_module()
    if module is None:
        return StoreState(False, f"the OS secure store needs the optional keyring package: {INSTALL_KEYRING}")
    try:
        backend = module.get_keyring()
    except Exception as exc:  # noqa: BLE001 - a broken backend is a reason, not a crash
        return StoreState(False, f"the OS secure store could not be opened ({type(exc).__name__})")
    name = f"{type(backend).__module__}.{type(backend).__qualname__}"
    if name.startswith(INSECURE_BACKENDS) or "plaintext" in name.lower() or getattr(backend, "priority", 1) <= 0:
        return StoreState(False, f"no secure OS store is available (keyring backend {name}); Turbodoo never "
                          "keeps a secret in a plain file")
    return StoreState(True, name)


def _who(route: RouteDef) -> str:
    return f"{route.credential.account} at " if route.credential.account else ""


class Secrets:
    """The secrets of one run: the session ones in memory, the others looked up when a route is used.

    One ``Secrets`` per interface (or command) run; nothing is module-level.
    Session secrets are keyed by instance, route and slot, so two instances
    opened side by side never share one, even on the same server.
    """

    def __init__(self, *, environ: Mapping[str, str] | None = None, keyring=None) -> None:
        self._environ = environ if environ is not None else os.environ
        self._keyring = keyring  # a keyring-like module, for tests; else the installed one
        self._session: dict[tuple[str, str, str], str] = {}
        self._used: set[str] = set()  # every secret handed out, for redact()

    # ------------------------------------------------------------ the OS store
    def _module(self):
        return self._keyring if self._keyring is not None else keyring_module()

    def store_state(self) -> StoreState:
        return os_store_state(self._module())

    def _unavailable(self, instance: InstanceDef, route: RouteDef, message: str) -> Outcome[str | None]:
        return Outcome.failure(Problem(ErrorCode.CREDENTIAL_UNAVAILABLE, message, instance=instance.name,
                                       route=route.name))

    def store(self, instance: InstanceDef, route: RouteDef, secret: str) -> Problem | None:
        """Keep ``secret`` in the OS store under the route's slot (an explicit user action). None: done."""
        state = self.store_state()
        if not state.available:
            return Problem(ErrorCode.CREDENTIAL_UNAVAILABLE, state.detail, instance=instance.name, route=route.name)
        try:
            self._module().set_password(SERVICE, secret_slot(route, instance.database), secret)
        except Exception as exc:  # noqa: BLE001
            return Problem(ErrorCode.CREDENTIAL_UNAVAILABLE, f"the OS store refused it ({type(exc).__name__})",
                           instance=instance.name, route=route.name)
        return None

    def stored(self, instance: InstanceDef, route: RouteDef) -> bool:
        state = self.store_state()
        if not state.available:
            return False
        try:
            return self._module().get_password(SERVICE, secret_slot(route, instance.database)) is not None
        except Exception:  # noqa: BLE001
            return False

    # ------------------------------------------------------------ the session
    def _key(self, instance: InstanceDef, route: RouteDef) -> tuple[str, str, str]:
        return instance.name, route.name, secret_slot(route, instance.database)

    def remember(self, instance: InstanceDef, route: RouteDef, secret: str) -> None:
        """A session secret, for this run only (memory, never written)."""
        self._session[self._key(instance, route)] = secret

    def forget(self, instance: InstanceDef, route: RouteDef | None = None) -> None:
        """Drop the session secrets of an instance (or one route): refused, edited, or removed."""
        for key in list(self._session):
            if key[0] == instance.name and (route is None or key[1] == route.name):
                del self._session[key]

    def has_session(self, instance: InstanceDef, route: RouteDef) -> bool:
        return self._key(instance, route) in self._session

    # ------------------------------------------------------------ the plan, carried out
    async def get(self, instance: InstanceDef, route: RouteDef, plan: CredentialPlan,
                  ask: Ask | None = None) -> Outcome[str | None]:
        """The secret the plan names (None for ``system``), or ``CREDENTIAL_UNAVAILABLE``. Never another provider."""
        provider = plan.provider
        secret: str | None
        if provider is CredentialProvider.SYSTEM:
            return Outcome.success(None)
        if provider is CredentialProvider.ENV:
            secret = self._environ.get(plan.variable or "")
            if not secret:
                return self._unavailable(instance, route, f"the environment variable {plan.variable} is not set")
        elif provider is CredentialProvider.SESSION:
            secret = self._session.get(self._key(instance, route))
            if secret is None:
                if ask is None:
                    return self._unavailable(instance, route, "this route asks for its secret in the interface "
                                             "(provider session)")
                secret = await ask(instance, route)
                if not secret:
                    return self._unavailable(instance, route, "no secret was given")
                self.remember(instance, route, secret)
        elif provider is CredentialProvider.OS_STORE:
            state = self.store_state()
            if not state.available:
                return self._unavailable(instance, route, state.detail)
            try:
                secret = self._module().get_password(SERVICE, plan.slot)
            except Exception as exc:  # noqa: BLE001
                return self._unavailable(instance, route, f"the OS store could not be read ({type(exc).__name__})")
            if secret is None:
                return self._unavailable(instance, route, f"no secret is stored for {_who(route)}{route.endpoint}: "
                                         "store one in Instances > Manage connections")
        else:
            return self._unavailable(instance, route, "the encrypted vault is planned, not available yet: choose "
                                     "another provider for this route")
        self._used.add(secret)
        return Outcome.success(secret)

    def redact(self, text: str) -> str:
        """``text`` without any secret this run has handed out."""
        for secret in sorted(self._used, key=len, reverse=True):
            if secret:
                text = text.replace(secret, MASK)
        return text

    def redact_problem(self, problem: Problem) -> Problem:
        evidence = tuple(replace(e, detail=self.redact(e.detail), ref=self.redact(e.ref)) for e in problem.evidence)
        return replace(problem, message=self.redact(problem.message), evidence=evidence)
