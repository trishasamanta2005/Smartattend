import os
import re
import secrets
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta, timezone

import click
from flask import Flask, abort, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

try:
    import psycopg2
    import psycopg2.extras
    PSYCOPG2_AVAILABLE = True
except ImportError:
    psycopg2 = None
    PSYCOPG2_AVAILABLE = False

if PSYCOPG2_AVAILABLE:
    DBIntegrityError = (sqlite3.IntegrityError, psycopg2.IntegrityError)
else:
    DBIntegrityError = (sqlite3.IntegrityError,)

app = Flask(__name__)
app.secret_key = os.environ.get("SMARTATTEND_SECRET_KEY") or secrets.token_hex(32)
app.config.update(
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("SMARTATTEND_COOKIE_SECURE", "").lower()
    in {"1", "true", "yes"},
)
app.config["DATABASE"] = os.environ.get(
    "SMARTATTEND_DATABASE", os.path.join(app.instance_path, "smartattend.db")
)

SUBJECTS = (
    "Data Structures and Algorithms (DSA)",
    "Economics for Engineers",
    "Discrete Mathematics",
    "Computer Organization",
    "Digital Electronics",
)

POSTGRES_SCHEMA = """
CREATE EXTENSION IF NOT EXISTS citext;

CREATE TABLE IF NOT EXISTS students (
    id SERIAL PRIMARY KEY,
    full_name CITEXT NOT NULL,
    registration_number CITEXT NOT NULL UNIQUE,
    roll_number TEXT NOT NULL,
    class_name TEXT NOT NULL,
    section TEXT NOT NULL,
    registered_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS attendance_sessions (
    id SERIAL PRIMARY KEY,
    subject TEXT NOT NULL,
    attendance_date TEXT NOT NULL,
    period INTEGER NOT NULL CHECK (period > 0),
    teacher_name TEXT NOT NULL,
    teacher_subject TEXT NOT NULL,
    teacher_id TEXT,
    status TEXT NOT NULL DEFAULT 'conducted'
        CHECK (status IN ('conducted', 'cancelled')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (subject, attendance_date, period)
);

CREATE TABLE IF NOT EXISTS attendance_records (
    attendance_session_id INTEGER NOT NULL,
    student_id INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('present', 'absent')),
    PRIMARY KEY (attendance_session_id, student_id),
    FOREIGN KEY (attendance_session_id)
        REFERENCES attendance_sessions (id) ON DELETE CASCADE,
    FOREIGN KEY (student_id)
        REFERENCES students (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS teacher_accounts (
    teacher_id CITEXT PRIMARY KEY,
    full_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    subject TEXT NOT NULL CHECK (subject IN (
        'Data Structures and Algorithms (DSA)',
        'Economics for Engineers',
        'Discrete Mathematics',
        'Computer Organization',
        'Digital Electronics'
    )),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    auth_version INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS administrator_accounts (
    admin_id CITEXT PRIMARY KEY,
    full_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    auth_version INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_single_administrator
ON administrator_accounts ((true));

CREATE TABLE IF NOT EXISTS attendance_correction_history (
    id SERIAL PRIMARY KEY,
    student_id INTEGER NOT NULL,
    student_name TEXT NOT NULL,
    registration_number TEXT NOT NULL,
    subject TEXT NOT NULL,
    attendance_session_id INTEGER NOT NULL,
    attendance_date TEXT NOT NULL,
    period INTEGER NOT NULL,
    previous_status TEXT NOT NULL CHECK (previous_status IN ('present', 'absent')),
    new_status TEXT NOT NULL CHECK (new_status IN ('present', 'absent')),
    teacher_id TEXT NOT NULL,
    teacher_name TEXT NOT NULL,
    changed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_correction_history_subject_date
ON attendance_correction_history (subject, attendance_date, changed_at);

CREATE INDEX IF NOT EXISTS idx_correction_history_student
ON attendance_correction_history (student_id, attendance_date);

CREATE INDEX IF NOT EXISTS idx_correction_history_teacher
ON attendance_correction_history (teacher_id, changed_at);

CREATE OR REPLACE FUNCTION prevent_correction_history_modification()
RETURNS TRIGGER AS $$
BEGIN
    RAISE EXCEPTION 'Attendance correction history is immutable';
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS prevent_correction_history_update ON attendance_correction_history;
CREATE TRIGGER prevent_correction_history_update
BEFORE UPDATE ON attendance_correction_history
FOR EACH ROW EXECUTE FUNCTION prevent_correction_history_modification();

DROP TRIGGER IF EXISTS prevent_correction_history_delete ON attendance_correction_history;
CREATE TRIGGER prevent_correction_history_delete
BEFORE DELETE ON attendance_correction_history
FOR EACH ROW EXECUTE FUNCTION prevent_correction_history_modification();
"""


class PostgresCursorWrapper:
    def __init__(self, cursor):
        self.cursor = cursor

    def fetchone(self):
        return self.cursor.fetchone()

    def fetchall(self):
        return self.cursor.fetchall()

    @property
    def rowcount(self):
        return self.cursor.rowcount

    def __iter__(self):
        return iter(self.cursor)


class PostgresConnectionWrapper:
    def __init__(self, raw_conn):
        self.raw_conn = raw_conn

    def _adapt_sql(self, sql):
        sql = sql.replace("strftime('%Y-%m-%dT%H:%M:%fZ', 'now')", "CURRENT_TIMESTAMP::text")
        sql = sql.replace("datetime(updated_at)", "updated_at")
        sql = re.sub(r'\bLIKE\s+(\%s|\?)\s+COLLATE\s+NOCASE\b', r'ILIKE \1', sql, flags=re.IGNORECASE)
        sql = re.sub(r'\bCOLLATE\s+NOCASE\b', '', sql, flags=re.IGNORECASE)
        sql = sql.replace("?", "%s")
        return sql

    def execute(self, sql, parameters=None):
        if sql.strip().upper() == "BEGIN IMMEDIATE":
            return self
        adapted = self._adapt_sql(sql)
        cursor = self.raw_conn.cursor()
        if parameters:
            cursor.execute(adapted, parameters)
        else:
            cursor.execute(adapted)
        return PostgresCursorWrapper(cursor)

    def commit(self):
        self.raw_conn.commit()

    def rollback(self):
        self.raw_conn.rollback()

    def close(self):
        self.raw_conn.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_type is None:
            self.commit()
        else:
            self.rollback()


