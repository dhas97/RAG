# Verification record

## FastAPI migration

Run `python -m unittest test_api test_neon_config` from backend. CI creates a PostgreSQL fixture with the pinned earlier release in a disposable virtual environment. The current environment must have no Django package. It runs Alembic twice and verifies the old bearer token, login, document retrieval, vector and job deletion. A second empty database exercises the new schema. See the branch’s GitHub Actions run for current results.

## Historical measurements before ORM replacement

Local Windows, Python 3.13, Node 22. No production data or provider credentials used.

| Check | Observed |
|---|---|
| Original backend | Failed to import pgvector before tests |
| Original and new React builds | Passed after npm ci |
| Headless Chrome, 1280 and 375 px | Sign-in, generated PDF upload, ingestion, keyboard submission, expandable page 1 citation, horizontal fit, deletion and sign-out passed |
| Revised backend | 11 tests passed in 29.08 seconds on SQLite |
| Dependency consistency, Django system checks, Ruff F and E9 | Passed |
| Compose and workflow YAML | Parsed locally. Container execution pending |
| Smoke | Two Uvicorn processes, separate worker, compiled SPA served over loopback, five TXT files, shared sessions, RPM and logout passed |
| Load | 80 requests at concurrency 4, 0 errors, 20.74 requests/s, median 149.8 ms, p95 433.8 ms |
| Retrieval | Mean 3.04 ms across seven local lexical queries. Recall@3 was 4/4 |
| Answerable | Expected substring 4/4, verbatim evidence overlap 4/4, expected source 4/4 |
| Missing evidence | 3/3 abstained, including one document accessible only to another user |

The load mix was 20 document lists, 40 warmed chat requests and 20 distinct questions. The quota boundary test seeded shared events after the timed segment. The fixture is tiny. Grounding checks measure text overlap in extractive mode. These results cannot predict deployed latency, faithfulness, cost or vector quality. Screen readers and representative customer PDFs still need acceptance testing. The benchmark serves compiled assets through FastAPI for the local test. Compose uses Nginx.

Run `python browser_smoke.py` from backend after building frontend. This optional check uses Playwright 1.58 and installed Chrome. PLAYWRIGHT_PYTHON may point to a separate interpreter with Playwright installed. It runs against a fresh local SQLite database.

Unit and integration coverage includes provider accounting and quota delay rounding, outage circuit, worker checkpoint resume, malformed uploads, duplicate keys and jobs, backpressure, dead letters, revocation, owner and content changes, semantic isolation, citation rejection and evaluation authorization. Vector tests use synthetic 768-dimensional embeddings and local cosine. CI repeats the suite with PostgreSQL, performs a 0003 to 0004 rehearsal, builds the containers and checks readiness. No CI result was available in this session.

## Remaining release gates

* Run the workflow on a Docker host, then repeat the migration and isolation checks on a restored copy of the actual database. Verify assignments against a reviewed mapping. Test PDF extraction, parser limits, keyboard controls, mobile layout and TLS through the real proxy.
* From backend after building frontend, run `python benchmark.py --live-quality` with an approved Gemini test key. This uses synthetic content, bills provider calls, evaluates hybrid recall separately from generation and requests asynchronous grounding scores. It skips the timed load phase. Use a dedicated provider project because the local benchmark ledger is separate. Do not mix synthetic and production data.
* Have a human reviewer label a copy of review.json. Replace each null human field with a JSON object containing binary correctness, groundedness and citations. Judge completeness against the question and evidence, support for each claim, and whether each reference supports its claim. A correct abstention with no factual claims passes all three. Run `python calibrate.py reviewed.json` with the approved test key. It reports per-axis agreement. No labels were supplied and no calibration score is claimed. Review disagreements and expand the sample before relying on judge scores.
* Include paraphrases, near misses, negation, misleading instructions, multi-page citations and realistic owner distributions. Measure filtered pgvector recall against exact neighbors, ingestion throughput, cold and warm p95, queue delay and spend under a realistic provider quota. No cross-owner results, duplicate committed chunks or unauthorized reads are acceptable. Set latency, recall, judge-agreement and cost thresholds from representative traffic. Keep semantic caching disabled pending those results.
* Deployment is pending. This workspace had no Docker or WSL installation, reachable local PostgreSQL server, authorized remote host, provider key or legacy database snapshot. No external resources were modified.
