# SmartAttend Account Administration

The existing subject demo codes do not identify individual teachers and cannot be migrated into personal accounts. No teacher or administrator accounts are pre-created. Existing student and attendance records are preserved by the automatic, repeatable SQLite migration.

## First Run

1. Set `SMARTATTEND_SECRET_KEY` to a private, stable random value of at least 32 bytes. Keep it outside source control. Without it, the app generates an ephemeral key at startup, which invalidates sessions when the process restarts.
2. Open `http://127.0.0.1:5000/` and select **Administrator**. When no administrator exists, the local first-time setup form asks for your full name, preferred ID, and password twice. The setup route is restricted to localhost by default and becomes unavailable after one account is saved.
3. After setup, sign in from the Administrator Login page. The Admin Dashboard provides teacher management and account settings.

For a local command-line bootstrap instead of the browser setup, run the following from the project directory. The command prompts for the administrator ID, full name, and password twice; password input is hidden.

```powershell
& ".\.venv\Scripts\python.exe" -m flask --app app create-admin
```

`create-admin` is a one-time bootstrap and refuses to create another administrator once one exists.

## Teacher Accounts

From **Manage Teachers** in the Admin Dashboard, add, edit, activate/deactivate, or reset accounts. Each teacher receives a unique ID, one assigned subject, and an administrator-chosen initial password. Passwords require at least 12 characters and are stored as Werkzeug hashes, never displayed afterward.

Teacher management is also available through administrator-authenticated Flask CLI commands:

```powershell
& ".\.venv\Scripts\python.exe" -m flask --app app create-teacher
& ".\.venv\Scripts\python.exe" -m flask --app app list-teachers
& ".\.venv\Scripts\python.exe" -m flask --app app update-teacher
& ".\.venv\Scripts\python.exe" -m flask --app app set-teacher-status
& ".\.venv\Scripts\python.exe" -m flask --app app reset-teacher-password
```

The commands prompt for the administrator ID/password and required values. Deactivating a teacher, changing their name/subject, or resetting their password invalidates their existing sessions. There is no public teacher-registration route.

Teachers select **Teacher** on the common login page, then sign in with their own ID and password. Their assigned subject is loaded from the database; it cannot be selected or changed from a teacher session. Teachers can still choose any subject in the report and eligibility views.

## Run Locally

```powershell
& ".\.venv\Scripts\python.exe" app.py
```

For HTTPS deployments, set `SMARTATTEND_COOKIE_SECURE=1`; leave it unset for local HTTP development. The session cookie is always `HttpOnly` and `SameSite=Lax`.