def get_db_connection():
    db_url = os.environ.get("DATABASE_URL")
    if db_url and PSYCOPG2_AVAILABLE:
        if db_url.startswith("postgres://"):
            db_url = db_url.replace("postgres://", "postgresql://", 1)
        raw_conn = psycopg2.connect(db_url, cursor_factory=psycopg2.extras.DictCursor)
        return PostgresConnectionWrapper(raw_conn)

    connection = sqlite3.connect(app.config["DATABASE"])
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def init_db():
    if os.environ.get("DATABASE_URL") and PSYCOPG2_AVAILABLE:
        with closing(get_db_connection()) as connection:
            connection.execute(POSTGRES_SCHEMA)
            connection.commit()
        return

    os.makedirs(app.instance_path, exist_ok=True)
    with closing(get_db_connection()) as connection:
        connection.execute("BEGIN IMMEDIATE")
        try:
            connection.execute(
                """
            CREATE TABLE IF NOT EXISTS students (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name TEXT NOT NULL,
                registration_number TEXT NOT NULL COLLATE NOCASE UNIQUE,
                roll_number TEXT NOT NULL,
                class_name TEXT NOT NULL,
                section TEXT NOT NULL,
                registered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
            )
            connection.execute(
                """
            CREATE TABLE IF NOT EXISTS attendance_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                subject TEXT NOT NULL,
                attendance_date TEXT NOT NULL,
                period INTEGER NOT NULL CHECK (period > 0),
                teacher_name TEXT NOT NULL,
                teacher_subject TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'conducted'
                    CHECK (status IN ('conducted', 'cancelled')),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE (subject, attendance_date, period)
            )
            """
            )
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(attendance_sessions)")
            }
            if "teacher_id" not in columns:
                connection.execute(
                    "ALTER TABLE attendance_sessions ADD COLUMN teacher_id TEXT"
                )
            connection.execute(
                """
            CREATE TABLE IF NOT EXISTS attendance_records (
                attendance_session_id INTEGER NOT NULL,
                student_id INTEGER NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('present', 'absent')),
                PRIMARY KEY (attendance_session_id, student_id),
                FOREIGN KEY (attendance_session_id)
                    REFERENCES attendance_sessions (id) ON DELETE CASCADE,
                FOREIGN KEY (student_id)
                    REFERENCES students (id) ON DELETE CASCADE
            )
            """
            )
            connection.execute(
                """
            CREATE TABLE IF NOT EXISTS teacher_accounts (
                teacher_id TEXT PRIMARY KEY COLLATE NOCASE,
                full_name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                subject TEXT NOT NULL CHECK (subject IN (
                    'Data Structures and Algorithms (DSA)',
                    'Economics for Engineers',
                    'Discrete Mathematics',
                    'Computer Organization',
                    'Digital Electronics'
                )),
                is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
                auth_version INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
            )
            connection.execute(
                """
            CREATE TABLE IF NOT EXISTS administrator_accounts (
                admin_id TEXT PRIMARY KEY COLLATE NOCASE,
                full_name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
            )
            connection.execute(
                """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_single_administrator
            ON administrator_accounts ((1))
            """
            )
            administrator_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(administrator_accounts)")
            }
            if "auth_version" not in administrator_columns:
                connection.execute(
                    """
                    ALTER TABLE administrator_accounts
                    ADD COLUMN auth_version INTEGER NOT NULL DEFAULT 0
                    """
                )
            connection.execute(
                """
            CREATE TABLE IF NOT EXISTS attendance_correction_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id INTEGER NOT NULL,
                student_name TEXT NOT NULL,
                registration_number TEXT NOT NULL,
                subject TEXT NOT NULL,
                attendance_session_id INTEGER NOT NULL,
                attendance_date TEXT NOT NULL,
                period INTEGER NOT NULL,
                previous_status TEXT NOT NULL CHECK (previous_status IN ('present', 'absent')),
                new_status TEXT NOT NULL CHECK (new_status IN ('present', 'absent')),
                teacher_id TEXT NOT NULL,
                teacher_name TEXT NOT NULL,
                changed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
            )
            connection.execute(
                """
            CREATE INDEX IF NOT EXISTS idx_correction_history_subject_date
            ON attendance_correction_history (subject, attendance_date, changed_at)
            """
            )
            connection.execute(
                """
            CREATE INDEX IF NOT EXISTS idx_correction_history_student
            ON attendance_correction_history (student_id, attendance_date)
            """
            )
            connection.execute(
                """
            CREATE INDEX IF NOT EXISTS idx_correction_history_teacher
            ON attendance_correction_history (teacher_id, changed_at)
            """
            )
            connection.execute(
                """
            CREATE TRIGGER IF NOT EXISTS prevent_correction_history_update
            BEFORE UPDATE ON attendance_correction_history
            BEGIN
                SELECT RAISE(ABORT, 'Attendance correction history is immutable');
            END
            """
            )
            connection.execute(
                """
            CREATE TRIGGER IF NOT EXISTS prevent_correction_history_delete
            BEFORE DELETE ON attendance_correction_history
            BEGIN
                SELECT RAISE(ABORT, 'Attendance correction history is immutable');
            END
            """
            )
            connection.commit()
        except Exception:
            connection.rollback()
            raise


def get_current_teacher():
    teacher_id = session.get("teacher_id")
    if not teacher_id:
        return None

    with closing(get_db_connection()) as connection:
        teacher = connection.execute(
            """
            SELECT teacher_id, full_name, subject, is_active, auth_version
            FROM teacher_accounts WHERE teacher_id = ? COLLATE NOCASE
            """,
            (teacher_id,),
        ).fetchone()

    if (
        teacher is None
        or not teacher["is_active"]
        or teacher["auth_version"] != session.get("auth_version")
    ):
        session.clear()
        return None
    return teacher


def get_current_admin():
    admin_id = session.get("admin_id")
    if not admin_id:
        return None

    with closing(get_db_connection()) as connection:
        administrator = connection.execute(
            """
            SELECT admin_id, full_name, password_hash, is_active, auth_version
            FROM administrator_accounts WHERE admin_id = ? COLLATE NOCASE
            """,
            (admin_id,),
        ).fetchone()

    if (
        administrator is None
        or not administrator["is_active"]
        or administrator["auth_version"] != session.get("admin_auth_version")
    ):
        session.clear()
        return None
    return administrator


def valid_account_id(account_id):
    return bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,49}", account_id))


def csrf_token():
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def validate_csrf_token():
    token = request.form.get("csrf_token", "")
    expected = session.get("_csrf_token", "")
    if not token or not expected or not secrets.compare_digest(token, expected):
        abort(400)


@app.context_processor
def inject_csrf_token():
    return {"csrf_token": csrf_token}


def prompt_teacher_password():
    password = click.prompt("Password", hide_input=True, confirmation_prompt=True)
    if len(password) < 12:
        raise click.ClickException("Passwords must be at least 12 characters long.")
    return password


def authenticate_cli_admin():
    admin_id = click.prompt("Administrator ID").strip()
    password = click.prompt("Administrator password", hide_input=True)
    with closing(get_db_connection()) as connection:
        administrator = connection.execute(
            """
            SELECT password_hash FROM administrator_accounts
            WHERE admin_id = ? COLLATE NOCASE AND is_active = 1
            """,
            (admin_id,),
        ).fetchone()
    if administrator is None or not check_password_hash(
        administrator["password_hash"], password
    ):
        raise click.ClickException("Administrator ID or password is incorrect.")


@app.cli.command("create-admin")
def create_admin_command():
    """Create the initial administrator account; only allowed before one exists."""
    with closing(get_db_connection()) as connection:
        existing_admins = connection.execute(
            "SELECT COUNT(*) FROM administrator_accounts"
        ).fetchone()[0]
    if existing_admins:
        raise click.ClickException(
            "An administrator already exists; bootstrap is available only once."
        )

    admin_id = click.prompt("Administrator ID or username").strip()
    full_name = click.prompt("Full name").strip()
    if not admin_id or not full_name:
        raise click.ClickException("Administrator ID and full name are required.")
    password_hash = generate_password_hash(prompt_teacher_password())
    with closing(get_db_connection()) as connection:
        connection.execute("BEGIN IMMEDIATE")
        try:
            if connection.execute(
                "SELECT COUNT(*) FROM administrator_accounts"
            ).fetchone()[0]:
                raise click.ClickException(
                    "An administrator already exists; bootstrap is available only once."
                )
            connection.execute(
                """
                INSERT INTO administrator_accounts (admin_id, full_name, password_hash)
                VALUES (?, ?, ?)
                """,
                (admin_id, full_name, password_hash),
            )
            connection.commit()
        except Exception:
            connection.rollback()
            raise
    click.echo(f"Initial administrator account created for {admin_id}.")


