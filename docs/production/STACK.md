# Runtime and verification

| Component | Evidence and dependency |
| --- | --- |
| Web | Flask, plain HTML, CSS and JavaScript. Serve through Flask for API access. Use the pinned environment from the deployment when reproducing results. Repository dependencies in requirements.txt use minimum versions. |
| Persistence | SQLAlchemy, psycopg, PostgreSQL, Alembic, database roles and security functions. Core and registration have separate migration instructions in docs/B02_API.md and docs/SIGNUP_REGISTRATION.md. Verify against an isolated PostgreSQL database. |
| Jobs | Run the evaluation worker alongside Flask with access to the same private upload storage and database. Monitor queue latency and terminal failures. |
| Documents | PyMuPDF, python-docx and openpyxl. Exercise real PDF and DOCX uploads, malformed files and downloaded spreadsheet contents. |
| AI | OpenAI and Anthropic clients, separate optional retrieval flags. No model inference or paid requests needed for contract tests. |
| Local readiness | At audit time the effective database URL, session secret and both provider keys were empty. Neither psql nor Docker was on PATH. Browser tests require a browser runtime. No secrets belong in the inventory. |
| Regression baseline | Before these changes, 325 non-PostgreSQL tests passed, four skipped and seven failed. One sample digest and six worker logging assertions need investigation. 27 PostgreSQL tests were excluded. The 36 analyzer regression tests passed with test fixtures. |
