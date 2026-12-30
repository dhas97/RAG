"""Compare lexical retrieval with the optional coverage reranker in a rolled-back fixture."""

import json, statistics, time
from pathlib import Path
from database import Session, sqlite
from models import User, Document, DocumentChunk
from pipeline import retrieve


def compare():
    dataset = json.loads(Path(__file__).with_name("retrieval_cases.json").read_text())
    with Session() as s:
        reader = User(username="bench-reader", password="!")
        other = User(username="bench-other", password="!")
        s.add_all([reader, other])
        s.flush()
        cases = []

        def seed(owner, name, content):
            doc = Document(owner_id=owner.id, name=name, status="done")
            s.add(DocumentChunk(document=doc, text=content, chunk_index=0))

        for item in dataset["sources"]:
            seed(reader, item["id"], item["text"])
            cases.extend((q, item["id"], item["answer"]) for q in item["queries"])
        for title in dataset["private"]:
            seed(other, title, title + " is restricted.")
        s.flush()
        results = {}
        for enabled in (False, True):
            durations = []
            ranks = []
            for q, target, answer in cases:
                start = time.perf_counter()
                hits = retrieve(s, reader.id, q, None, 3, enabled)
                durations.append(1000 * (time.perf_counter() - start))
                assert all(c.document.owner_id == reader.id for c in hits)
                ranks.append(
                    next(
                        (
                            i
                            for i, c in enumerate(hits, 1)
                            if c.document.name == target and answer in c.text
                        ),
                        0,
                    )
                )
            for title in dataset["private"]:
                assert not retrieve(
                    s, reader.id, "What is the " + title + "?", None, 3, enabled
                )
            empty = sum(
                not retrieve(s, reader.id, q, None, 3, enabled)
                for q in dataset["missing"]
            )
            results["reranked" if enabled else "baseline"] = dict(
                queries=len(ranks),
                top1=ranks.count(1),
                recall3=sum(bool(r) for r in ranks) / len(ranks),
                mrr3=round(statistics.mean(1 / r if r else 0 for r in ranks), 4),
                median_ms=round(statistics.median(durations), 3),
                empty_on_missing=empty,
                private_blocked=len(dataset["private"]),
            )
        print(
            "RANKING",
            "sqlite" if sqlite else "postgres",
            json.dumps(results),
            flush=True,
        )
        return results
