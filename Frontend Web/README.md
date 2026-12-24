# VERA frontend

Use the `frontend` branch for website design changes. Commit each requested change separately so it can be reviewed or reverted independently.

## Run the original website

For the [local Linux workspace](../docs/production/LOCAL.md), run
`bash scripts/vera-local.sh` from the repository root on every start.
This launches PostgreSQL and supplies Flask with the saved authentication settings.
Use `python -m flask --app frontend.web_app run --port 8501` only if you configured
the database and authentication secrets separately. Open
[the website](http://127.0.0.1:8501/web/). On Windows, Run-VERA.cmd opens the same
site on a free local port. Flask serves this directory directly.

Register through sign-up.html after installing the [registration routines](../docs/SIGNUP_REGISTRATION.md).
An administrator grants workspace membership. See the [API guide](../docs/B02_API.md)
for PostgreSQL, authentication and evaluation worker setup. With no provider
key, AI review remains unavailable. Open the website through Flask.
