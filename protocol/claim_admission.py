"""C: protected admission and outbox on the existing Ledger transaction.

No transport, credentials, price defaults or authority discovery. Installed
readers must independently authenticate policy, billing and capacity. This
candidate recognizes synthetic projections only; no live qualification.
"""
import json

if __package__:
    from .deploy_protocol import KEY, SHA, canonical, digest, matches, need, shape
else:
    from deploy_protocol import KEY, SHA, canonical, digest, matches, need, shape

MAX = 2**53 - 1
INDEPENDENT_PHASES = {"evaluate": "evaluate", "publish-release": "publish"}


def uint(value):
    return type(value) is int and 0 <= value <= MAX


def phase_bucket(environment, phase):
    """Separate release allocations in the existing environment bucket map."""
    need(phase in ("ci", "evaluate", "publish") and matches(KEY, environment), "COST_PHASE_INVALID")
    return digest(["delivery-cost-bucket@1", environment, phase])


def _bucket(target, intent):
    phase = INDEPENDENT_PHASES.get(intent["operation"])
    return phase_bucket(target["environment"], phase) if phase else target["environment"]


def phase_reservation_id(rid, phase):
    return digest(["delivery-phase-cost@1", rid, phase])


def independent_effect_key(target, intent, phase):
    """Same work whether requested independently or after a deployment."""
    key = ["delivery-independent-effect@1", target["target"], target["environment"], release_key(intent), phase]
    if phase == "evaluate":
        evaluation = intent["plan"]["policy"]["evaluation"]
        key.extend([evaluation["providerRef"], evaluation["planSha256"]])
    return digest(key)


def effect_key(target, intent):
    """Logical effect excludes issue/nonce/TTL, proof envelope and budgets."""
    phase = INDEPENDENT_PHASES.get(intent["operation"])
    if phase:
        return independent_effect_key(target, intent, phase)
    p = intent["plan"]
    return digest(["delivery-effect@1", target["target"], target["environment"],
                   intent["generation"], p["expectedActivationSha256"], intent["operation"],
                   p["kind"], intent["artifact"], p["tree"], p["version"],
                   p["configSha256"], p["migrationSha256"]])


def release_key(intent):
    p = intent["plan"]
    return digest(["delivery-budget-release@1", intent["artifact"], p["tree"], p["version"]])


