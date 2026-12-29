# Folio

Folio is a private document search and chat application. FastAPI serves the API, a separate Python worker handles ingestion and evaluation, and React runs behind Nginx. PostgreSQL with pgvector stores the application state. Django supplies the ORM, migrations and password verification.

**Release status** — Local two-process API and worker smoke tests passed with SQLite and extractive answers. Deployment requires the PostgreSQL rehearsal, provider validation and an authorized host. Read [Operations and migration](OPERATIONS.md) before using existing data. LEGACY_README.md, TECHNICAL_DOCS.md and INTERVIEW_PREP.md describe the old release.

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
python manage.py test
python benchmark.py
```

The benchmark creates a randomly named, ignored SQLite file with synthetic data, starts two loopback APIs and a worker, verifies the compiled frontend is served, and shuts down the processes. Run it from backend. For an interactive local session initialize with `python manage.py migrate --run-syncdb`, then `python manage.py createsuperuser`. Start `uvicorn main:app` and `python worker.py` from backend in shells with the same environment. Run `npm run dev` from frontend. Open the Vite URL. Local extractive mode returns matching text verbatim. It skips embedding and generation. Reingest these documents when switching to Gemini.

## Compose

Use a dedicated database. Copy .env.example to .env and backend/.env.example to backend/.env. Generate separate random database passwords and a SECRET_KEY of at least 32 characters. Set GEMINI_API_KEY on the backend or explicitly choose EXTRACTIVE_ONLY=1 for a disposable smoke deployment. Avoid setting LOCAL_SQLITE in Compose. Review model, price and quota settings.

```sh
docker compose config -q
docker compose up --build -d --wait
docker compose run --rm migrate python manage.py createsuperuser
docker compose ps
docker compose logs --tail 50 backend worker
```

Open http://127.0.0.1:8080. Only the web proxy publishes a port. Put a trusted TLS terminator in front before any remote access. The bootstrap account is for administration. Provision ordinary accounts through the restricted migration container, using Django's create_user and an interactive password prompt. No public registration endpoint is exposed.

## API changes

* POST /api/login/ with JSON username and password returns token and expires. Send Authorization with a Bearer token on document, evaluation, chat and logout routes. POST /api/logout/ revokes the token. Legacy cookies are ignored. A refresh clears browser memory and requires login again.
* The five original chat and document routes retain trailing slashes. JSON chat accepts question, top_k (1–20), use_query_transform and evaluate. Generation is non-streaming. History is display-only and limited to 20 exchanges. Requests stand alone.
* Uploads accept one multipart file field named file. The limit is now 10 MiB for PDF or UTF-8 text. Poll the status route or document list. Only completed documents are searchable. The status route adds document fields. Delete still returns 204.
* Optional Idempotency-Key on upload and chat. Key reuse with different content returns 409. Default upload deduplication by owner, filename and content lasts 24 hours. A failed upload can be submitted again. Default chat deduplication uses the scoped request until cache expiry. Concurrent duplicates return 409 with a retry delay.
* Evaluation now returns evaluation_id when passages exist. Poll GET /api/evaluations/{id}/ for state and result. The rubric scores correctness, groundedness and citations. Extractive mode rejects evaluation. The API returns an error string and, for throttling, retry_after and Retry-After. Errors no longer expose upstream messages. Requests require a content length for POST.
* The same-origin client uses /api/ in development and deployment. The former VITE_API_URL setting is unused. No streaming or shared tenant workspace is assumed.
