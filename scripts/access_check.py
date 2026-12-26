# SPDX-License-Identifier: LicenseRef-B-Query-Source-Available-1.0
# Copyright (c) 2026 Shahril Kamaruzzaman
from __future__ import annotations

import argparse
import os
import sys


for _candidate in (os.environ.get("APP_ROOT", "/app"),
                   os.path.dirname(os.path.dirname(os.path.abspath(__file__)))):
    if _candidate and _candidate not in sys.path:
        sys.path.insert(0, _candidate)

from app.auth.access import AccessConfigError, AccessControl

EXPECTED_ALLOWED = (
    "analyst@example.com",
    "viewer@example.org",
    "reviewer@example.net",
)
EXPECTED_DENIED = ("intruder@example.com", "someone@example.net", "", "not-an-email")


def main() -> int:
    parser = argparse.ArgumentParser(description="Check the configured access allow-list.")
    parser.add_argument("--email", help="single address to test")
    parser.add_argument(
        "--path",
        default=os.getenv("ACCESS_CONFIG_PATH", "/etc/agent/access.yaml"),
        help="allow-list path",
    )
    args = parser.parse_args()

    control = AccessControl(args.path, fail_mode="closed", reload_seconds=0)
    try:
        control.load_or_fail()
    except AccessConfigError as exc:
        print(f"FAIL  access.yaml is invalid: {exc}")
        return 1

    if args.email:
        allowed = control.is_allowed(args.email)
        print(f"{'ALLOWED' if allowed else 'DENIED '}  {args.email}")
        return 0

    failures = 0
    print("\nAllow-list checks")
    print("-" * 62)
    for address in EXPECTED_ALLOWED:
        allowed = control.is_allowed(address)
        if not allowed:
            failures += 1
        print(f"  {'PASS' if allowed else 'FAIL':4}  allowed   {address}")

    for address in EXPECTED_DENIED:
        allowed = control.is_allowed(address)

        ok = not allowed
        if not ok:
            failures += 1
        print(f"  {'PASS' if ok else 'FAIL':4}  denied    {address!r}")


    variant = "  Analyst@EXAMPLE.COM  "
    ok = control.is_allowed(variant)
    if not ok:
        failures += 1
    print(f"  {'PASS' if ok else 'FAIL':4}  allowed   {variant!r} (normalisation)")

    total = len(EXPECTED_ALLOWED) + len(EXPECTED_DENIED) + 1
    print(f"\n  {total - failures}/{total} allow-list checks passed\n")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
