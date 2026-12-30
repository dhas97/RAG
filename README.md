# Folio

Folio is a private document search and chat application. FastAPI serves the API, a separate Python worker handles ingestion and evaluation, and React runs behind Nginx. PostgreSQL with pgvector stores the application state. SQLAlchemy 2 uses async Psycopg 3 for PostgreSQL and aiosqlite for local checks. Alembic manages the schema. Argon2id protects new passwords. The API and worker have no Django dependency.

**Release status** — See [Operations and migration](OPERATIONS.md) before using existing data. LEGACY_README.md, TECHNICAL_DOCS.md and INTERVIEW_PREP.md describe the old release.

## Free hosted demo

1. Create a fresh [Neon Free](https://neon.com/) project. In Connect, disable connection pooling and copy the direct PostgreSQL URL. Keep this private. Use a separate demo database because the service runs migrations with this account.
2. Push the repository including render.yaml, Dockerfile.free and Dockerfile.free.dockerignore to a GitHub repository you control. Do not commit secrets or database files.
3. In [Render](https://dashboard.render.com/) choose New → Blueprint, connect that repository and verify that the only resource is a Free web service. Set NEON_URL to the URL above, GEMINI_API_KEY to a new key from a billing-disabled Google AI Studio project, and FIRST_PASSWORD to a new random password of at least 16 characters. Render generates SECRET_KEY.
4. Deploy and visit the onrender.com address. Sign in as reader. FIRST_PASSWORD only initializes an empty database. Changing this variable later does not reset an existing password.

No paid API key, standalone worker, Render database or custom domain is needed. The Blueprint enables Gemini embeddings and chat. Keep Google billing disabled. The app's rate limits do not guarantee zero charges on a paid project. Set EXTRACTIVE_ONLY=1 for offline matching and re-upload files when switching back to Gemini. Use small, non-sensitive demo files. Jobs run inside the web service on startup and document activity. Reopen the document list to resume interrupted processing. Expect sleep, cold starts and monthly limits. Stay on both free plans and leave billing disabled. Run python check_free.py from backend after building the frontend to smoke test the single-service layout on SQLite. Add --mock-gemini to test the Gemini path without network calls.

## Local verification without credentials

See [verification results and release gates](VERIFICATION.md) for the measured workload, browser test and evaluation commands.

Use Python 3.13 in a fresh virtual environment and Node 22. From the repository root run the following in PowerShell.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r backend/requirements.txt
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
Set-Location backend
$env:SECRET_KEY = python -c "import secrets; print(secrets.token_hex(32))"
$env:EXTRACTIVE_ONLY = '1'
$env:LOCAL_SQLITE = 'local.sqlite3'
python -m unittest test_api test_neon_config
python benchmark.py
```

The benchmark creates a randomly named, ignored SQLite file with synthetic data, starts two loopback APIs and a worker, verifies the compiled frontend is served, and shuts down the processes. Run it from backend. For an interactive local session initialize with `python upgrade.py --create-user reader`. Start `uvicorn main:app` and `python worker.py` from backend in shells with the same environment. Run `npm run dev` from frontend. Open the Vite URL. Local extractive mode returns matching text verbatim. It skips embedding and generation. Reingest these documents when switching to Gemini.

## Compose

Use a dedicated database. Copy .env.example to .env and backend/.env.example to backend/.env. Generate separate random database passwords and a SECRET_KEY of at least 32 characters. Set GEMINI_API_KEY on the backend or explicitly choose EXTRACTIVE_ONLY=1 for a disposable smoke deployment. Avoid setting LOCAL_SQLITE in Compose. Review model, price and quota settings.

```sh
docker compose config -q
docker compose up --build -d --wait
docker compose run --rm migrate python upgrade.py --create-user reader
docker compose ps
docker compose logs --tail 50 backend worker
```

Open http://127.0.0.1:8080. Only the web proxy publishes a port. Put a trusted TLS terminator in front before any remote access. Run the same creation command with a different username for each private account. No public registration endpoint is exposed.

## API changes

* POST /api/login/ with JSON username and password returns token and expires. Send Authorization with a Bearer token on document, evaluation, chat and logout routes. POST /api/logout/ revokes the token. Legacy cookies are ignored. A refresh clears browser memory and requires login again.
* The five original chat and document routes retain trailing slashes. JSON chat accepts question, top_k (1–20), use_query_transform and evaluate. Generation is non-streaming. History is display-only and limited to 20 exchanges. Requests stand alone.
* Uploads accept one multipart file field named file. The limit is now 10 MiB for PDF or UTF-8 text. Poll the status route or document list. Only completed documents are searchable. The status route adds document fields. Delete still returns 204.
* Optional Idempotency-Key on upload and chat. Key reuse with different content returns 409. Default upload deduplication by owner, filename and content lasts 24 hours. A failed upload can be submitted again. Default chat deduplication uses the scoped request until cache expiry. Concurrent duplicates return 409 with a retry delay.
* Evaluation now returns evaluation_id when passages exist. Poll GET /api/evaluations/{id}/ for state and result. The rubric scores correctness, groundedness and citations. Extractive mode rejects evaluation. The API returns an error string and, for throttling, retry_after and Retry-After. Errors no longer expose upstream messages. Requests require a content length for POST.
* The same-origin client uses /api/ in development and deployment. The former VITE_API_URL setting is unused. No streaming or shared tenant workspace is assumed.

## Administration and verification

Sign in as `reader` on Render and open **Admin → Create invite → Copy link**. Share the link privately. Anyone holding it can claim one account within 24 hours. Only a digest is stored. Revoke pending links in Admin. The default `MAX_USERS` is 10, including the admin. To change the administrator set `ADMIN_USERNAME` to an existing username on the API (the free server defaults to reader). Sign in again after a change.

The dashboard and `/metrics` require the admin bearer session. Refresh for 24-hour traffic, cache, provider estimates and completed evaluation scores, plus current job counts. Evaluation is opt-in and uses additional Gemini quota. A model judge can be wrong. No background judging runs by default.

The migration builds an English GIN full-text index over existing PostgreSQL passages. Plan for a write lock during index creation. SQLite uses BM25Plus. Run `python -m unittest test_api.Contracts.test_ranking_benchmark` from backend for the synthetic lexical benchmark. CI repeats it on PostgreSQL. It compares 80 answerable, 10 missing and 10 private queries with and without CPU reranking. It does not measure generated answer quality. Set `RERANK=1` to enable the experiment.

After pushes to deploy-render, GitHub Actions checks the deployed commit, web page, health, storage readiness and anonymous access restrictions. Run `python backend/production_smoke.py` to repeat against the configured public Render address. Change ORIGIN before deploying a fork. These read-only checks don't call Gemini.
