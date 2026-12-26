# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

log = logging.getLogger(__name__)

_ALLOWED_KEYS = {"version", "emails", "domains", "overrides", "defaults"}
_ALLOWED_OVERRIDE_KEYS = {"email", "enabled", "daily_asks"}
_ALLOWED_DEFAULT_KEYS = {"daily_asks", "enabled"}
_SUPPORTED_VERSION = 1


class AccessConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class AccessPolicy:






    emails: frozenset[str]
    domains: frozenset[str]
    enabled: dict[str, bool] = field(default_factory=dict)
    daily_asks: dict[str, int] = field(default_factory=dict)
    default_daily_asks: int = 200
    default_enabled: bool = True
    loaded_at: float = 0.0

    def normalise(self, email: str) -> str:

        return (email or "").strip().lower()

    def is_allowed(self, email: str) -> bool:





        addr = self.normalise(email)
        if not addr or "@" not in addr:
            return False
        if addr in self.enabled and not self.enabled[addr]:
            return False
        if addr in self.emails:
            return True


        local, _, domain = addr.partition("@")
        return bool(local) and f"@{domain}" in self.domains

    def quota_for(self, email: str) -> int:

        return self.daily_asks.get(self.normalise(email), self.default_daily_asks)


def parse_access_config(raw: str) -> AccessPolicy:

    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise AccessConfigError(f"access.yaml is not valid YAML: {exc}") from exc

    if data is None:
        raise AccessConfigError("access.yaml is empty")
    if not isinstance(data, dict):
        raise AccessConfigError("access.yaml must be a mapping at the top level")

    unknown = set(data) - _ALLOWED_KEYS
    if unknown:
        raise AccessConfigError(
            f"access.yaml has unknown keys: {sorted(unknown)}. "
            "A typo here would silently change who can log in, so it is rejected."
        )

    version = data.get("version", 1)
    if version != _SUPPORTED_VERSION:
        raise AccessConfigError(f"unsupported access.yaml version {version!r}")

    emails_raw = data.get("emails") or []
    if not isinstance(emails_raw, list):
        raise AccessConfigError("`emails` must be a list")

    emails: set[str] = set()
    for item in emails_raw:
        if not isinstance(item, str):
            raise AccessConfigError(f"email entry is not a string: {item!r}")
        addr = item.strip().lower()
        if not addr or "@" not in addr:
            raise AccessConfigError(f"not a valid email address: {item!r}")
        emails.add(addr)

    domains_raw = data.get("domains") or []
    if not isinstance(domains_raw, list):
        raise AccessConfigError("`domains` must be a list")
    domains: set[str] = set()
    for item in domains_raw:
        if not isinstance(item, str) or not item.strip().startswith("@"):
            raise AccessConfigError(
                f"domain entry must start with '@': {item!r}"
            )
        domains.add(item.strip().lower())

    if not emails and not domains:
        raise AccessConfigError(
            "access.yaml lists no emails and no domains. Refusing to start: an empty "
            "allow-list is almost always a mistake, not an intention."
        )

    defaults_raw = data.get("defaults") or {}
    if not isinstance(defaults_raw, dict):
        raise AccessConfigError("`defaults` must be a mapping")
    bad_defaults = set(defaults_raw) - _ALLOWED_DEFAULT_KEYS
    if bad_defaults:
        raise AccessConfigError(f"unknown keys in defaults: {sorted(bad_defaults)}")

    overrides_raw = data.get("overrides") or []
    if not isinstance(overrides_raw, list):
        raise AccessConfigError("`overrides` must be a list")

    enabled: dict[str, bool] = {}
    daily: dict[str, int] = {}
    for entry in overrides_raw:
        if not isinstance(entry, dict):
            raise AccessConfigError(f"override entry is not a mapping: {entry!r}")
        bad = set(entry) - _ALLOWED_OVERRIDE_KEYS
        if bad:
            raise AccessConfigError(f"unknown keys in override: {sorted(bad)}")
        addr = str(entry.get("email", "")).strip().lower()
        if not addr or "@" not in addr:
            raise AccessConfigError(f"override needs a valid email: {entry!r}")
        if "enabled" in entry:
            enabled[addr] = bool(entry["enabled"])
        if "daily_asks" in entry:
            value = entry["daily_asks"]
            if not isinstance(value, int) or value < 0:
                raise AccessConfigError(f"daily_asks must be a non-negative int: {entry!r}")
            daily[addr] = value

    return AccessPolicy(
        emails=frozenset(emails),
        domains=frozenset(domains),
        enabled=enabled,
        daily_asks=daily,
        default_daily_asks=int(defaults_raw.get("daily_asks", 200)),
        default_enabled=bool(defaults_raw.get("enabled", True)),
        loaded_at=time.time(),
    )


class AccessControl:


    def __init__(self, path: str, fail_mode: str = "closed", reload_seconds: int = 30) -> None:





        self._path = Path(path)
        self._fail_mode = fail_mode
        self._reload_seconds = reload_seconds
        self._policy: AccessPolicy | None = None
        self._mtime: float = 0.0
        self._lock = threading.Lock()


    def load_or_fail(self) -> None:

        try:
            self._policy = self._read()
            self._mtime = self._current_mtime()
            log.info(
                "access list loaded",
                extra={"fields": {
                    "path": str(self._path),
                    "emails": len(self._policy.emails),
                    "domains": len(self._policy.domains),
                }},
            )
        except AccessConfigError:
            if self._fail_mode == "open":

                log.error(
                    "ACCESS CONFIG INVALID — running OPEN because ACCESS_FAIL_MODE=open. "
                    "This must never be used in production.",
                    extra={"fields": {"path": str(self._path)}},
                )
                self._policy = AccessPolicy(emails=frozenset(), domains=frozenset())
                return
            raise

    def maybe_reload(self) -> None:





        if self._reload_seconds <= 0:
            return
        try:
            mtime = self._current_mtime()
        except OSError:
            return
        if mtime == self._mtime:
            return

        with self._lock:
            if mtime == self._mtime:
                return
            try:
                policy = self._read()
            except AccessConfigError as exc:
                log.error(
                    "access reload failed; keeping the last good list",
                    extra={"fields": {"error": str(exc), "path": str(self._path)}},
                )
                return
            self._policy = policy
            self._mtime = mtime
            log.info(
                "access list reloaded",
                extra={"fields": {
                    "emails": len(policy.emails),
                    "domains": len(policy.domains),
                }},
            )


    @property
    def policy(self) -> AccessPolicy:





        if self._policy is None:
            raise AccessConfigError("access policy was never loaded")
        return self._policy

    def is_allowed(self, email: str) -> bool:






        self.maybe_reload()
        return self.policy.is_allowed(email)

    def quota_for(self, email: str) -> int:

        return self.policy.quota_for(email)


    def _read(self) -> AccessPolicy:





        try:
            raw = self._path.read_text(encoding="utf-8")
        except FileNotFoundError as exc:
            raise AccessConfigError(f"access.yaml not found at {self._path}") from exc
        except OSError as exc:
            raise AccessConfigError(f"cannot read {self._path}: {exc}") from exc
        return parse_access_config(raw)

    def _current_mtime(self) -> float:





        return os.stat(self._path).st_mtime
