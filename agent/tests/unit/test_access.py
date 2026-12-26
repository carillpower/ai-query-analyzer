# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from __future__ import annotations

import os
import time

import pytest

from app.auth.access import AccessConfigError, AccessControl, parse_access_config

VALID = """
version: 1
emails:
  - analyst@example.com
  - viewer@example.org
  - reviewer@example.net
domains: []
overrides: []
defaults:
  daily_asks: 200
  enabled: true
"""


def test_the_three_named_addresses_are_allowed() -> None:
    policy = parse_access_config(VALID)
    assert policy.is_allowed("analyst@example.com")
    assert policy.is_allowed("viewer@example.org")
    assert policy.is_allowed("reviewer@example.net")


@pytest.mark.parametrize(
    "address",
    ["someone@example.com", "other@example.net", "", "not-an-email", "a@b", None],
)
def test_everything_else_is_denied(address) -> None:
    policy = parse_access_config(VALID)
    assert not policy.is_allowed(address)


def test_matching_is_case_and_whitespace_insensitive() -> None:
    policy = parse_access_config(VALID)
    assert policy.is_allowed("  Analyst@EXAMPLE.COM  ")


def test_empty_list_is_a_hard_error() -> None:

    with pytest.raises(AccessConfigError, match="no emails and no domains"):
        parse_access_config("version: 1\nemails: []\ndomains: []\n")


def test_unknown_key_is_rejected() -> None:

    with pytest.raises(AccessConfigError, match="unknown keys"):
        parse_access_config("version: 1\nemial:\n  - a@example.com\n")


def test_unknown_override_key_is_rejected() -> None:
    with pytest.raises(AccessConfigError, match="unknown keys in override"):
        parse_access_config(VALID + "\n" + "overrides:\n  - email: a@example.com\n    disable: true\n")


def test_malformed_yaml_is_rejected() -> None:
    with pytest.raises(AccessConfigError):
        parse_access_config("version: 1\nemails: [unclosed\n")


def test_unsupported_version_is_rejected() -> None:
    with pytest.raises(AccessConfigError, match="unsupported"):
        parse_access_config("version: 99\nemails:\n  - a@example.com\n")


def test_domain_grant_does_not_match_subdomain() -> None:

    policy = parse_access_config("version: 1\nemails: []\ndomains:\n  - '@example.org'\n")
    assert policy.is_allowed("anyone@example.org")
    assert not policy.is_allowed("anyone@sub.example.org")


def test_domain_entry_must_start_with_at() -> None:
    with pytest.raises(AccessConfigError, match="must start with '@'"):
        parse_access_config("version: 1\nemails: []\ndomains:\n  - example.org\n")


def test_override_disables_an_address() -> None:
    policy = parse_access_config(
        "version: 1\nemails:\n  - a@example.com\noverrides:\n  - email: a@example.com\n    enabled: false\n"
    )
    assert not policy.is_allowed("a@example.com")


def test_override_quota_is_used() -> None:
    policy = parse_access_config(
        "version: 1\nemails:\n  - a@example.com\noverrides:\n  - email: a@example.com\n    daily_asks: 5\n"
    )
    assert policy.quota_for("a@example.com") == 5
    assert policy.quota_for("other@example.net") == 200



def _write(path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


    os.utime(path, (time.time() + 1, time.time() + 1))


def test_missing_file_fails_closed(tmp_path) -> None:
    control = AccessControl(str(tmp_path / "absent.yaml"), fail_mode="closed")
    with pytest.raises(AccessConfigError):
        control.load_or_fail()


def test_open_fail_mode_is_allowed_but_logs(tmp_path) -> None:

    control = AccessControl(str(tmp_path / "absent.yaml"), fail_mode="open")
    control.load_or_fail()
    assert not control.is_allowed("anyone@example.com")


def test_reload_picks_up_a_new_address(tmp_path) -> None:
    path = tmp_path / "access.yaml"
    _write(path, VALID)
    control = AccessControl(str(path), reload_seconds=1)
    control.load_or_fail()
    assert not control.is_allowed("new@example.com")

    _write(path, VALID.replace("domains: []", "domains:\n  - '@example.com'"))
    assert control.is_allowed("new@example.com")


def test_reload_failure_keeps_the_last_good_list(tmp_path) -> None:

    path = tmp_path / "access.yaml"
    _write(path, VALID)
    control = AccessControl(str(path), reload_seconds=1)
    control.load_or_fail()

    _write(path, "version: 1\nemails: [unclosed\n")
    control.maybe_reload()


    assert control.is_allowed("analyst@example.com")
    assert not control.is_allowed("new@example.com")


def test_reload_failure_cannot_widen_access(tmp_path) -> None:

    path = tmp_path / "access.yaml"
    _write(path, VALID)
    control = AccessControl(str(path), reload_seconds=1)
    control.load_or_fail()


    _write(
        path,
        "version: 1\nemails: []\ndomains:\n  - '@example.com'\nwho_can_use_this: everyone\n",
    )
    control.maybe_reload()

    assert not control.is_allowed("new@example.com")

    assert control.is_allowed("analyst@example.com")


def test_domain_only_config_is_valid_and_applies(tmp_path) -> None:

    path = tmp_path / "access.yaml"
    _write(path, VALID)
    control = AccessControl(str(path), reload_seconds=1)
    control.load_or_fail()
    assert not control.is_allowed("new@example.com")

    _write(path, "version: 1\nemails: []\ndomains:\n  - '@example.com'\n")
    control.maybe_reload()
    assert control.is_allowed("new@example.com")
