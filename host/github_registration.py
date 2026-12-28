"""Short registration step for an *already authorized* private Issue router.

The trusted checkout binds origin and the queue branch. Only the two digests
in the approved delivery reference travel to the existing receiver. No grant,
artifact, Issue content, service command, waiting loop or notification here.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

if __package__ in ("", None):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from host.delivery import request_id
from host.once import Stop, decode
from protocol.deploy_protocol import REV, SHA, canonical, matches, need, shape

QUEUE = "refs/heads/delivery-queue"
NUMBER = re.compile(r"[1-9][0-9]{0,19}\Z")


def check_packet(packet):
    need(shape(packet, {"schema", "requestId", "intentSha256"})
         and packet["schema"] == "delivery-reference@1"
         and matches(SHA, packet["requestId"]) and matches(SHA, packet["intentSha256"]),
         "REFERENCE_INVALID")


def approved_reference(env):
    """Check routing only. The original protected resolver must authorize the exact intent."""
    repository, number = env["GITHUB_REPOSITORY_ID"], env["ISSUE_NUMBER"]
    need(env["GITHUB_EVENT_NAME"] == "issues" and env["ISSUE_ACTION"] == "opened"
         and env["PRIVATE_CONTROL"] == "true" and env["GITHUB_REF"].startswith("refs/heads/")
         and env["GITHUB_REF"] != QUEUE and matches(NUMBER, repository) and matches(NUMBER, number),
         "PRIVATE_ISSUE_REQUIRED")
    origin = dict(issuer="github-issue", repositoryId="github:" + repository, eventId=number)
    raw = env["APPROVED_REFERENCE"].encode()
    need(0 < len(raw) <= 1024, "REFERENCE_INVALID")
    packet = decode(raw)
    check_packet(packet)
    need(packet["requestId"] == request_id({"origin": origin}), "ISSUE_BINDING_MISMATCH")
    return packet


def git(*args, data=None):
    # Dedicated checkout of the authorized control revision. Never check out queue contents.
    return subprocess.run(["/usr/bin/git", "-c", "user.name=Delivery registration",
                           "-c", "user.email=registration@example.invalid", *args],
                          input=data, capture_output=True, check=True, timeout=20).stdout


def read_queue():
    git("fetch", "--quiet", "--no-tags", "--depth=1", "origin", QUEUE)
    head = git("rev-parse", "--verify", "FETCH_HEAD^{commit}").decode().strip()
    need(matches(REV, head), "QUEUE_REVISION_INVALID")
    entries = git("ls-tree", head)
    if not entries:  # Operator-provisioned empty root
        return head, None
    need(re.fullmatch(rb"100644 blob (?:[0-9a-f]{40}|[0-9a-f]{64})\trequest\.json\n", entries),
         "QUEUE_TREE_INVALID")
    obj = head + ":request.json"
    need(0 < int(git("cat-file", "-s", obj)) <= 1024, "QUEUE_TREE_INVALID")
    current = decode(git("cat-file", "blob", obj))
    check_packet(current)
    return head, current


def register(packet, acknowledged_parent):
    """Append once above the last independently settled commit. No force or rebasing."""
    check_packet(packet)
    need(matches(REV, acknowledged_parent), "QUEUE_PARENT_INVALID")
    head, current = read_queue()
    if current == packet:
        return "already-registered", head
    need(current is None or current["requestId"] != packet["requestId"], "ORIGINAL_INTENT_CHANGED")
    need(head == acknowledged_parent, "PREVIOUS_REQUEST_UNCONFIRMED")
    blob = git("hash-object", "-w", "--stdin", data=canonical(packet).encode()).strip()
    tree = git("mktree", data=b"100644 blob " + blob + b"\trequest.json\n").decode().strip()
    commit = git("commit-tree", tree, "-p", head, "-m", "Register approved delivery reference").decode().strip()
    need(matches(REV, commit), "QUEUE_REVISION_INVALID")
    try:
        git("push", "--quiet", "--no-follow-tags", "origin", commit + ":" + QUEUE)
    except (OSError, subprocess.SubprocessError):
        # The remote may already have committed this exact packet. Never resend on a lost reply.
        pass
    observed, saved = read_queue()
    need(saved == packet, "REGISTRATION_UNCONFIRMED")
    return ("registered" if observed == commit else "already-registered"), observed


def main():
    try:
        packet = approved_reference(os.environ)
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            status, revision = register(packet, os.environ["ACKNOWLEDGED_PARENT"])
            result = dict(status=status, requestId=packet["requestId"], queueCommit=revision)
            for key, value in result.items():
                output.write(f"{key}={value}\n")
        print(json.dumps(result))
        return 0
    except (KeyError, OSError, Stop, ValueError, subprocess.SubprocessError):
        print("REGISTRATION_UNCONFIRMED", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