@app.cli.command("create-teacher")
def create_teacher_command():
    """Create a teacher account after administrator authentication."""
    authenticate_cli_admin()
    teacher_id = click.prompt("Teacher ID or username").strip()
    full_name = click.prompt("Full name").strip()
    subject = click.prompt("Assigned subject", type=click.Choice(list(SUBJECTS)))
    if not teacher_id or not full_name:
        raise click.ClickException("Teacher ID and full name are required.")

    password_hash = generate_password_hash(prompt_teacher_password())
    try:
        with closing(get_db_connection()) as connection:
            connection.execute(
                """
                INSERT INTO teacher_accounts (teacher_id, full_name, password_hash, subject)
                VALUES (?, ?, ?, ?)
                """,
                (teacher_id, full_name, password_hash, subject),
            )
            connection.commit()
    except DBIntegrityError as error:
        raise click.ClickException("That teacher ID is already in use.") from error
    click.echo(f"Teacher account created for {teacher_id}.")


@app.cli.command("list-teachers")
def list_teachers_command():
    """List teacher accounts without exposing password data."""
    authenticate_cli_admin()
    with closing(get_db_connection()) as connection:
        teachers = connection.execute(
            """
            SELECT teacher_id, full_name, subject, is_active
            FROM teacher_accounts ORDER BY teacher_id COLLATE NOCASE
            """
        ).fetchall()
    for teacher in teachers:
        state = "active" if teacher["is_active"] else "inactive"
        click.echo(
            f"{teacher['teacher_id']} | {teacher['full_name']} | "
            f"{teacher['subject']} | {state}"
        )


@app.cli.command("set-teacher-status")
def set_teacher_status_command():
    """Activate or deactivate a teacher and invalidate existing sessions."""
    authenticate_cli_admin()
    teacher_id = click.prompt("Teacher ID or username").strip()
    is_active = click.prompt(
        "Account status", type=click.Choice(["active", "inactive"])
    ) == "active"
    with closing(get_db_connection()) as connection:
        result = connection.execute(
            """
            UPDATE teacher_accounts
            SET is_active = ?, auth_version = auth_version + 1,
                updated_at = CURRENT_TIMESTAMP
            WHERE teacher_id = ? COLLATE NOCASE
            """,
            (int(is_active), teacher_id),
        )
        connection.commit()
    if not result.rowcount:
        raise click.ClickException("Teacher account not found.")
    click.echo(f"Teacher account {teacher_id} set to {'active' if is_active else 'inactive'}.")


@app.cli.command("reset-teacher-password")
def reset_teacher_password_command():
    """Reset a teacher password and invalidate existing sessions."""
    authenticate_cli_admin()
    teacher_id = click.prompt("Teacher ID or username").strip()
    password_hash = generate_password_hash(prompt_teacher_password())
    with closing(get_db_connection()) as connection:
        result = connection.execute(
            """
            UPDATE teacher_accounts
            SET password_hash = ?, auth_version = auth_version + 1,
                updated_at = CURRENT_TIMESTAMP
            WHERE teacher_id = ? COLLATE NOCASE
            """,
            (password_hash, teacher_id),
        )
        connection.commit()
    if not result.rowcount:
        raise click.ClickException("Teacher account not found.")
    click.echo(f"Password reset for {teacher_id}.")


@app.cli.command("update-teacher")
def update_teacher_command():
    """Update a teacher name or subject and invalidate existing sessions."""
    authenticate_cli_admin()
    teacher_id = click.prompt("Teacher ID or username").strip()
    full_name = click.prompt("Full name").strip()
    subject = click.prompt("Assigned subject", type=click.Choice(list(SUBJECTS)))
    if not full_name:
        raise click.ClickException("Full name is required.")
    with closing(get_db_connection()) as connection:
        result = connection.execute(
            """
            UPDATE teacher_accounts
            SET full_name = ?, subject = ?, auth_version = auth_version + 1,
                updated_at = CURRENT_TIMESTAMP
            WHERE teacher_id = ? COLLATE NOCASE
            """,
            (full_name, subject, teacher_id),
        )
        connection.commit()
    if not result.rowcount:
        raise click.ClickException("Teacher account not found.")
    click.echo(f"Teacher account {teacher_id} updated.")


def read_student_form(form):
    return {
        "full_name": " ".join(form.get("full_name", "").split()),
        "registration_number": form.get("registration_number", "").strip().upper(),
        "roll_number": form.get("roll_number", "").strip(),
        "class_name": form.get("class_name", "").strip(),
        "section": form.get("section", "").strip(),
    }


def validate_student(student):
    fields = {
        "full_name": ("Full name", 120),
        "registration_number": ("Registration number", 50),
        "roll_number": ("Roll number", 30),
        "class_name": ("Class", 50),
        "section": ("Section", 30),
    }
    for field, (label, max_length) in fields.items():
        if not student[field]:
            return f"{label} is required."
        if len(student[field]) > max_length:
            return f"{label} must be {max_length} characters or fewer."
    return None


def get_student(student_id):
    with closing(get_db_connection()) as connection:
        return connection.execute(
            "SELECT * FROM students WHERE id = ?", (student_id,)
        ).fetchone()


def get_exam_eligibility(subject, search_term=""):
    with closing(get_db_connection()) as connection:
        conducted_classes = connection.execute(
            """
            SELECT COUNT(*) FROM attendance_sessions
            WHERE subject = ? AND status = 'conducted'
            """,
            (subject,),
        ).fetchone()[0]
        attendance_rows = connection.execute(
            """
            SELECT students.id, students.full_name, students.registration_number,
                students.roll_number,
                COALESCE(attendance.classes_attended, 0) AS classes_attended,
                COALESCE(attendance.classes_absent, 0) AS classes_absent
            FROM students
            LEFT JOIN (
                SELECT records.student_id,
                    SUM(CASE WHEN records.status = 'present' THEN 1 ELSE 0 END)
                        AS classes_attended,
                    SUM(CASE WHEN records.status = 'absent' THEN 1 ELSE 0 END)
                        AS classes_absent
                FROM attendance_records AS records
                JOIN attendance_sessions AS sessions
                    ON sessions.id = records.attendance_session_id
                WHERE sessions.subject = ? AND sessions.status = 'conducted'
                GROUP BY records.student_id
            ) AS attendance ON attendance.student_id = students.id
            ORDER BY students.full_name COLLATE NOCASE, students.id
            """,
            (subject,),
        ).fetchall()

    students = []
    summary = {
        "total_students": len(attendance_rows),
        "eligible_students": 0,
        "not_eligible_students": 0,
        "no_attendance_data": 0,
    }
    search_value = search_term.casefold()

    for row in attendance_rows:
        student = dict(row)
        if conducted_classes == 0:
            student["attendance_percentage"] = None
            student["eligibility_status"] = "No Attendance Data"
            summary["no_attendance_data"] += 1
        else:
            student["attendance_percentage"] = round(
                student["classes_attended"] * 100 / conducted_classes, 2
            )
            if student["classes_attended"] * 100 >= conducted_classes * 75:
                student["eligibility_status"] = "Eligible"
                summary["eligible_students"] += 1
            else:
                student["eligibility_status"] = "Not Eligible"
                summary["not_eligible_students"] += 1

        if not search_value or any(
            search_value in str(student[field]).casefold()
            for field in ("full_name", "registration_number", "roll_number")
        ):
            students.append(student)

    return conducted_classes, summary, students


