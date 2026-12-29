# FreshTrack

FreshTrack is a local food inventory web app built as a final-year university project. A household can share selected groceries while each person keeps a personal inventory. Dates drive the dashboard, alerts and ingredient picker.

## Quick start

Use Python 3.12 and a terminal in this folder. The first installation needs access to the Python package index. The app includes its own browser assets and runs locally after installation.

**Windows** — Run `setup.bat` to create a virtual environment, install the dependencies and start FreshTrack. For manual setup, use PowerShell.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run.py
```

**macOS and Linux** — Use a shell with Python 3.12 available.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python run.py
```

Open [FreshTrack locally](http://127.0.0.1:5000). Register with fictional details for a demo. Stop the app with Ctrl+C. On Windows, use `.\.venv\Scripts\python.exe` in place of `python` in the commands below unless the environment is active.

Both `python run.py` and `python app.py` start the same loopback-only app, create missing tables and run a single background scheduler. Starting via `flask run` bypasses this initialization.

## Try the shared kitchen

For a ready-made demo, stop the app and run `python sample_data.py` **before registering anyone**. The script prompts for a new demo-only password of at least 12 characters. It creates two fictional accounts in an empty default SQLite database and refuses populated databases. It leaves existing records intact.

1. Start FreshTrack again and sign in as `demo_owner`. Review Spinach and Tomatoes in the shared kitchen. Rice is private.
2. Use a separate browser profile to sign in as `demo_member` with the same demo password. Open the spinach notification to see the shared group. The owner retains editing rights.
3. As the owner, open **Recipe Ideas**, select ingredients and generate two suggestions. FreshTrack picks two of four local templates and fills them with the selected ingredients and pantry extras. Recent ingredient selections appear in the sidebar. This feature uses no AI model, network API or key.

## How it works

- Flask-Login handles sessions. Werkzeug hashes passwords. Flask-WTF protects form and recipe submissions.
- Flask-SQLAlchemy maps users, products, groups, memberships, notifications, mail logs and recipe history. Personal inventory supports photos, quantities, prices, storage locations, search and expiry filters.
- Jinja, Bootstrap, JavaScript and Chart.js render the dashboard. Members see shared products ordered by expiry. Leaving a group makes that member’s items private again.
- Creating or editing an item refreshes alerts. APScheduler also checks at startup and every 12 hours while the process runs. Each recipient gets one current alert per item, expiry date and state. The window includes today through seven days ahead. Past dates count as expired.
- Reading an alert preserves delivery state. A failed email can be retried on the next check. A manual test sends a separate digest of currently due items. The unread badge refreshes every minute.

## Local configuration

No configuration file is required. To override defaults, copy `.env.example` to `.env` in this directory. Environment variables take precedence. Keep local credentials, the database, uploads and invite codes private.

| Setting | Behavior |
| --- | --- |
| `FRESHTRACK_DATABASE_URL` | Defaults to `sqlite:///freshtrack.db`, stored in `instance/`. |
| `FRESHTRACK_SECRET_KEY` | Defaults to a fresh random key each launch, which invalidates previous sessions. For persistent local sessions, set a private random value generated with `python -c "import secrets; print(secrets.token_urlsafe(48))"`. |
| `FRESHTRACK_MAIL_ENABLED` | Defaults to false. Each user must also opt in under **My Profile**. |
| `FRESHTRACK_MAIL_SERVER`, `FRESHTRACK_MAIL_PORT`, `FRESHTRACK_MAIL_USE_TLS` | SMTP host, port and STARTTLS choice. Port 587 and TLS are the defaults. |
| `FRESHTRACK_MAIL_DEFAULT_SENDER`, `FRESHTRACK_MAIL_USERNAME`, `FRESHTRACK_MAIL_PASSWORD` | Set the sender explicitly. Supply both credentials if the SMTP service needs authentication. |

To test email locally, use a local SMTP capture service, match its port and TLS settings, restart FreshTrack, save the profile preference and choose **Send test reminder**. At least one visible item must be due or expired. The app records submission status. Server acceptance cannot confirm inbox delivery.

### Optional MySQL setup

Create an empty MySQL database using `utf8mb4` and a dedicated account with table creation and normal read/write permissions limited to that database. Set `FRESHTRACK_DATABASE_URL` using the form `mysql+pymysql://USER:PASSWORD@HOST:3306/DATABASE?charset=utf8mb4`. Replace the placeholders locally and URL-encode special characters in credentials. Restart the app. The MySQL command-line client is unnecessary for normal startup.

The ORM defines the schema. `schema.sql` is a generated MySQL reference. Regenerate it with `python export_schema.py` after model changes. Startup creates missing tables and does not migrate existing tables. Use a fresh database for this version.

## Verification

Run these commands inside the virtual environment.

```sh
python -m pip check
python -m unittest discover -s tests -v
```

The suite uses in-memory SQLite, temporary private photo storage and a mocked mail transport. It covers both launcher paths, sign-in and CSRF forms, inventory changes, membership and sharing, notification routing, expiry boundaries, delivery retries, recipe history, demo data safeguards and MySQL schema generation. It requires no running server or external accounts.

## Scope and credits

This is a single-process local project. The scheduler stops with the app. SMTP runs synchronously and large inventories can slow refreshes. Uploaded photos are stored under `instance/uploads/`. Replaced files may remain there. No automatic migration from an earlier database or production deployment configuration is supplied. Recipe ideas are generic suggestions and do not evaluate dietary suitability.

Frontend distributions are bundled locally with their original licenses. See [Bootstrap 5.3.8](static/vendor/bootstrap/LICENSE), [Bootstrap Icons 1.13.1](static/vendor/bootstrap-icons/LICENSE) and [Chart.js 4.5.1](static/vendor/chart.js/LICENSE.md).
