"""Offline projection of an existing native Stage readback; never authorize activation."""

from __future__ import annotations

import argparse
import json
import re
import sys
from typing import Any

_FIELDS = {
    "schema", "tag", "registrySha256", "created", "issue",
    "phase", "code", "stage", "stageAccepted", "time",
}
_HEX64 = re.compile(r"[0-9a-f]{64}\Z")
_VERSION = re.compile(r"v(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\Z")
_UTC = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z\Z")
_APPLIED_CODE = "HOSTED_ALREADY_APPLIED"
_AWAITING_CODE = "HOSTED_STAGE_ACCEPTANCE_REQUIRED"


class ReceiptError(ValueError):
    """Stable rejection for malformed, inconsistent, or unobserved records."""


def _utc(value: Any) -> bool:
    if not isinstance(value, str) or _UTC.fullmatch(value) is None:
        return False
    try:
        from datetime import datetime
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").strftime("%Y-%m-%dT%H:%M:%SZ") == value
    except ValueError:
        return False


def _identity(value: Any, version: str) -> bool:
    return (isinstance(value, dict) and set(value) == {"version", "archiveSha256"}
            and value.get("version") == version
            and isinstance(value.get("archiveSha256"), str)
            and _HEX64.fullmatch(value["archiveSha256"]) is not None)


def observed_release(expected, actual, roles):
    """Do all and only the target's configured components report the pinned archive?"""
    return (isinstance(roles, tuple) and bool(roles)
            and all(type(role) is str and role for role in roles)
            and len(set(roles)) == len(roles)
            and isinstance(expected, dict) and isinstance(expected.get("version"), str)
            and _VERSION.fullmatch("v" + expected["version"]) is not None
            and _identity(expected, expected["version"])
            and isinstance(actual, dict) and set(actual) == set(roles)
            and all(actual[role] == expected for role in roles))


def public_receipt(record: object) -> dict[str, object]:
    """Validate a `last-request.json` readback and return only public fields.

    A receipt is accepted only when the exact Stage release pair is observed
    and the release tool reports either successful acceptance or the explicit
    pending-acceptance state. This function does not trust caller assertions
    about production, database contents, login, or delivery.
    """
    if not isinstance(record, dict) or set(record) != _FIELDS:
        raise ReceiptError("RECEIPT_INVALID")
    tag = record.get("tag")
    if (record.get("schema") != "fundlix-stage-trigger@1"
            or not isinstance(tag, str) or _VERSION.fullmatch(tag) is None
            or not isinstance(record.get("registrySha256"), str)
            or _HEX64.fullmatch(record["registrySha256"]) is None
            or type(record.get("issue")) is not int or not 0 < record["issue"] < 2**53
            or not _utc(record.get("created")) or not _utc(record.get("time"))):
        raise ReceiptError("RECEIPT_INVALID")

    stage = record.get("stage")
    if not isinstance(stage, dict) or set(stage) != {"state", "code", "next", "expected", "actual"}:
        raise ReceiptError("STAGE_OBSERVATION_REQUIRED")
    if not _identity(stage.get("expected"), tag[1:]):
        raise ReceiptError("STAGE_IDENTITY_MISMATCH")
    actual = stage.get("actual")
    if not observed_release(stage["expected"], actual, ("web", "worker")):
        raise ReceiptError("STAGE_IDENTITY_MISMATCH")

    state = stage.get("state")
    code = stage.get("code")
    accepted = record.get("stageAccepted")
    if type(accepted) is not bool or record.get("code") != code:
        raise ReceiptError("STAGE_OBSERVATION_REQUIRED")
    if state == "applied":
        if record.get("phase") not in ("readback", "no-apply") or code != _APPLIED_CODE or accepted is not True:
            raise ReceiptError("STAGE_OBSERVATION_REQUIRED")
    elif state == "awaiting-acceptance":
        if record.get("phase") not in ("readback", "no-apply") or code != _AWAITING_CODE or accepted is not False:
            raise ReceiptError("STAGE_OBSERVATION_REQUIRED")
    else:
        raise ReceiptError("STAGE_OBSERVATION_REQUIRED")

    # No untrusted nested payload or production fields cross this boundary.
    return {
        "schema": "fundlix-public-stage-receipt@1",
        "issue": record["issue"],
        "tag": tag,
        "version": stage["expected"]["version"],
        "archiveSha256": stage["expected"]["archiveSha256"],
        "registrySha256": record["registrySha256"],
        "phase": record["phase"],
        "stageState": state,
        "stageAccepted": accepted,
        "code": code,
        "time": record["time"],
    }


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    value: dict[str, object] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate key")
        value[key] = item
    return value


def bound_projection(record, *, issue, tag, archive_sha256, registry_sha256):
    """Compare the native redacted result with the *independently* registered release."""
    row = public_receipt(record)
    if (type(issue) is not int or row["issue"] != issue or row["tag"] != tag
            or row["archiveSha256"] != archive_sha256 or row["registrySha256"] != registry_sha256):
        raise ReceiptError("RELEASE_REGISTRATION_MISMATCH")
    return row


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--issue", required=True, type=int)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--archive-sha256", required=True)
    parser.add_argument("--registry-sha256", required=True)
    args = parser.parse_args()
    try:
        raw = sys.stdin.buffer.read(16385)
        if len(raw) > 16384:
            raise ReceiptError("RECEIPT_INVALID")
        record = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
        projected = bound_projection(record, **vars(args))
    except (UnicodeError, json.JSONDecodeError, ValueError, TypeError, RecursionError):
        # Never include input, parser details, nested values, or exception text.
        sys.stdout.write('{"code":"RECEIPT_REJECTED","schema":"fundlix-public-stage-receipt-error@1"}\n')
        return 2
    sys.stdout.write(json.dumps(projected, sort_keys=True, separators=(",", ":")) + "\n")
    return 0 if projected["stageAccepted"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