def get_dashboard_statistics():
    with closing(get_db_connection()) as connection:
        total_students = connection.execute(
            "SELECT COUNT(*) FROM students"
        ).fetchone()[0]
        classes_conducted = connection.execute(
            "SELECT COUNT(*) FROM attendance_sessions WHERE status = 'conducted'"
        ).fetchone()[0]
        students_below_75 = connection.execute(
            """
            SELECT COUNT(DISTINCT student_id) FROM (
                SELECT students.id AS student_id, subject_sessions.subject
                FROM students
                CROSS JOIN (
                    SELECT subject, COUNT(*) AS conducted_classes
                    FROM attendance_sessions
                    WHERE status = 'conducted'
                    GROUP BY subject
                ) AS subject_sessions
                LEFT JOIN attendance_sessions AS sessions
                    ON sessions.subject = subject_sessions.subject
                    AND sessions.status = 'conducted'
                LEFT JOIN attendance_records AS records
                    ON records.attendance_session_id = sessions.id
                    AND records.student_id = students.id
                GROUP BY students.id, subject_sessions.subject,
                    subject_sessions.conducted_classes
                HAVING SUM(CASE WHEN records.status = 'present' THEN 1 ELSE 0 END)
                    * 100.0 / subject_sessions.conducted_classes < 75
            )
            """
        ).fetchone()[0]

        subject_statistics = {}
        for subject in SUBJECTS:
            row = connection.execute(
                """
                SELECT COUNT(DISTINCT sessions.id) AS classes,
                    COUNT(records.student_id) AS total_records,
                    COALESCE(SUM(CASE WHEN records.status = 'present' THEN 1 ELSE 0 END), 0)
                        AS present_records
                FROM attendance_sessions AS sessions
                LEFT JOIN attendance_records AS records
                    ON records.attendance_session_id = sessions.id
                WHERE sessions.subject = ? AND sessions.status = 'conducted'
                """,
                (subject,),
            ).fetchone()
            total_records = row["total_records"]
            teacher_names = connection.execute(
                """
                SELECT full_name FROM teacher_accounts
                WHERE subject = ? AND is_active = 1
                ORDER BY full_name COLLATE NOCASE
                """,
                (subject,),
            ).fetchall()
            subject_statistics[subject] = {
                "classes": row["classes"],
                "has_records": total_records > 0,
                "attendance": round(row["present_records"] * 100 / total_records)
                if total_records
                else 0,
                "teachers": [teacher["full_name"] for teacher in teacher_names],
            }

        recent_activity = connection.execute(
            """
            SELECT subject, attendance_date, period, status, teacher_name, updated_at
            FROM attendance_sessions
            ORDER BY datetime(updated_at) DESC, id DESC
            LIMIT 5
            """
        ).fetchall()

    summary = {
        "total_students": total_students,
        "total_subjects": len(SUBJECTS),
        "classes_conducted": classes_conducted,
        "students_below_75": students_below_75,
    }
    return summary, subject_statistics, recent_activity


def render_attendance_page(
    subject, attendance_date, period, error=None, selected_statuses=None
):
    teacher = get_current_teacher()
    with closing(get_db_connection()) as connection:
        students = connection.execute(
            "SELECT id, full_name, registration_number, roll_number "
            "FROM students ORDER BY full_name COLLATE NOCASE, id"
        ).fetchall()
        attendance_session = connection.execute(
            """
            SELECT * FROM attendance_sessions
            WHERE subject = ? AND attendance_date = ? AND period = ?
            """,
            (subject, attendance_date, period),
        ).fetchone()

        saved_statuses = {}
        if attendance_session is not None:
            records = connection.execute(
                """
                SELECT student_id, status FROM attendance_records
                WHERE attendance_session_id = ?
                """,
                (attendance_session["id"],),
            ).fetchall()
            saved_statuses = {record["student_id"]: record["status"] for record in records}

    return render_template(
        "attendance.html",
        subject=subject,
        subject_names=SUBJECTS,
        active_page="attendance",
        attendance_date=attendance_date,
        today=date.today().isoformat(),
        period=period,
        students=students,
        attendance_session=attendance_session,
        attendance_statuses=selected_statuses if selected_statuses is not None else saved_statuses,
        teacher_name=teacher["full_name"] if teacher else "",
        error=error,
    )


init_db()


@app.route("/")
def home():
    return render_template("index.html")


def administrator_count():
    with closing(get_db_connection()) as connection:
        return connection.execute(
            "SELECT COUNT(*) FROM administrator_accounts"
        ).fetchone()[0]


def admin_setup_is_local():
    remote_setup_enabled = os.environ.get("SMARTATTEND_ALLOW_REMOTE_ADMIN_SETUP", "").lower()
    return request.remote_addr in {"127.0.0.1", "::1"} or remote_setup_enabled in {
        "1",
        "true",
        "yes",
    }


@app.route("/admin", methods=["GET"])
def administrator_entry():
    administrator = get_current_admin()
    if administrator is not None:
        return redirect(url_for("admin_dashboard"))
    if administrator_count() == 0:
        return redirect(url_for("admin_setup"))
    return redirect(url_for("admin_login"))


@app.route("/admin/setup", methods=["GET", "POST"])
def admin_setup():
    if not admin_setup_is_local():
        abort(403)
    if administrator_count():
        return redirect(url_for("admin_login"))

    error = None
    full_name = ""
    admin_id = ""
    if request.method == "POST":
        validate_csrf_token()
        full_name = " ".join(request.form.get("full_name", "").split())
        admin_id = request.form.get("admin_id", "").strip()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        if not full_name or not admin_id or not password or not confirm_password:
            error = "Complete every field to create the administrator account."
        elif not valid_account_id(admin_id):
            error = "Use 1-50 letters, numbers, periods, underscores, or hyphens for the ID."
        elif len(password) < 12:
            error = "Password must be at least 12 characters long."
        elif password != confirm_password:
            error = "Passwords do not match."
        else:
            password_hash = generate_password_hash(password)
            try:
                with closing(get_db_connection()) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    if connection.execute(
                        "SELECT COUNT(*) FROM administrator_accounts"
                    ).fetchone()[0]:
                        connection.rollback()
                        return redirect(url_for("admin_login"))
                    connection.execute(
                        """
                        INSERT INTO administrator_accounts (
                            admin_id, full_name, password_hash
                        ) VALUES (?, ?, ?)
                        """,
                        (admin_id, full_name, password_hash),
                    )
                    connection.commit()
            except DBIntegrityError:
                error = "That administrator ID is already in use."
            else:
                flash("Administrator account created. Please log in.", "success")
                return redirect(url_for("admin_login"))

    return render_template(
        "admin_setup.html", error=error, full_name=full_name, admin_id=admin_id
    )


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if administrator_count() == 0:
        return redirect(url_for("admin_setup"))
    if get_current_admin() is not None:
        return redirect(url_for("admin_dashboard"))

    error = None
    if request.method == "POST":
        validate_csrf_token()
        admin_id = request.form.get("admin_id", "").strip()
        password = request.form.get("password", "")
        with closing(get_db_connection()) as connection:
            administrator = connection.execute(
                """
                SELECT admin_id, full_name, password_hash, auth_version
                FROM administrator_accounts
                WHERE admin_id = ? COLLATE NOCASE AND is_active = 1
                """,
                (admin_id,),
            ).fetchone()

        if administrator is None or not check_password_hash(
            administrator["password_hash"], password
        ):
            session.clear()
            error = "Administrator ID or password is incorrect."
        else:
            session.clear()
            session.permanent = True
            session["admin_id"] = administrator["admin_id"]
            session["admin_auth_version"] = administrator["auth_version"]
            return redirect(url_for("admin_dashboard"))

    return render_template("admin_login.html", error=error)


