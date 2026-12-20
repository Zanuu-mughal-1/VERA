# VERA frontend

Use the `frontend` branch for website design changes. Commit each requested change separately so it can be reviewed or reverted independently.

## Run the original website

From the repository root, install the dependencies in requirements.txt and run
`python -m flask --app frontend.web_app run --port 8501`. Open
[the website](http://127.0.0.1:8501/web/). On Windows, Run-VERA.cmd opens the same
site on a free local port. Flask serves this directory directly. The previous
analyzer remains at the server root.

- [Quick review](http://127.0.0.1:8501/web/workspace.html#analyze) uses the standalone
  evaluation and export APIs. Choose **Load sample job**, check **Use sample résumés**
  and submit. The default provider is offline. Choosing a cloud provider sends
  input to that provider. Quick review is outside workspace access controls.
  Use synthetic files for local testing. Flask removes temporary uploads after review
  and caches results in the server process.
- [Sign in](http://127.0.0.1:8501/web/sign-in.html) uses existing pilot accounts.
  The authenticated APIs require a migrated PostgreSQL database, DATABASE_URL,
  distinct SESSION_SECRET_KEY and RATE_LIMIT_HMAC_KEY values, and a user with a
  workspace membership. Use HTTPS for secure session cookies. See the
  [API guide](../docs/B02_API.md) for permissions and worker setup.
  An authorized worker must process queued evaluations with the same upload root.
  No self-service registration endpoint exists.
- [Sample workspace](http://127.0.0.1:8501/web/workspace.html?demo=1) keeps its
  local browser data separate from server jobs and applications.
