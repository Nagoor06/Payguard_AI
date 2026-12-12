"""Exploratory invoice triage. Features are frozen at issue time, never at settlement."""

from collections import defaultdict, deque
from datetime import date
from statistics import mean

from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss

GRACE = 3
MIN_TRAIN = 40
MIN_TEST = 10


def observations(records):
    invoices = sorted(
        (r for r in records if r["kind"] == "invoice"), key=lambda x: (x["issued"], x["id"])
    )
    settled = sorted(
        ((r["payments"][0]["paid_on"], r["id"], r) for r in invoices if r["balance"] == 0)
    )
    history = defaultdict(lambda: deque(maxlen=12))
    pos = 0
    rows = []
    for inv in invoices:
        while pos < len(settled) and settled[pos][0] < inv["issued"]:
            paid, _, old = settled[pos]
            lag = (date.fromisoformat(paid) - date.fromisoformat(old["due"])).days
            history[old["party"].casefold()].append(max(0, lag))
            pos += 1
        prior = history[inv["party"].casefold()]
        if len(prior) < 3:
            continue
        late = sum(n > GRACE for n in prior)
        paid = inv["payments"][0]["paid_on"] if not inv["balance"] else None
        y = (
            int((date.fromisoformat(paid) - date.fromisoformat(inv["due"])).days > GRACE)
            if paid
            else None
        )
        clipped = mean(min(30, d) for d in prior)
        # Only two inputs. No identity, names, invoice amounts or future activity.
        rows.append(
            dict(
                id=inv["id"],
                issued=inv["issued"],
                paid=paid,
                y=y,
                x=[late / len(prior), clipped / 7],
                prior=len(prior),
                delayed=late,
                mean_days=round(clipped, 1),
                overdue=bool(inv["late"]),
            )
        )
    return rows


def fit(rows):
    return LogisticRegression(C=2.0, max_iter=200).fit(
        [r["x"] for r in rows], [r["y"] for r in rows]
    )


def score(data):
    rows = observations(data["records"])
    known = [r for r in rows if r["paid"]]
    base = {
        "as_of": data["today"],
        "revision": data["profile"]["revision"],
        "target_days": GRACE,
        "available": False,
        "scores": [],
        "eligible": len(known),
    }
    if len(known) < MIN_TRAIN + MIN_TEST:
        return base
    cutoff = known[(len(known) * 4) // 5]["issued"]
    train = [r for r in known if r["paid"] < cutoff]
    test = [r for r in known if r["issued"] >= cutoff]
    if (
        len(train) < MIN_TRAIN
        or len(test) < MIN_TEST
        or min(sum(r["y"] == y for r in train) for y in [0, 1]) < 5
    ):
        return base
    # Freeze all coefficients and the naive reference rate before the validation period.
    model = fit(train)
    labels = [r["y"] for r in test]
    ref = mean(r["y"] for r in train)
    pred = model.predict_proba([r["x"] for r in test])[:, 1]
    metrics = {
        "train": len(train),
        "test": len(test),
        "cutoff": cutoff,
        "brier": round(float(brier_score_loss(labels, pred)), 4),
        "baseline": round(float(brier_score_loss(labels, [ref] * len(test))), 4),
    }
    # Score each current invoice with only outcomes available before that invoice was issued.
    scores = []
    fitted = {}
    for r in rows:
        if r["paid"] or r["overdue"]:
            continue
        past = [a for a in known if a["paid"] < r["issued"]]
        if len(past) < MIN_TRAIN or min(sum(a["y"] == y for a in past) for y in [0, 1]) < 5:
            continue
        if r["issued"] not in fitted:
            fitted[r["issued"]] = fit(past)
        pipeline = fitted[r["issued"]]
        p = float(pipeline.predict_proba([r["x"]])[0, 1])
        scores.append(
            {
                **{key: r[key] for key in ["id", "prior", "delayed", "mean_days"]},
                "training": len(past),
                "score": round(p * 100),
            }
        )
    return {
        **base,
        "available": True,
        "metrics": metrics,
        "scores": sorted(scores, key=lambda r: -r["score"]),
    }