@app.route("/admin/dashboard", methods=["GET"])
def admin_dashboard():
    administrator = get_current_admin()
    if administrator is None:
        return redirect(url_for("admin_login"))

    with closing(get_db_connection()) as connection:
        total_students = connection.execute("SELECT COUNT(*) FROM students").fetchone()[0]
        total_sessions = connection.execute(
            "SELECT COUNT(*) FROM attendance_sessions WHERE status = 'conducted'"
        ).fetchone()[0]
        teachers = connection.execute(
            """
            SELECT teacher_id, full_name, subject, is_active
            FROM teacher_accounts ORDER BY subject, teacher_id COLLATE NOCASE
            """
        ).fetchall()

    return render_template(
        "admin_dashboard.html",
        administrator=administrator,
        teachers=teachers,
        subjects=SUBJECTS,
        total_students=total_students,
        total_sessions=total_sessions,
    )


@app.route("/admin/account-settings", methods=["POST"])
def update_admin_account():
    administrator = get_current_admin()
    if administrator is None:
        return redirect(url_for("admin_login"))
    validate_csrf_token()

    full_name = " ".join(request.form.get("full_name", "").split())
    new_admin_id = request.form.get("admin_id", "").strip()
    current_password = request.form.get("current_password", "")
    new_password = request.form.get("new_password", "")
    confirm_password = request.form.get("confirm_password", "")
    if not full_name or not new_admin_id or not current_password:
        flash("Full name, administrator ID, and current password are required.", "error")
        return redirect(url_for("admin_dashboard") + "#account-settings")
    if not valid_account_id(new_admin_id):
        flash("Use 1-50 letters, numbers, periods, underscores, or hyphens for the ID.", "error")
        return redirect(url_for("admin_dashboard") + "#account-settings")
    if new_password or confirm_password:
        if len(new_password) < 12:
            flash("New password must be at least 12 characters long.", "error")
            return redirect(url_for("admin_dashboard") + "#account-settings")
        if new_password != confirm_password:
            flash("New passwords do not match.", "error")
            return redirect(url_for("admin_dashboard") + "#account-settings")

    with closing(get_db_connection()) as connection:
        connection.execute("BEGIN IMMEDIATE")
        current = connection.execute(
            """
            SELECT password_hash FROM administrator_accounts
            WHERE admin_id = ? COLLATE NOCASE AND is_active = 1
            """,
            (administrator["admin_id"],),
        ).fetchone()
        if current is None or not check_password_hash(
            current["password_hash"], current_password
        ):
            connection.rollback()
            flash("Current password is incorrect.", "error")
            return redirect(url_for("admin_dashboard") + "#account-settings")
        password_hash = (
            generate_password_hash(new_password) if new_password else current["password_hash"]
        )
        try:
            connection.execute(
                """
                UPDATE administrator_accounts
                SET admin_id = ?, full_name = ?, password_hash = ?,
                    auth_version = auth_version + 1, updated_at = CURRENT_TIMESTAMP
                WHERE admin_id = ? COLLATE NOCASE
                """,
                (new_admin_id, full_name, password_hash, administrator["admin_id"]),
            )
            connection.commit()
        except DBIntegrityError:
            connection.rollback()
            flash("That administrator ID is already in use.", "error")
            return redirect(url_for("admin_dashboard") + "#account-settings")

    session.clear()
    flash("Administrator account updated. Please log in with the updated details.", "success")
    return redirect(url_for("admin_login"))


@app.route("/admin/teachers/create", methods=["POST"])
def admin_create_teacher():
    if get_current_admin() is None:
        return redirect(url_for("admin_login"))
    validate_csrf_token()

    teacher_id = request.form.get("teacher_id", "").strip()
    full_name = " ".join(request.form.get("full_name", "").split())
    subject = request.form.get("subject", "")
    password = request.form.get("password", "")
    confirm_password = request.form.get("confirm_password", "")
    if not teacher_id or not full_name or not subject or not password or not confirm_password:
        flash("Complete every field to add a teacher.", "error")
    elif not valid_account_id(teacher_id):
        flash("Use 1-50 letters, numbers, periods, underscores, or hyphens for the teacher ID.", "error")
    elif subject not in SUBJECTS:
        flash("Choose one of the available subjects.", "error")
    elif len(password) < 12:
        flash("Teacher passwords must be at least 12 characters long.", "error")
    elif password != confirm_password:
        flash("Teacher passwords do not match.", "error")
    else:
        try:
            with closing(get_db_connection()) as connection:
                connection.execute(
                    """
                    INSERT INTO teacher_accounts (teacher_id, full_name, password_hash, subject)
                    VALUES (?, ?, ?, ?)
                    """,
                    (teacher_id, full_name, generate_password_hash(password), subject),
                )
                connection.commit()
        except DBIntegrityError:
            flash("That teacher ID is already in use.", "error")
        else:
            flash(f"Teacher account created for {full_name}.", "success")
    return redirect(url_for("admin_dashboard") + "#manage-teachers")


@app.route("/admin/teachers/<teacher_id>/update", methods=["POST"])
def admin_update_teacher(teacher_id):
    if get_current_admin() is None:
        return redirect(url_for("admin_login"))
    validate_csrf_token()

    new_teacher_id = request.form.get("new_teacher_id", "").strip()
    full_name = " ".join(request.form.get("full_name", "").split())
    subject = request.form.get("subject", "")
    if not valid_account_id(new_teacher_id) or not full_name or subject not in SUBJECTS:
        flash("Enter a valid teacher ID, full name, and assigned subject.", "error")
    else:
        try:
            with closing(get_db_connection()) as connection:
                result = connection.execute(
                    """
                    UPDATE teacher_accounts
                    SET teacher_id = ?, full_name = ?, subject = ?,
                        auth_version = auth_version + 1, updated_at = CURRENT_TIMESTAMP
                    WHERE teacher_id = ? COLLATE NOCASE
                    """,
                    (new_teacher_id, full_name, subject, teacher_id),
                )
                connection.commit()
        except DBIntegrityError:
            flash("That teacher ID is already in use.", "error")
        else:
            if result.rowcount:
                flash(f"Teacher account updated for {full_name}.", "success")
            else:
                flash("Teacher account not found.", "error")
    return redirect(url_for("admin_dashboard") + "#manage-teachers")


@app.route("/admin/teachers/<teacher_id>/password", methods=["POST"])
def admin_reset_teacher_password(teacher_id):
    if get_current_admin() is None:
        return redirect(url_for("admin_login"))
    validate_csrf_token()
    password = request.form.get("password", "")
    confirm_password = request.form.get("confirm_password", "")
    if len(password) < 12 or password != confirm_password:
        flash("Enter matching passwords of at least 12 characters.", "error")
        return redirect(url_for("admin_dashboard") + "#manage-teachers")

    with closing(get_db_connection()) as connection:
        result = connection.execute(
            """
            UPDATE teacher_accounts
            SET password_hash = ?, auth_version = auth_version + 1,
                updated_at = CURRENT_TIMESTAMP
            WHERE teacher_id = ? COLLATE NOCASE
            """,
            (generate_password_hash(password), teacher_id),
        )
        connection.commit()
    flash(
        "Teacher password reset." if result.rowcount else "Teacher account not found.",
        "success" if result.rowcount else "error",
    )
    return redirect(url_for("admin_dashboard") + "#manage-teachers")


@app.route("/admin/teachers/<teacher_id>/status", methods=["POST"])
def admin_set_teacher_status(teacher_id):
    if get_current_admin() is None:
        return redirect(url_for("admin_login"))
    validate_csrf_token()
    status_value = request.form.get("is_active", "")
    if status_value not in {"0", "1"}:
        abort(400)
    with closing(get_db_connection()) as connection:
        result = connection.execute(
            """
            UPDATE teacher_accounts
            SET is_active = ?, auth_version = auth_version + 1,
                updated_at = CURRENT_TIMESTAMP
            WHERE teacher_id = ? COLLATE NOCASE
            """,
            (int(status_value), teacher_id),
        )
        connection.commit()
    if result.rowcount:
        flash("Teacher account status updated.", "success")
    else:
        flash("Teacher account not found.", "error")
    return redirect(url_for("admin_dashboard") + "#manage-teachers")


