"""Read a protected planned request without creating state, activating or probing a service."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from host.delivery import Delivery
from host.once import Stop, private_dir, protected_file, read_record
from protocol.deploy_protocol import Ledger, SHA, manifest, matches, need


def read_status(state, rid):
    need(matches(SHA, rid), "REQUEST_ID_INVALID")
    home = private_dir(Path(os.path.abspath(state)))
    target = read_record(home / "target.json")
    manifest(target)
    path = home / "ledger.sqlite3"
    with protected_file(path), closing(Ledger(path, read_only=True)) as ledger:
        receiver = Delivery(ledger, target, authorize=lambda *_: False)
        return receiver.status(rid)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True, help="private directory containing target.json and ledger.sqlite3")
    parser.add_argument("--request", required=True, help="original request ID")
    args = parser.parse_args()
    try:
        print(json.dumps(read_status(args.state, args.request), indent=2))
    except (OSError, KeyError, TypeError, ValueError, Stop, sqlite3.Error):
        print("REQUEST_READBACK_UNAVAILABLE", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
