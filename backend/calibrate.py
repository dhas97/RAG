"""Score a reviewer-labeled synthetic sample through the normal, metered worker."""

import os, sys, secrets, json, asyncio
from pathlib import Path
from statistics import mean
import httpx


def main():
    rows = json.loads(
        Path(sys.argv[1] if len(sys.argv) > 1 else "review.json").read_text()
    )
    keys = {"correctness", "groundedness", "citations"}
    if not rows or any(
        set(r["human"] or {}) != keys
        or any(v not in (0, 1) for v in r["human"].values())
        for r in rows
    ):
        raise SystemExit(
            "Human review required. Supply binary correctness, groundedness and citations for every row."
        )
    os.environ.update(
        LOCAL_SQLITE="review-" + secrets.token_hex(6) + ".sqlite3",
        SECRET_KEY=secrets.token_hex(32),
        EXTRACTIVE_ONLY="0",
    )
    import worker
    from controls import enqueue
    from pipeline import corpus
    from upgrade import migrate
    from auth import create_user
    from database import run_sync
    from models import Job

    if not os.getenv("GEMINI_API_KEY"):
        raise SystemExit("GEMINI_API_KEY required")
    migrate()
    uid = create_user("reviewer", secrets.token_urlsafe()).id

    async def score():
        async with httpx.AsyncClient(timeout=20) as client:
            await worker.run_one(client)

    agreements = {k: [] for k in keys}
    for n, r in enumerate(rows):
        data = json.dumps([r["question"], r["answer"], r["evidence"]]).encode()
        job = run_sync(enqueue, uid, data, scope=run_sync(corpus, uid))
        asyncio.run(score())
        job = run_sync(lambda s: s.get(Job, job.id))
        if job.state != "done":
            raise SystemExit(f"Judge unavailable for row {n + 1}: {job.state}")
        for k in keys:
            agreements[k].append(job.result[k] == r["human"][k])
    print(
        json.dumps(
            {"n": len(rows), "agreement": {k: mean(v) for k, v in agreements.items()}}
        )
    )


if __name__ == "__main__":
    main()