@app.route("/admin/logout", methods=["POST"])
def admin_logout():
    validate_csrf_token()
    session.clear()
    return redirect(url_for("home"))


@app.route("/teacher-login", methods=["GET", "POST"])
def teacher_login():
    error = None

    if request.method == "POST":
        validate_csrf_token()
        teacher_id = request.form.get("teacher_id", "").strip()
        password = request.form.get("password", "")
        with closing(get_db_connection()) as connection:
            teacher = connection.execute(
                """
                SELECT teacher_id, full_name, password_hash, subject, auth_version
                FROM teacher_accounts
                WHERE teacher_id = ? COLLATE NOCASE AND is_active = 1
                """,
                (teacher_id,),
            ).fetchone()

        if teacher is None or not check_password_hash(teacher["password_hash"], password):
            session.clear()
            error = "The teacher ID or password is incorrect."
        else:
            session.clear()
            session.permanent = True
            session["teacher_id"] = teacher["teacher_id"]
            session["teacher_name"] = teacher["full_name"]
            session["auth_version"] = teacher["auth_version"]
            return redirect(url_for("dashboard"))

    return render_template("teacher_login.html", error=error)


@app.route("/dashboard")
def dashboard():
    teacher = get_current_teacher()
    if teacher is None:
        return redirect(url_for("teacher_login"))

    summary, subject_statistics, recent_activity = get_dashboard_statistics()
    return render_template(
        "dashboard.html",
        subject=teacher["subject"],
        teacher=teacher,
        subjects=subject_statistics,
        subject_names=SUBJECTS,
        summary=summary,
        recent_activity=recent_activity,
        active_page="dashboard",
    )


@app.route("/exam-eligibility")
def exam_eligibility():
    teacher = get_current_teacher()
    if teacher is None:
        return redirect(url_for("teacher_login"))

    subject = request.args.get("subject", teacher["subject"])
    if subject not in SUBJECTS:
        subject = teacher["subject"]
        error = "Select one of the available subjects."
    else:
        error = None

    search_term = request.args.get("search", "").strip()
    conducted_classes, summary, students = get_exam_eligibility(subject, search_term)
    return render_template(
        "exam_eligibility.html",
        subject=subject,
        subject_names=SUBJECTS,
        active_page="eligibility",
        conducted_classes=conducted_classes,
        summary=summary,
        students=students,
        search_term=search_term,
        error=error,
    )


@app.route("/attendance-reports")
def attendance_reports():
    teacher = get_current_teacher()
    if teacher is None:
        return redirect(url_for("teacher_login"))

    subject = request.args.get("subject", teacher["subject"])
    if subject not in SUBJECTS:
        subject = teacher["subject"]
        error = "Select one of the available subjects."
    else:
        error = None

    with closing(get_db_connection()) as connection:
        total_classes = connection.execute(
            """
            SELECT COUNT(*) FROM attendance_sessions
            WHERE subject = ? AND status = 'conducted'
            """,
            (subject,),
        ).fetchone()[0]
        students = connection.execute(
            """
            SELECT students.id, students.full_name, students.registration_number,
                students.roll_number, COALESCE(attendance.attended_classes, 0)
                    AS attended_classes, COALESCE(attendance.absent_classes, 0)
                    AS absent_classes
            FROM students
            LEFT JOIN (
                SELECT records.student_id,
                    SUM(CASE WHEN records.status = 'present' THEN 1 ELSE 0 END)
                        AS attended_classes,
                    SUM(CASE WHEN records.status = 'absent' THEN 1 ELSE 0 END)
                        AS absent_classes
                FROM attendance_records AS records
                JOIN attendance_sessions AS sessions
                    ON sessions.id = records.attendance_session_id
                WHERE sessions.subject = ? AND sessions.status = 'conducted'
                GROUP BY records.student_id
            ) AS attendance ON attendance.student_id = students.id
            ORDER BY students.full_name COLLATE NOCASE, students.id
            """,
            (subject,),
        ).fetchall()

    report_students = []
    for student in students:
        student_data = dict(student)
        student_data["percentage"] = (
            round(student_data["attended_classes"] * 100 / total_classes, 2)
            if total_classes
            else None
        )
        student_data["meets_threshold"] = (
            total_classes > 0
            and student_data["attended_classes"] * 100 >= total_classes * 75
        )
        report_students.append(student_data)

    return render_template(
        "attendance_reports.html",
        subject=subject,
        subject_names=SUBJECTS,
        active_page="reports",
        total_classes=total_classes,
        students=report_students,
        error=error,
    )


@app.route("/monthly-reports")
def monthly_reports():
    teacher = get_current_teacher()
    if teacher is None:
        return redirect(url_for("teacher_login"))

    subject = request.args.get("subject", teacher["subject"])
    if subject not in SUBJECTS:
        subject = teacher["subject"]
        error = "Select one of the available subjects."
    else:
        error = None

    selected_month = request.args.get("month", date.today().strftime("%Y-%m"))
    try:
        year_text, month_text = selected_month.split("-", maxsplit=1)
        month_start = date(int(year_text), int(month_text), 1)
        if month_start.strftime("%Y-%m") != selected_month:
            raise ValueError
    except ValueError:
        selected_month = date.today().strftime("%Y-%m")
        year, month = date.today().year, date.today().month
        error = "Choose a valid month and year."
    else:
        year, month = month_start.year, month_start.month

    if month == 12:
        month_end = date(year + 1, 1, 1)
    else:
        month_end = date(year, month + 1, 1)
    month_start_text = date(year, month, 1).isoformat()
    month_end_text = month_end.isoformat()

    with closing(get_db_connection()) as connection:
        total_classes = connection.execute(
            """
            SELECT COUNT(*) FROM attendance_sessions
            WHERE subject = ? AND status = 'conducted'
                AND attendance_date >= ? AND attendance_date < ?
            """,
            (subject, month_start_text, month_end_text),
        ).fetchone()[0]
        students = connection.execute(
            """
            SELECT students.id, students.full_name, students.registration_number,
                students.roll_number, COALESCE(attendance.attended_classes, 0)
                    AS attended_classes, COALESCE(attendance.classes_absent, 0)
                    AS classes_absent
            FROM students
            LEFT JOIN (
                SELECT records.student_id,
                    SUM(CASE WHEN records.status = 'present' THEN 1 ELSE 0 END)
                        AS attended_classes,
                    SUM(CASE WHEN records.status = 'absent' THEN 1 ELSE 0 END)
                        AS classes_absent
                FROM attendance_records AS records
                JOIN attendance_sessions AS sessions
                    ON sessions.id = records.attendance_session_id
                WHERE sessions.subject = ? AND sessions.status = 'conducted'
                    AND sessions.attendance_date >= ? AND sessions.attendance_date < ?
                GROUP BY records.student_id
            ) AS attendance ON attendance.student_id = students.id
            ORDER BY students.full_name COLLATE NOCASE, students.id
            """,
            (subject, month_start_text, month_end_text),
        ).fetchall()

    report_students = []
    for student in students:
        student_data = dict(student)
        student_data["percentage"] = (
            round(student_data["attended_classes"] * 100 / total_classes, 2)
            if total_classes
            else None
        )
        report_students.append(student_data)

    return render_template(
        "monthly_reports.html",
        subject=subject,
        subject_names=SUBJECTS,
        active_page="monthly-reports",
        selected_month=selected_month,
        total_classes=total_classes,
        students=report_students,
        error=error,
    )


