"""
SmartAttend - SQLite to PostgreSQL Data Migration Script
Safely migrates all accounts, students, attendance sessions, records,
and correction history from SQLite into PostgreSQL with zero data loss.
"""

import os
import sys
import sqlite3
import psycopg2
import psycopg2.extras

SQLITE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "instance", "smartattend.db")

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


def get_pg_connection(db_url):
    if db_url.startswith("postgres://"):
        db_url = db_url.replace("postgres://", "postgresql://", 1)
    conn = psycopg2.connect(db_url)
    return conn


def migrate(db_url, sqlite_db=SQLITE_PATH):
    print("==================================================")
    print("   SmartAttend SQLite -> PostgreSQL Migration     ")
    print("==================================================")

    if not os.path.exists(sqlite_db):
        print(f"ERROR: SQLite database not found at {sqlite_db}")
        sys.exit(1)

    print(f"[1/5] Connecting to SQLite ({sqlite_db})...")
    s_conn = sqlite3.connect(f"file:{sqlite_db}?mode=ro", uri=True)
    s_conn.row_factory = sqlite3.Row
    s_cur = s_conn.cursor()

    print(f"[2/5] Connecting to PostgreSQL...")
    p_conn = get_pg_connection(db_url)
    p_cur = p_conn.cursor()

    print("[3/5] Initializing PostgreSQL schema and triggers...")
    p_cur.execute(POSTGRES_SCHEMA)
    p_conn.commit()

    print("[4/5] Migrating data...")

    # 1. Administrator Accounts
    admin_rows = s_cur.execute("SELECT * FROM administrator_accounts").fetchall()
    for row in admin_rows:
        p_cur.execute(
            """
            INSERT INTO administrator_accounts (admin_id, full_name, password_hash, is_active, auth_version, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (admin_id) DO UPDATE SET
                full_name = EXCLUDED.full_name,
                password_hash = EXCLUDED.password_hash,
                is_active = EXCLUDED.is_active,
                auth_version = EXCLUDED.auth_version,
                updated_at = EXCLUDED.updated_at
            """,
            (row["admin_id"], row["full_name"], row["password_hash"], row["is_active"], row["auth_version"], row["created_at"], row["updated_at"])
        )
    print(f"  -> Migrated {len(admin_rows)} administrator account(s)")

    # 2. Teacher Accounts
    teacher_rows = s_cur.execute("SELECT * FROM teacher_accounts").fetchall()
    for row in teacher_rows:
        p_cur.execute(
            """
            INSERT INTO teacher_accounts (teacher_id, full_name, password_hash, subject, is_active, auth_version, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (teacher_id) DO UPDATE SET
                full_name = EXCLUDED.full_name,
                password_hash = EXCLUDED.password_hash,
                subject = EXCLUDED.subject,
                is_active = EXCLUDED.is_active,
                auth_version = EXCLUDED.auth_version,
                updated_at = EXCLUDED.updated_at
            """,
            (row["teacher_id"], row["full_name"], row["password_hash"], row["subject"], row["is_active"], row["auth_version"], row["created_at"], row["updated_at"])
        )
    print(f"  -> Migrated {len(teacher_rows)} teacher account(s)")

    # 3. Students
    student_rows = s_cur.execute("SELECT * FROM students ORDER BY id").fetchall()
    for row in student_rows:
        p_cur.execute(
            """
            INSERT INTO students (id, full_name, registration_number, roll_number, class_name, section, registered_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (id) DO UPDATE SET
                full_name = EXCLUDED.full_name,
                registration_number = EXCLUDED.registration_number,
                roll_number = EXCLUDED.roll_number,
                class_name = EXCLUDED.class_name,
                section = EXCLUDED.section,
                registered_at = EXCLUDED.registered_at
            """,
            (row["id"], row["full_name"], row["registration_number"], row["roll_number"], row["class_name"], row["section"], row["registered_at"])
        )
    if student_rows:
        p_cur.execute("SELECT setval(pg_get_serial_sequence('students', 'id'), COALESCE((SELECT MAX(id) FROM students), 1))")
    print(f"  -> Migrated {len(student_rows)} student record(s)")

    # 4. Attendance Sessions
    session_rows = s_cur.execute("SELECT * FROM attendance_sessions ORDER BY id").fetchall()
    for row in session_rows:
        t_id = row["teacher_id"] if "teacher_id" in row.keys() else None
        p_cur.execute(
            """
            INSERT INTO attendance_sessions (id, subject, attendance_date, period, teacher_name, teacher_subject, teacher_id, status, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (subject, attendance_date, period) DO UPDATE SET
                teacher_name = EXCLUDED.teacher_name,
                teacher_subject = EXCLUDED.teacher_subject,
                teacher_id = EXCLUDED.teacher_id,
                status = EXCLUDED.status,
                updated_at = EXCLUDED.updated_at
            """,
            (row["id"], row["subject"], row["attendance_date"], row["period"], row["teacher_name"], row["teacher_subject"], t_id, row["status"], row["created_at"], row["updated_at"])
        )
    if session_rows:
        p_cur.execute("SELECT setval(pg_get_serial_sequence('attendance_sessions', 'id'), COALESCE((SELECT MAX(id) FROM attendance_sessions), 1))")
    print(f"  -> Migrated {len(session_rows)} attendance session(s)")

    # 5. Attendance Records
    record_rows = s_cur.execute("SELECT * FROM attendance_records").fetchall()
    for row in record_rows:
        p_cur.execute(
            """
            INSERT INTO attendance_records (attendance_session_id, student_id, status)
            VALUES (%s, %s, %s)
            ON CONFLICT (attendance_session_id, student_id) DO UPDATE SET
                status = EXCLUDED.status
            """,
            (row["attendance_session_id"], row["student_id"], row["status"])
        )
    print(f"  -> Migrated {len(record_rows)} attendance record(s)")

    # 6. Attendance Correction History
    history_rows = s_cur.execute("SELECT * FROM attendance_correction_history ORDER BY id").fetchall()
    for row in history_rows:
        p_cur.execute(
            """
            INSERT INTO attendance_correction_history (id, student_id, student_name, registration_number, subject, attendance_session_id, attendance_date, period, previous_status, new_status, teacher_id, teacher_name, changed_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (id) DO NOTHING
            """,
            (row["id"], row["student_id"], row["student_name"], row["registration_number"], row["subject"], row["attendance_session_id"], row["attendance_date"], row["period"], row["previous_status"], row["new_status"], row["teacher_id"], row["teacher_name"], row["changed_at"])
        )
    if history_rows:
        p_cur.execute("SELECT setval(pg_get_serial_sequence('attendance_correction_history', 'id'), COALESCE((SELECT MAX(id) FROM attendance_correction_history), 1))")
    print(f"  -> Migrated {len(history_rows)} correction history row(s)")

    p_conn.commit()

    print("[5/5] Verifying migrated record counts...")
    tables = [
        ("administrator_accounts", len(admin_rows)),
        ("teacher_accounts", len(teacher_rows)),
        ("students", len(student_rows)),
        ("attendance_sessions", len(session_rows)),
        ("attendance_records", len(record_rows)),
        ("attendance_correction_history", len(history_rows)),
    ]

    all_matched = True
    print("\n-----------------------------------------------------------")
    print(f"{'Table Name':<30} | {'SQLite':<8} | {'PostgreSQL':<8} | Status")
    print("-----------------------------------------------------------")
    for tbl, s_count in tables:
        p_cur.execute(f"SELECT COUNT(*) FROM {tbl}")
        pg_count = p_cur.fetchone()[0]
        status = "MATCH" if s_count == pg_count else "MISMATCH"
        if status == "MISMATCH":
            all_matched = False
        print(f"{tbl:<30} | {s_count:<8} | {pg_count:<8} | {status}")
    print("-----------------------------------------------------------")

    s_conn.close()
    p_conn.close()

    if all_matched:
        print("\nSUCCESS: All SQLite records successfully migrated and verified in PostgreSQL!")
    else:
        print("\nWARNING: Some record counts did not match. Please review the output above.")


if __name__ == "__main__":
    url = os.environ.get("DATABASE_URL")
    if len(sys.argv) > 1:
        url = sys.argv[1]
    if not url:
        print("Usage: python migrate_to_postgres.py <POSTGRES_DATABASE_URL>")
        print("Or set the DATABASE_URL environment variable.")
        sys.exit(1)
    migrate(url)

