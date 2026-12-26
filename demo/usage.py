"""Summarize a small explicit set of saved synthetic delivery-status@1 documents."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

if __package__ in ("", None):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from demo.smoke import config_json
from protocol.deploy_protocol import CHANGES, SHA, canonical, matches, need, shape

LIMIT = 32
STAGES = ("execution", "observation")
PHASES = ("claimed", "installed", "switched", "observe-only", "accepted", "blocked")
INVALID = "USAGE_INPUT_INVALID"


class Conflict(ValueError):
    pass


def amount(n):
    return type(n) is int and n >= 0


def validated(row):
    # Project only the bounded identity, state and timing fields. Raw observations
    # never appear in this report. Their contents still matter for deduplication.
    need(type(row) is dict and row["schema"] == "delivery-status@1"
         and row["authorizesMutation"] is False and row["phase"] in PHASES
         and row["kind"] in ("application", "executor", *CHANGES)
         and row["selectionState"] in ("current", "superseded", "unconfirmed", "independent")
         and all(matches(SHA, row[key]) for key in ("requestId", "policySha256",
                                                   "artifactSha256", "selectedArtifactSha256")), INVALID)
    stages, total = row["measuredStages"], row["measuredTotal"]
    need(type(stages) is dict and set(stages) <= set(STAGES), INVALID)
    for stage in stages.values():
        need(shape(stage, {"elapsedMs", "calls"}) and amount(stage["elapsedMs"])
             and amount(stage["calls"]) and stage["calls"] > 0, INVALID)
    if stages:
        need(shape(total, {"elapsedMs", "estimatedMicros", "billedMicros", "budgetMicros", "overBudget"})
             and all(amount(total[k]) for k in ("elapsedMs", "budgetMicros", "estimatedMicros"))
             and (total["billedMicros"] is None or amount(total["billedMicros"]))
             and type(total["overBudget"]) is bool
             and total["elapsedMs"] == sum(s["elapsedMs"] for s in stages.values()), INVALID)
    else:
        need(total is None, INVALID)
    return dict(requestId=row["requestId"], kind=row["kind"], policySha256=row["policySha256"],
                recordedPhase=row["phase"], recordedSelection=row["selectionState"],
                stages={s: stages.get(s) for s in STAGES}, recordedUsage=total)


def summarize(records):
    need(type(records) is list and 1 <= len(records) <= LIMIT, INVALID)
    unique, counts, conflicts = {}, Counter(), set()
    for record in records:
        item = validated(record)
        rid = item["requestId"]
        encoded = canonical(record)
        counts[rid] += 1
        if rid in unique and unique[rid][0] != encoded:
            conflicts.add(rid)
        else:
            unique[rid] = (encoded, item)
    if conflicts:
        raise Conflict("USAGE_CONFLICT " + " ".join(sorted(conflicts)))
    rows = [unique[rid][1] for rid in sorted(unique)]
    breakdown = {}
    for name in ("registration", *STAGES):
        # The receiver records no registration runtime. Never fill that gap
        # with queue latency, workflow wall time or an estimated duration.
        samples = [row["stages"][name] for row in rows if row["stages"].get(name) is not None]
        breakdown[name] = dict(measuredRequests=len(samples), missingRequests=len(rows)-len(samples),
                               calls=sum(s["calls"] for s in samples) if samples else None,
                               elapsedMs=sum(s["elapsedMs"] for s in samples) if samples else None)
    totals = [row["recordedUsage"] for row in rows if row["recordedUsage"] is not None]
    return dict(schema="saved-usage@1", authorizesMutation=False, inputs=len(records),
                uniqueRequests=len(rows), duplicateCopies={k: counts[k]-1 for k in sorted(counts) if counts[k] > 1},
                recordedStageSubtotals=breakdown, estimatedRequests=len(totals),
                billedRequests=sum(t["billedMicros"] is not None for t in totals),
                moneyScope="per request in millionths, currency and rate scope unspecified",
                requests=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("documents", type=Path, nargs="+", help="1 to 32 saved synthetic JSON files")
    args = parser.parse_args()
    try:
        need(len(args.documents) <= LIMIT, INVALID)
        result = summarize([config_json(path) for path in args.documents])
    except Conflict as error:
        print(error, file=sys.stderr)
        return 2
    except (OSError, KeyError, ValueError, TypeError, RecursionError):
        print(INVALID, file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