@app.route("/attendance-correction-history", methods=["GET"])
def attendance_correction_history():
    teacher = get_current_teacher()
    administrator = get_current_admin()
    if teacher is None and administrator is None:
        return redirect(url_for("teacher_login"))

    filters = {
        "subject": request.args.get("subject", "").strip(),
        "student_id": request.args.get("student_id", "").strip(),
        "attendance_date_from": request.args.get("attendance_date_from", "").strip(),
        "attendance_date_to": request.args.get("attendance_date_to", "").strip(),
        "teacher_id": request.args.get("teacher_id", "").strip(),
    }
    error = None

    if teacher:
        assigned_subject = teacher["subject"]
        requested_subject = request.args.get("subject", "").strip()
        if requested_subject and requested_subject != assigned_subject:
            abort(403)
        filters["subject"] = assigned_subject
    elif administrator:
        if filters["subject"] and filters["subject"] not in SUBJECTS:
            filters["subject"] = ""
            error = "Choose one of the available subjects."

    if filters["student_id"]:
        try:
            if int(filters["student_id"]) < 1:
                raise ValueError
        except ValueError:
            filters["student_id"] = ""
            error = "Choose a valid student."

    for date_filter in ("attendance_date_from", "attendance_date_to"):
        if not filters[date_filter]:
            continue
        try:
            parsed_filter_date = date.fromisoformat(filters[date_filter])
            if parsed_filter_date.isoformat() != filters[date_filter]:
                raise ValueError
        except ValueError:
            filters[date_filter] = ""
            error = "Choose a valid attendance date."

    if (
        filters["attendance_date_from"]
        and filters["attendance_date_to"]
        and filters["attendance_date_from"] > filters["attendance_date_to"]
    ):
        filters["attendance_date_from"] = ""
        filters["attendance_date_to"] = ""
        error = "The start date must be on or before the end date."

    if filters["teacher_id"] and not valid_account_id(filters["teacher_id"]):
        filters["teacher_id"] = ""
        error = "Choose a valid teacher."

    conditions = []
    parameters = []
    if filters["subject"]:
        conditions.append("subject = ?")
        parameters.append(filters["subject"])
    if filters["student_id"]:
        conditions.append("student_id = ?")
        parameters.append(int(filters["student_id"]))
    if filters["attendance_date_from"]:
        conditions.append("attendance_date >= ?")
        parameters.append(filters["attendance_date_from"])
    if filters["attendance_date_to"]:
        conditions.append("attendance_date <= ?")
        parameters.append(filters["attendance_date_to"])
    if filters["teacher_id"]:
        conditions.append("teacher_id = ? COLLATE NOCASE")
        parameters.append(filters["teacher_id"])
    where_clause = " WHERE " + " AND ".join(conditions) if conditions else ""

    with closing(get_db_connection()) as connection:
        history_rows = connection.execute(
            """
            SELECT student_id, student_name, registration_number, subject,
                attendance_session_id, attendance_date, period, previous_status,
                new_status, teacher_id, teacher_name, changed_at
            FROM attendance_correction_history
            """
            + where_clause
            + " ORDER BY changed_at DESC, id DESC",
            parameters,
        ).fetchall()

        history_students = connection.execute(
            """
            SELECT id AS student_id, full_name AS student_name, registration_number
            FROM students
            UNION
            SELECT student_id, student_name, registration_number
            FROM attendance_correction_history
            ORDER BY student_name COLLATE NOCASE
            """
        ).fetchall()

        if teacher:
            history_teachers = connection.execute(
                """
                SELECT teacher_id, full_name AS teacher_name
                FROM teacher_accounts
                WHERE teacher_id = ?
                UNION
                SELECT teacher_id, teacher_name
                FROM attendance_correction_history
                WHERE subject = ?
                ORDER BY teacher_name COLLATE NOCASE
                """,
                (teacher["teacher_id"], teacher["subject"]),
            ).fetchall()
        else:
            history_teachers = connection.execute(
                """
                SELECT teacher_id, full_name AS teacher_name
                FROM teacher_accounts
                UNION
                SELECT teacher_id, teacher_name
                FROM attendance_correction_history
                ORDER BY teacher_name COLLATE NOCASE
                """
            ).fetchall()

    return render_template(
        "attendance_correction_history.html",
        subject_names=SUBJECTS,
        active_page="correction-history",
        history_rows=history_rows,
        history_students=history_students,
        history_teachers=history_teachers,
        filters=filters,
        error=error,
        administrator=administrator,
        teacher=teacher,
    )


@app.route("/attendance", methods=["GET"])
def attendance_management():
    teacher = get_current_teacher()
    if teacher is None:
        return redirect(url_for("teacher_login"))

    subject = teacher["subject"]
    requested_subject = request.args.get("subject", subject)
    if requested_subject != subject:
        abort(403)

    selected_date = request.args.get("attendance_date", date.today().isoformat())
    error = None
    try:
        parsed_date = date.fromisoformat(selected_date)
        if parsed_date > date.today():
            raise ValueError
    except ValueError:
        selected_date = date.today().isoformat()
        error = "Choose today or a previous date for attendance."

    try:
        period = int(request.args.get("period", "1"))
        if period < 1:
            raise ValueError
    except ValueError:
        period = 1
        error = "Period number must be a positive whole number."

    return render_attendance_page(subject, selected_date, period, error=error)


@app.route("/attendance/save", methods=["POST"])
def save_attendance():
    teacher = get_current_teacher()
    if teacher is None:
        return redirect(url_for("teacher_login"))

    subject = teacher["subject"]
    if request.form.get("subject") != subject:
        abort(403)

    selected_date = request.form.get("attendance_date", "")
    try:
        parsed_date = date.fromisoformat(selected_date)
        if parsed_date > date.today():
            raise ValueError
    except ValueError:
        return render_attendance_page(
            subject,
            date.today().isoformat(),
            1,
            error="Choose today or a previous date for attendance.",
        ), 400

    try:
        period = int(request.form.get("period", ""))
        if period < 1:
            raise ValueError
    except ValueError:
        return render_attendance_page(
            subject,
            selected_date,
            1,
            error="Period number must be a positive whole number.",
        ), 400

    with closing(get_db_connection()) as connection:
        students = connection.execute(
            "SELECT id, full_name, registration_number FROM students ORDER BY id"
        ).fetchall()

    if not students:
        return render_attendance_page(
            subject,
            selected_date,
            period,
            error="Register students before marking attendance.",
        ), 400

    selected_statuses = {}
    for student in students:
        status = request.form.get(f"attendance_{student['id']}", "")
        selected_statuses[student["id"]] = status
        if status not in {"present", "absent"}:
            return render_attendance_page(
                subject,
                selected_date,
                period,
                error="Choose Present or Absent for every student before saving.",
                selected_statuses=selected_statuses,
            ), 400

    with closing(get_db_connection()) as connection:
        connection.execute("BEGIN IMMEDIATE")
        try:
            connection.execute(
                """
                INSERT INTO attendance_sessions (
                    subject, attendance_date, period, teacher_name, teacher_subject,
                    teacher_id, status
                ) VALUES (?, ?, ?, ?, ?, ?, 'conducted')
                ON CONFLICT (subject, attendance_date, period) DO UPDATE SET
                    teacher_name = excluded.teacher_name,
                    teacher_subject = excluded.teacher_subject,
                    teacher_id = excluded.teacher_id,
                    status = 'conducted',
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    subject,
                    selected_date,
                    period,
                    teacher["full_name"],
                    subject,
                    teacher["teacher_id"],
                ),
            )
            attendance_session_id = connection.execute(
                """
                SELECT id FROM attendance_sessions
                WHERE subject = ? AND attendance_date = ? AND period = ?
                """,
                (subject, selected_date, period),
            ).fetchone()[0]
            old_records = {
                row["student_id"]: row
                for row in connection.execute(
                    """
                    SELECT records.student_id, records.status, students.full_name,
                        students.registration_number
                    FROM attendance_records AS records
                    JOIN students ON students.id = records.student_id
                    WHERE records.attendance_session_id = ?
                    """,
                    (attendance_session_id,),
                )
            }
            students_by_id = {student["id"]: student for student in students}

            for student_id, new_status in selected_statuses.items():
                old_record = old_records.get(student_id)
                if old_record is None:
                    connection.execute(
                        """
                        INSERT INTO attendance_records (
                            attendance_session_id, student_id, status
                        ) VALUES (?, ?, ?)
                        """,
                        (attendance_session_id, student_id, new_status),
                    )
                    continue
                if old_record["status"] == new_status:
                    continue

                connection.execute(
                    """
                    UPDATE attendance_records SET status = ?
                    WHERE attendance_session_id = ? AND student_id = ?
                    """,
                    (new_status, attendance_session_id, student_id),
                )
                student = students_by_id[student_id]
                connection.execute(
                    """
                    INSERT INTO attendance_correction_history (
                        student_id, student_name, registration_number, subject,
                        attendance_session_id, attendance_date, period,
                        previous_status, new_status, teacher_id, teacher_name, changed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        student_id,
                        student["full_name"],
                        student["registration_number"],
                        subject,
                        attendance_session_id,
                        selected_date,
                        period,
                        old_record["status"],
                        new_status,
                        teacher["teacher_id"],
                        teacher["full_name"],
                        datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    ),
                )
            connection.commit()
        except Exception:
            connection.rollback()
            raise

    flash("Attendance saved for this subject, date, and period.", "success")
    return redirect(
        url_for(
            "attendance_management",
            subject=subject,
            attendance_date=selected_date,
            period=period,
        )
    )