def estimate_job(duration_seconds, sku, executed, rates):
    if type(executed) is not bool or type(sku) is not str or type(rates) is not dict:
        return None
    if not executed:
        return 0 if duration_seconds is None else None
    if not uint(duration_seconds) or not uint(rates.get(sku)):
        return None
    value = max(1, (duration_seconds + 59) // 60) * rates[sku]
    return value if uint(value) else None


def capacity_ok(capacity, *, now, target, intent):
    """F oracle generalized with explicit IO/inode headroom, no defaults."""
    if not shape(capacity, {"profileRef", "sample", "limits", "demand", "evidenceSha256"}):
        return False
    if capacity["profileRef"] != target["capacityRef"] or not matches(SHA, capacity["evidenceSha256"]):
        return False
    s, l, d = capacity["sample"], capacity["limits"], capacity["demand"]
    sf = {"at", "cpuBusyPermille", "ioBusyPermille", "availableMemory", "availableDisk",
          "availableInodes", "activeJobs", "queueDepth"}
    lf = {"maxAge", "maxCpuBusyPermille", "maxIOBusyPermille", "memoryFloor", "diskFloor",
          "inodeFloor", "maxJobs", "maxQueueDepth"}
    df = {"peakMemory", "peakDisk", "peakInodes"}
    if not (shape(s, sf | {"target", "generation", "activationSha256", "trusted"})
            and shape(l, lf) and shape(d, df) and uint(now)
            and s["trusted"] is True and s["target"] == target["target"]
            and uint(s["generation"]) and s["generation"] == intent["generation"]
            and s["activationSha256"] == intent["plan"]["expectedActivationSha256"]
            and all(uint(s[k]) for k in sf) and all(uint(l[k]) for k in lf)
            and all(uint(d[k]) for k in df) and all(s[k] <= 1000 for k in ("cpuBusyPermille", "ioBusyPermille"))
            and all(l[k] <= 1000 for k in ("maxCpuBusyPermille", "maxIOBusyPermille"))
            and 0 <= now - s["at"] <= l["maxAge"]):
        return False
    return (s["cpuBusyPermille"] <= l["maxCpuBusyPermille"] and
            s["ioBusyPermille"] <= l["maxIOBusyPermille"] and
            s["availableMemory"] >= l["memoryFloor"] + d["peakMemory"] and
            s["availableDisk"] >= l["diskFloor"] + d["peakDisk"] and
            s["availableInodes"] >= l["inodeFloor"] + d["peakInodes"] and
            s["activeJobs"] + 1 <= l["maxJobs"] and s["queueDepth"] <= l["maxQueueDepth"])


def admission_binding(target, intent, rid):
    return {"requestId": rid, "intentSha256": digest(intent), "target": target["target"],
            "manifestDigest": intent["manifestDigest"], "generation": intent["generation"],
            "effectKey": effect_key(target, intent), "phase": INDEPENDENT_PHASES.get(intent["operation"], "host-effect")}


def _counts(value, buckets):
    return type(value) is dict and set(value) == set(buckets) and all(uint(x) for x in value.values())


def _ordered_ids(ids):
    return (type(ids) is list and len(ids) <= 10000 and all(matches(KEY, x) for x in ids)
            and ids == sorted(set(ids)))


def validate_paid(target, intent, cost, now):
    fields = {"kind", "proofSha256", "worstMicros", "policy", "billing"}
    need(shape(cost, fields) and cost["kind"] == "paid" and matches(SHA, cost["proofSha256"])
         and uint(cost["worstMicros"]) and cost["worstMicros"] > 0, "PAID_COST_UNPROVEN")
    need(cost["worstMicros"] <= intent["plan"]["policy"]["budgetMicros"], "SIGNED_EFFECT_BUDGET_EXHAUSTED")
    p, b = cost["policy"], cost["billing"]
    pf = {"scope", "period", "periodStart", "periodEnd", "currency", "revision", "release",
          "accountCap", "releaseCap", "bucketCaps", "billingMaxAge"}
    bf = {"scope", "period", "release", "policyRevision", "at", "trusted", "reconciled", "unknownUnbounded",
          "providerHeadroom", "accountSettledGross", "releaseSettledGross",
          "accountBillingIds", "releaseBillingIds", "evidenceSha256"}
    nums = {"periodStart", "periodEnd", "revision", "accountCap", "releaseCap", "billingMaxAge"}
    need(shape(p, pf) and all(matches(KEY, p[k]) for k in ("scope", "period", "currency"))
         and p["scope"] == target["costScopeRef"] and p["release"] == release_key(intent)
         and all(uint(p[k]) for k in nums) and p["periodStart"] <= now < p["periodEnd"]
         and type(p["bucketCaps"]) is dict and 0 < len(p["bucketCaps"]) <= 64
         and all(matches(KEY, k) and uint(v) for k, v in p["bucketCaps"].items())
         and _bucket(target, intent) in p["bucketCaps"]
         and sum(p["bucketCaps"].values()) <= p["releaseCap"], "BUDGET_POLICY_UNKNOWN")
    need(shape(b, bf) and all(b[k] == p[k] for k in ("scope", "period", "release"))
         and uint(b["policyRevision"]) and b["policyRevision"] == p["revision"]
         and b["trusted"] is True and b["reconciled"] is True and b["unknownUnbounded"] is False
         and all(uint(b[k]) for k in ("at", "providerHeadroom", "accountSettledGross"))
         and 0 <= now - b["at"] <= p["billingMaxAge"]
         and p["periodStart"] <= b["at"] < p["periodEnd"]
         and _counts(b["releaseSettledGross"], p["bucketCaps"])
         and _ordered_ids(b["accountBillingIds"]) and _ordered_ids(b["releaseBillingIds"])
         and matches(SHA, b["evidenceSha256"]), "BILLING_UNKNOWN")
    return p, b


def init_schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS effect_claims (
        request TEXT PRIMARY KEY, effect_key TEXT NOT NULL UNIQUE, admission TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS resource_claims (
        resource TEXT PRIMARY KEY, request TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS cost_reservations (
        request TEXT PRIMARY KEY, scope TEXT NOT NULL, period TEXT NOT NULL, release_id TEXT NOT NULL,
        bucket TEXT NOT NULL, currency TEXT NOT NULL, reserved INTEGER NOT NULL, billing_id TEXT, billed_period TEXT,
        billed INTEGER, settlement TEXT, UNIQUE(scope,billing_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS cost_account (
        scope TEXT NOT NULL, period TEXT NOT NULL, policy TEXT NOT NULL, billing_at INTEGER NOT NULL,
        settled INTEGER NOT NULL, PRIMARY KEY(scope,period))""")
    db.execute("""CREATE TABLE IF NOT EXISTS cost_release (
        scope TEXT NOT NULL, release_id TEXT NOT NULL, policy TEXT NOT NULL, billing_at INTEGER NOT NULL,
        settled TEXT NOT NULL, PRIMARY KEY(scope,release_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS phase_outbox (
        event_id TEXT PRIMARY KEY,request TEXT NOT NULL,phase TEXT NOT NULL,payload TEXT NOT NULL,
        attempted INTEGER NOT NULL DEFAULT 0,acknowledgment TEXT)""")


def _policy_rows(db, p, b):
    account = {k: p[k] for k in ("scope", "period", "periodStart", "periodEnd", "currency", "revision",
                                 "accountCap", "billingMaxAge")}
    release = {k: p[k] for k in ("scope", "release", "currency", "revision", "releaseCap", "bucketCaps")}
    for row in db.execute("SELECT period,policy FROM cost_account WHERE scope=?", (p["scope"],)):
        prev = json.loads(row["policy"])
        need(prev["currency"] == p["currency"], "BUDGET_SCOPE_CHANGED")
        if row["period"] != p["period"]:
            need(p["periodStart"] >= prev["periodEnd"] or p["periodEnd"] <= prev["periodStart"],
                 "BUDGET_PERIOD_OVERLAP")
    prior = db.execute("SELECT policy,billing_at,settled FROM cost_account WHERE scope=? AND period=?",
                       (p["scope"],p["period"])).fetchone()
    if prior:
        prev = json.loads(prior["policy"])
        need(all(prev[k] == account[k] for k in ("periodStart","periodEnd","currency"))
             and account["revision"] >= prev["revision"]
             and (account["revision"] != prev["revision"] or account == prev)
             and b["at"] >= prior["billing_at"] and b["accountSettledGross"] >= prior["settled"],
             "ACCOUNT_POLICY_OR_BILLING_REGRESSED")
    prior = db.execute("SELECT policy,billing_at,settled FROM cost_release WHERE scope=? AND release_id=?",
                       (p["scope"],p["release"])).fetchone()
    if prior:
        prev = json.loads(prior["policy"])
        old = json.loads(prior["settled"])
        need(prev["currency"] == release["currency"] and release["revision"] >= prev["revision"]
             and (release["revision"] != prev["revision"] or release == prev)
             and set(old) <= set(b["releaseSettledGross"])
             and all(b["releaseSettledGross"][k] >= old[k] for k in old)
             and b["at"] >= prior["billing_at"], "RELEASE_POLICY_OR_BILLING_REGRESSED")
    return account, release


def _sum_open(rows):
    total = sum(row["reserved"] for row in rows)
    need(uint(total), "BUDGET_OVERFLOW")
    return total


def _budget_snapshot(db, target, intent, cost, now):
    """Check one billing snapshot against both policy revisions and all open commitments."""
    need(uint(now), "BUDGET_POLICY_UNKNOWN")
    p, b = validate_paid(target, intent, cost, now)
    account, release = _policy_rows(db,p,b)
    scope, period, release_id, bucket = p["scope"],p["period"],p["release"],_bucket(target, intent)
    # Provider aggregate includes these independently identified settlements once;
    # compare all local receipts for its account period and entire release.
    account_paid = list(db.execute("SELECT billing_id,billed FROM cost_reservations WHERE scope=? AND billed_period=? AND settlement IS NOT NULL",
                                   (scope,period)))
    release_paid = list(db.execute("SELECT billing_id,billed,bucket FROM cost_reservations WHERE scope=? AND release_id=? AND settlement IS NOT NULL",
                                   (scope,release_id)))
    need({x["billing_id"] for x in account_paid} <= set(b["accountBillingIds"]) and
         {x["billing_id"] for x in release_paid} <= set(b["releaseBillingIds"]) and
         sum(x["billed"] for x in account_paid) <= b["accountSettledGross"]
         and all(x["bucket"] in b["releaseSettledGross"] for x in release_paid)
         and all(sum(x["billed"] for x in release_paid if x["bucket"] == k) <= v
                 for k,v in b["releaseSettledGross"].items()), "BILLING_RECONCILIATION_REQUIRED")
    pending = list(db.execute("SELECT release_id,bucket,reserved FROM cost_reservations WHERE scope=? AND settlement IS NULL", (scope,)))
    account_open = _sum_open(pending)
    release_open = _sum_open(x for x in pending if x["release_id"] == release_id)
    bucket_open = _sum_open(x for x in pending if x["release_id"] == release_id and x["bucket"] == bucket)
    actual = b["releaseSettledGross"]
    balances = dict(providerRemainingMicros=b["providerHeadroom"] - account_open,
                    accountRemainingMicros=p["accountCap"] - b["accountSettledGross"] - account_open,
                    releaseRemainingMicros=p["releaseCap"] - sum(actual.values()) - release_open,
                    bucketRemainingMicros=p["bucketCaps"][bucket] - actual[bucket] - bucket_open)
    remaining = min(balances.values())
    view = dict(scope=scope, period=period, release=release_id, bucket=bucket, currency=p["currency"],
                revision=p["revision"], accountReservedMicros=account_open, releaseReservedMicros=release_open,
                bucketReservedMicros=bucket_open, remainingMicros=remaining, worstMicros=cost["worstMicros"],
                eligible=cost["worstMicros"] <= remaining, authorizesMutation=False, **balances)
    return view, account, release, b


def preview_budget(db, target, intent, cost, now):
    """Read a consistent paid-cost projection. The real claim always recomputes it."""
    own_snapshot = not db.in_transaction
    if own_snapshot:
        db.execute("BEGIN")
    try:
        return _budget_snapshot(db, target, intent, cost, now)[0]
    finally:
        if own_snapshot:
            db.rollback()


def _save_budget(db, account, release, billing):
    db.execute("INSERT OR REPLACE INTO cost_account VALUES (?,?,?,?,?)",
               (account["scope"], account["period"], canonical(account), billing["at"], billing["accountSettledGross"]))
    db.execute("INSERT OR REPLACE INTO cost_release VALUES (?,?,?,?,?)",
               (release["scope"], release["release"], canonical(release), billing["at"],
                canonical(billing["releaseSettledGross"])))


def register_budget(db, target, intent, cost, now, *, authorize):
    """Record an approved revision in its own Ledger.write(), even when it reduces headroom below zero.

    The installed verifier checks the exact projection against prior independent
    approval locally. This never claims work, reserves money or edits the intent.
    """
    need(db.in_transaction, "ADMISSION_TRANSACTION_REQUIRED")
    snapshot = canonical([target, intent, cost])
    need(callable(authorize) and authorize(*json.loads(snapshot)) is True, "BUDGET_APPROVAL_REQUIRED")
    view, account, release, billing = _budget_snapshot(db, *json.loads(snapshot), now)
    _save_budget(db, account, release, billing)
    return view


def reserve(db, target, intent, rid, cost, now):
    need(db.in_transaction, "ADMISSION_TRANSACTION_REQUIRED")
    view, account, release, billing = _budget_snapshot(db, target, intent, cost, now)
    need(view["eligible"], "BUDGET_EXHAUSTED")
    _save_budget(db, account, release, billing)
    db.execute("""INSERT INTO cost_reservations (request,scope,period,release_id,bucket,currency,reserved)
                VALUES (?,?,?,?,?,?,?)""", (rid, view["scope"], view["period"], view["release"], view["bucket"],
                                            view["currency"], view["worstMicros"]))


def first_claim(db, target, intent, rid, admission, now):
    need(db.in_transaction, "ADMISSION_TRANSACTION_REQUIRED")
    expected = admission_binding(target,intent,rid)
    need(shape(admission, set(expected) | {"schema","namespace","capacity","cost"})
         and admission["schema"] == "delivery-admission@1" and admission["namespace"] == "synthetic-fixture"
         and canonical({k:admission[k] for k in expected}) == canonical(expected),
         "CURRENT_ADMISSION_REQUIRED")
    need(capacity_ok(admission["capacity"], now=now,target=target,intent=intent),"CAPACITY_UNCONFIRMED")
    need(not db.execute("SELECT 1 FROM effect_claims WHERE effect_key=?", (expected["effectKey"],)).fetchone(),
         "EFFECT_ALREADY_CLAIMED")
    if intent["operation"] in INDEPENDENT_PHASES:
        # Existing paid phases are keyed by their original deployment. Keep
        # that key intact and compare the frozen candidate, even after billing.
        phase = expected["phase"]
        for prior_id, raw in db.execute("SELECT id,intent FROM requests WHERE target=? AND switched=1",
                                        (target["target"],)):
            prior = json.loads(raw)
            if (prior.get("plan", {}).get("schema") == "delivery-plan@2"
                    and independent_effect_key(target, prior, phase) == expected["effectKey"]):
                need(not db.execute("SELECT 1 FROM effect_claims WHERE request=?",
                                    (phase_reservation_id(prior_id, phase),)).fetchone(), "EFFECT_ALREADY_CLAIMED")
    for resource in target["resourceRefs"]:
        need(not db.execute("SELECT 1 FROM resource_claims WHERE resource=?", (resource,)).fetchone(),
             "CONFLICT_RESOURCE_UNRESOLVED")
    cost = admission["cost"]
    if shape(cost,{"kind","proofSha256","worstMicros"}) and cost["kind"] == "no-cost":
        need(matches(SHA,cost["proofSha256"]) and type(cost["worstMicros"]) is int and cost["worstMicros"] == 0,
             "COST_UNPROVEN")
    else:
        reserve(db,target,intent,rid,cost,now)
    if intent["operation"] in INDEPENDENT_PHASES:
        admission = dict(admission, claimedAt=now)
    db.execute("INSERT INTO effect_claims VALUES (?,?,?)", (rid,expected["effectKey"],canonical(admission)))
    for resource in target["resourceRefs"]:
        db.execute("INSERT INTO resource_claims VALUES (?,?)", (resource,rid))


def phase_event(db, target, rid, phase, evidence):
    need(db.in_transaction, "OUTBOX_TRANSACTION_REQUIRED")
    record = dict(schema="delivery-phase-event@1", requestId=rid, target=target["target"],
                  manifestDigest=digest(target), phase=phase, evidenceSha256=digest(evidence))
    eid=digest(record)
    db.execute("INSERT OR IGNORE INTO phase_outbox(event_id,request,phase,payload) VALUES (?,?,?,?)",
               (eid,rid,phase,canonical(record)))


def settle_resources(db, rid):
    need(db.in_transaction, "ADMISSION_TRANSACTION_REQUIRED")
    db.execute("DELETE FROM resource_claims WHERE request=?", (rid,))


def cost_view(db, rid):
    r=db.execute("SELECT * FROM cost_reservations WHERE request=?",(rid,)).fetchone()
    if r is None:
        return None
    return dict(scope=r["scope"], period=r["period"], release=r["release_id"], bucket=r["bucket"], currency=r["currency"],
                reservedMicros=r["reserved"] if r["settlement"] is None else 0,
                originalReservationMicros=r["reserved"], billedMicros=r["billed"], billedPeriod=r["billed_period"],
                state="unsettled" if r["settlement"] is None else "settled",
                overReservation=(r["billed"] > r["reserved"] if r["billed"] is not None else None))


def settle_cost(db, rid, receipt):
    need(db.in_transaction, "ADMISSION_TRANSACTION_REQUIRED")
    r=db.execute("SELECT * FROM cost_reservations WHERE request=?",(rid,)).fetchone()
    fields={"schema","requestId","scope","billingId","billingPeriod","billedMicros","evidenceSha256","namespace","final","currency"}
    need(r is not None and shape(receipt,fields) and receipt["schema"]=="delivery-cost-settlement@1"
         and receipt["requestId"]==rid and receipt["scope"]==r["scope"] and receipt["currency"]==r["currency"]
         and all(matches(KEY,receipt[k]) for k in ("billingId","billingPeriod"))
         and uint(receipt["billedMicros"]) and matches(SHA,receipt["evidenceSha256"])
         and receipt["namespace"]=="synthetic-fixture" and receipt["final"] is True,"BILLING_SETTLEMENT_UNPROVEN")
    raw=canonical(receipt)
    if r["settlement"] is not None:
        need(r["settlement"]==raw,"BILLING_SETTLEMENT_CHANGED")
        return cost_view(db,rid)
    need(not db.execute("SELECT 1 FROM cost_reservations WHERE scope=? AND billing_id=?",
                        (r["scope"],receipt["billingId"])).fetchone(),"BILLING_ID_ALREADY_USED")
    db.execute("UPDATE cost_reservations SET billing_id=?,billed_period=?,billed=?,settlement=? WHERE request=?",
               (receipt["billingId"],receipt["billingPeriod"],receipt["billedMicros"],raw,rid))
    return cost_view(db,rid)