@app.route("/attendance/<int:attendance_session_id>/cancel", methods=["POST"])
def cancel_attendance_session(attendance_session_id):
    teacher = get_current_teacher()
    if teacher is None:
        return redirect(url_for("teacher_login"))

    with closing(get_db_connection()) as connection:
        attendance_session = connection.execute(
            "SELECT * FROM attendance_sessions WHERE id = ?",
            (attendance_session_id,),
        ).fetchone()
        if attendance_session is None:
            abort(404)
        if attendance_session["subject"] != teacher["subject"]:
            abort(403)

        connection.execute(
            """
            UPDATE attendance_sessions
            SET status = 'cancelled', updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (attendance_session_id,),
        )
        connection.commit()

    flash("Class cancelled. It will not count toward attendance statistics.", "success")
    return redirect(
        url_for(
            "attendance_management",
            subject=attendance_session["subject"],
            attendance_date=attendance_session["attendance_date"],
            period=attendance_session["period"],
        )
    )


@app.route("/attendance/<int:attendance_session_id>/delete", methods=["POST"])
def delete_attendance_session(attendance_session_id):
    teacher = get_current_teacher()
    if teacher is None:
        return redirect(url_for("teacher_login"))

    with closing(get_db_connection()) as connection:
        attendance_session = connection.execute(
            "SELECT * FROM attendance_sessions WHERE id = ?",
            (attendance_session_id,),
        ).fetchone()
        if attendance_session is None:
            abort(404)
        if attendance_session["subject"] != teacher["subject"]:
            abort(403)

        connection.execute(
            "DELETE FROM attendance_sessions WHERE id = ?",
            (attendance_session_id,),
        )
        connection.commit()

    flash("Attendance session and its attendance records were permanently deleted.", "success")
    return redirect(
        url_for(
            "attendance_management",
            subject=attendance_session["subject"],
            attendance_date=attendance_session["attendance_date"],
            period=attendance_session["period"],
        )
    )


@app.route("/students", methods=["GET", "POST"])
def student_records():
    teacher = get_current_teacher()
    if teacher is None:
        return redirect(url_for("teacher_login"))

    student_data = {
        "full_name": "",
        "registration_number": "",
        "roll_number": "",
        "class_name": "",
        "section": "",
    }
    error = None

    if request.method == "POST":
        student_data = read_student_form(request.form)
        error = validate_student(student_data)
        if error is None:
            try:
                with closing(get_db_connection()) as connection:
                    connection.execute(
                        """
                        INSERT INTO students (
                            full_name, registration_number, roll_number, class_name, section
                        ) VALUES (?, ?, ?, ?, ?)
                        """,
                        (
                            student_data["full_name"],
                            student_data["registration_number"],
                            student_data["roll_number"],
                            student_data["class_name"],
                            student_data["section"],
                        ),
                    )
                    connection.commit()
            except DBIntegrityError:
                error = "That registration number is already in use."
            else:
                flash("Student added to the shared student records.", "success")
                return redirect(url_for("student_records"))

    search_term = request.args.get("search", "").strip()
    with closing(get_db_connection()) as connection:
        if search_term:
            search_pattern = f"%{search_term}%"
            students = connection.execute(
                """
                SELECT * FROM students
                WHERE full_name LIKE ? COLLATE NOCASE
                   OR registration_number LIKE ? COLLATE NOCASE
                   OR roll_number LIKE ? COLLATE NOCASE
                ORDER BY full_name COLLATE NOCASE, id
                """,
                (search_pattern, search_pattern, search_pattern),
            ).fetchall()
        else:
            students = connection.execute(
                "SELECT * FROM students ORDER BY full_name COLLATE NOCASE, id"
            ).fetchall()

    return render_template(
        "student_records.html",
        subject=teacher["subject"],
        subject_names=SUBJECTS,
        active_page="students",
        student_data=student_data,
        error=error,
        students=students,
        search_term=search_term,
    )


@app.route("/students/<int:student_id>/edit", methods=["GET", "POST"])
def edit_student(student_id):
    teacher = get_current_teacher()
    if teacher is None:
        return redirect(url_for("teacher_login"))

    student = get_student(student_id)
    if student is None:
        abort(404)

    error = None
    student_data = dict(student)
    if request.method == "POST":
        student_data = read_student_form(request.form)
        error = validate_student(student_data)
        if error is None:
            try:
                with closing(get_db_connection()) as connection:
                    connection.execute(
                        """
                        UPDATE students
                        SET full_name = ?, registration_number = ?, roll_number = ?,
                            class_name = ?, section = ?
                        WHERE id = ?
                        """,
                        (
                            student_data["full_name"],
                            student_data["registration_number"],
                            student_data["roll_number"],
                            student_data["class_name"],
                            student_data["section"],
                            student_id,
                        ),
                    )
                    connection.commit()
            except DBIntegrityError:
                error = "That registration number is already in use by another student."
            else:
                flash("Student details updated.", "success")
                return redirect(url_for("student_records"))

    return render_template(
        "edit_student.html",
        subject=teacher["subject"],
        subject_names=SUBJECTS,
        active_page="students",
        student=student_data,
        student_id=student_id,
        error=error,
    )


@app.route("/students/<int:student_id>/delete", methods=["POST"])
def delete_student(student_id):
    teacher = get_current_teacher()
    if teacher is None:
        return redirect(url_for("teacher_login"))

    with closing(get_db_connection()) as connection:
        result = connection.execute(
            "DELETE FROM students WHERE id = ?", (student_id,)
        )
        connection.commit()

    if result.rowcount:
        flash("Student removed from the shared student records.", "success")
    else:
        flash("That student record was not found.", "error")
    return redirect(url_for("student_records"))


@app.route("/logout", methods=["POST"])
def logout():
    validate_csrf_token()
    session.clear()
    return redirect(url_for("home"))


@app.route("/healthz", methods=["GET"])
def healthz():
    return {"status": "ok"}, 200


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)