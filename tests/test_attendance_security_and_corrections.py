import os
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

_bootstrap = tempfile.TemporaryDirectory()
os.environ["SMARTATTEND_DATABASE"] = str(Path(_bootstrap.name) / "bootstrap.sqlite")
os.environ["SMARTATTEND_SECRET_KEY"] = "unit-test-only-secret-key"

import app as smartattend
from werkzeug.security import generate_password_hash


DSA = "Data Structures and Algorithms (DSA)"
DISCRETE = "Discrete Mathematics"
PASSWORD = secrets.token_urlsafe(24)
DISCRETE_PASSWORD = secrets.token_urlsafe(24)
ADMIN_PASSWORD = secrets.token_urlsafe(24)
RESET_PASSWORD = secrets.token_urlsafe(24)


class CheckedAttendanceParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.checked = {}

    def handle_starttag(self, tag, attrs):
        if tag != "input":
            return
        attributes = dict(attrs)
        if attributes.get("name", "").startswith("attendance_") and "checked" in attributes:
            self.checked[attributes["name"]] = attributes.get("value")


class AttendanceSecurityAndCorrectionTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.connections = []
        self.database = Path(self.tempdir.name) / "test.sqlite"
        smartattend.app.config.update(
            DATABASE=str(self.database),
            SECRET_KEY="test-session-key",
            TESTING=True,
            SESSION_COOKIE_SECURE=False,
        )
        smartattend.init_db()
        connection = sqlite3.connect(self.database)
        with connection:
            connection.execute(
                """
                INSERT INTO teacher_accounts (teacher_id, full_name, password_hash, subject)
                VALUES (?, ?, ?, ?)
                """,
                ("dsa-teacher", "Fixture DSA Teacher", generate_password_hash(PASSWORD), DSA),
            )
            connection.execute(
                """
                INSERT INTO teacher_accounts (teacher_id, full_name, password_hash, subject)
                VALUES (?, ?, ?, ?)
                """,
                (
                    "discrete-teacher",
                    "Fixture Discrete Teacher",
                    generate_password_hash(DISCRETE_PASSWORD),
                    DISCRETE,
                ),
            )
            connection.execute(
                """
                INSERT INTO students (full_name, registration_number, roll_number, class_name, section)
                VALUES ('Fixture Learner', 'TEST-001', '1', 'Test Class', 'A')
                """
            )
        connection.close()
        self.student_id = 1
        self.client = smartattend.app.test_client()

    def tearDown(self):
        for connection in self.connections:
            connection.close()
        self.tempdir.cleanup()

    def connect(self):
        connection = sqlite3.connect(self.database)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        self.connections.append(connection)
        return connection

    def csrf_token(self, client=None):
        client = client or self.client
        with client.session_transaction() as browser_session:
            return browser_session.get("_csrf_token", "")

    def login(self, teacher_id="dsa-teacher", password=PASSWORD, client=None):
        client = client or self.client
        client.get("/teacher-login")
        return client.post(
            "/teacher-login",
            data={
                "teacher_id": teacher_id,
                "password": password,
                "csrf_token": self.csrf_token(client),
            },
        )

    def admin_login(self, admin_id, password, client=None):
        client = client or self.client
        client.get("/admin/login")
        return client.post(
            "/admin/login",
            data={
                "admin_id": admin_id,
                "password": password,
                "csrf_token": self.csrf_token(client),
            },
        )

    def create_web_admin(self, admin_id="web-admin", password=ADMIN_PASSWORD):
        response = self.client.get("/admin/setup")
        self.assertEqual(response.status_code, 200)
        return self.client.post(
            "/admin/setup",
            data={
                "full_name": "Fixture Web Administrator",
                "admin_id": admin_id,
                "password": password,
                "confirm_password": password,
                "csrf_token": self.csrf_token(),
            },
        )

    def create_session(self, subject, attendance_date, period, status):
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO attendance_sessions (
                    subject, attendance_date, period, teacher_name, teacher_subject, status
                ) VALUES (?, ?, ?, 'Fixture Teacher', ?, 'conducted')
                """,
                (subject, attendance_date, period, subject),
            )
            session_id = cursor.lastrowid
            connection.execute(
                """
                INSERT INTO attendance_records (attendance_session_id, student_id, status)
                VALUES (?, ?, ?)
                """,
                (session_id, self.student_id, status),
            )
        return session_id

    def save_status(self, attendance_date, period, status, subject=DSA):
        return self.client.post(
            "/attendance/save",
            data={
                "subject": subject,
                "attendance_date": attendance_date,
                "period": str(period),
                f"attendance_{self.student_id}": status,
            },
        )

    def checked_status(self, response):
        parser = CheckedAttendanceParser()
        parser.feed(response.get_data(as_text=True))
        return parser.checked.get(f"attendance_{self.student_id}")

    def test_password_login_and_account_administration(self):
        with self.connect() as connection:
            password_hash = connection.execute(
                "SELECT password_hash FROM teacher_accounts WHERE teacher_id = 'dsa-teacher'"
            ).fetchone()[0]
        self.assertNotEqual(password_hash, PASSWORD)

        denied = self.login(password="wrong-password")
        self.assertEqual(denied.status_code, 200)
        self.assertIn(b"teacher ID or password is incorrect", denied.data)
        other_account_denied = self.login("discrete-teacher", PASSWORD)
        self.assertIn(b"teacher ID or password is incorrect", other_account_denied.data)
        self.assertEqual(self.login("discrete-teacher", DISCRETE_PASSWORD).status_code, 302)

        accepted = self.login()
        self.assertEqual(accepted.status_code, 302)
        set_cookie = accepted.headers.get("Set-Cookie", "")
        self.assertIn("HttpOnly", set_cookie)
        self.assertIn("SameSite=Lax", set_cookie)
        self.assertEqual(self.client.get("/dashboard").status_code, 200)
        self.assertEqual(self.client.post("/teacher-register").status_code, 404)

        runner = smartattend.app.test_cli_runner()
        admin_created = runner.invoke(
            args=["create-admin"],
            input=(
                f"fixture-admin\nFixture Administrator\n"
                f"{ADMIN_PASSWORD}\n{ADMIN_PASSWORD}\n"
            ),
        )
        self.assertEqual(admin_created.exit_code, 0, admin_created.output)
        with self.connect() as connection:
            admin_hash = connection.execute(
                "SELECT password_hash FROM administrator_accounts WHERE admin_id = 'fixture-admin'"
            ).fetchone()[0]
        self.assertNotEqual(admin_hash, ADMIN_PASSWORD)
        duplicate_admin = runner.invoke(args=["create-admin"])
        self.assertNotEqual(duplicate_admin.exit_code, 0)

        created = runner.invoke(
            args=["create-teacher"],
            input=(
                f"fixture-admin\n{ADMIN_PASSWORD}\n"
                "fixture-new\nFixture New Teacher\n"
                f"{DISCRETE}\n{PASSWORD}\n{PASSWORD}\n"
            ),
        )
        self.assertEqual(created.exit_code, 0, created.output)
        with self.connect() as connection:
            new_teacher = connection.execute(
                "SELECT password_hash, subject FROM teacher_accounts WHERE teacher_id = 'fixture-new'"
            ).fetchone()
        self.assertNotEqual(new_teacher["password_hash"], PASSWORD)
        self.assertEqual(new_teacher["subject"], DISCRETE)
        self.assertEqual(self.login("fixture-new").status_code, 302)

        updated = runner.invoke(
            args=["update-teacher"],
            input=(
                f"fixture-admin\n{ADMIN_PASSWORD}\nfixture-new\n"
                f"Fixture Reassigned Teacher\n{DSA}\n"
            ),
        )
        self.assertEqual(updated.exit_code, 0, updated.output)
        self.assertEqual(self.client.get("/dashboard").status_code, 302)
        self.assertEqual(self.login("fixture-new").status_code, 302)
        with self.connect() as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT subject FROM teacher_accounts WHERE teacher_id = 'fixture-new'"
                ).fetchone()[0],
                DSA,
            )

        reset = runner.invoke(
            args=["reset-teacher-password"],
            input=(
                f"fixture-admin\n{ADMIN_PASSWORD}\nfixture-new\n"
                f"{RESET_PASSWORD}\n{RESET_PASSWORD}\n"
            ),
        )
        self.assertEqual(reset.exit_code, 0, reset.output)
        self.assertIn(b"incorrect", self.login("fixture-new").data)
        self.assertEqual(self.login("fixture-new", RESET_PASSWORD).status_code, 302)

        listed = runner.invoke(
            args=["list-teachers"], input=f"fixture-admin\n{ADMIN_PASSWORD}\n"
        )
        self.assertEqual(listed.exit_code, 0, listed.output)
        self.assertNotIn(RESET_PASSWORD, listed.output)

        deactivated = runner.invoke(
            args=["set-teacher-status"],
            input=f"fixture-admin\n{ADMIN_PASSWORD}\nfixture-new\ninactive\n",
        )
        self.assertEqual(deactivated.exit_code, 0, deactivated.output)
        self.assertEqual(self.client.get("/dashboard").status_code, 302)
        inactive_login = self.login("fixture-new")
        self.assertEqual(inactive_login.status_code, 200)
        self.assertIn(b"teacher ID or password is incorrect", inactive_login.data)

    def test_common_login_admin_setup_lockout_and_persistent_settings(self):
        common_page = self.client.get("/")
        self.assertIn(b"Administrator", common_page.data)
        self.assertIn(b"Teacher", common_page.data)
        entry = self.client.get("/admin")
        self.assertEqual(entry.status_code, 302)
        self.assertTrue(entry.headers["Location"].endswith("/admin/setup"))

        setup_page = self.client.get("/admin/setup")
        self.assertEqual(setup_page.status_code, 200)
        mismatch = self.client.post(
            "/admin/setup",
            data={
                "full_name": "Fixture Web Administrator",
                "admin_id": "web-admin",
                "password": ADMIN_PASSWORD,
                "confirm_password": RESET_PASSWORD,
                "csrf_token": self.csrf_token(),
            },
        )
        self.assertEqual(mismatch.status_code, 200)
        self.assertIn(b"Passwords do not match", mismatch.data)
        with self.connect() as connection:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM administrator_accounts").fetchone()[0],
                0,
            )

        created = self.create_web_admin()
        self.assertEqual(created.status_code, 302)
        self.assertTrue(created.headers["Location"].endswith("/admin/login"))
        locked_setup = self.client.get("/admin/setup")
        self.assertEqual(locked_setup.status_code, 302)
        self.assertTrue(locked_setup.headers["Location"].endswith("/admin/login"))
        denied = self.admin_login("web-admin", "incorrect-password")
        self.assertEqual(denied.status_code, 200)
        self.assertIn(b"Administrator ID or password is incorrect", denied.data)

        self.assertEqual(self.admin_login("web-admin", ADMIN_PASSWORD).status_code, 302)
        dashboard = self.client.get("/admin/dashboard")
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn(b"Dashboard Overview", dashboard.data)
        self.assertIn(b"Manage Teachers", dashboard.data)
        self.assertIn(b"Account Settings", dashboard.data)

        updated_id = "web-admin-renamed"
        updated_password = secrets.token_urlsafe(24)
        wrong_current_password = self.client.post(
            "/admin/account-settings",
            data={
                "full_name": "Should Not Be Saved",
                "admin_id": updated_id,
                "current_password": "incorrect-current-password",
                "new_password": "",
                "confirm_password": "",
                "csrf_token": self.csrf_token(),
            },
        )
        self.assertEqual(wrong_current_password.status_code, 302)
        self.assertEqual(self.client.get("/admin/dashboard").status_code, 200)
        self.assertIn(b"Fixture Web Administrator", self.client.get("/admin/dashboard").data)
        updated = self.client.post(
            "/admin/account-settings",
            data={
                "full_name": "Fixture Administrator Updated",
                "admin_id": updated_id,
                "current_password": ADMIN_PASSWORD,
                "new_password": updated_password,
                "confirm_password": updated_password,
                "csrf_token": self.csrf_token(),
            },
        )
        self.assertEqual(updated.status_code, 302)
        self.assertTrue(updated.headers["Location"].endswith("/admin/login"))
        self.assertEqual(self.admin_login(updated_id, updated_password).status_code, 302)
        updated_dashboard = self.client.get("/admin/dashboard")
        self.assertIn(b"Fixture Administrator Updated", updated_dashboard.data)
        self.assertIn(updated_id.encode(), updated_dashboard.data)

        smartattend.init_db()
        restarted_client = smartattend.app.test_client()
        self.assertEqual(
            self.admin_login(updated_id, updated_password, restarted_client).status_code,
            302,
        )
        self.assertEqual(restarted_client.get("/admin/dashboard").status_code, 200)

        script = """
import os
import app
client = app.app.test_client()
client.get('/admin/login')
with client.session_transaction() as browser_session:
    token = browser_session['_csrf_token']
response = client.post('/admin/login', data={
    'admin_id': os.environ['SMARTATTEND_TEST_ADMIN_ID'],
    'password': os.environ['SMARTATTEND_TEST_ADMIN_PASSWORD'],
    'csrf_token': token,
})
print(response.status_code)
"""
        environment = os.environ.copy()
        environment["SMARTATTEND_DATABASE"] = str(self.database)
        environment["SMARTATTEND_SECRET_KEY"] = "isolated-process-test-key"
        environment["SMARTATTEND_TEST_ADMIN_ID"] = updated_id
        environment["SMARTATTEND_TEST_ADMIN_PASSWORD"] = updated_password
        restarted_process = subprocess.run(
            [sys.executable, "-c", script],
            cwd=Path(__file__).resolve().parents[1],
            env=environment,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("302", restarted_process.stdout)

    def test_admin_manages_five_teachers_and_teacher_client_shares_database(self):
        self.assertEqual(self.create_web_admin().status_code, 302)
        self.assertEqual(self.admin_login("web-admin", ADMIN_PASSWORD).status_code, 302)
        self.assertEqual(self.client.get("/admin/dashboard").status_code, 200)
        with self.connect() as connection:
            connection.execute("DELETE FROM teacher_accounts")

        account_passwords = {}
        for index, subject in enumerate(smartattend.SUBJECTS, start=1):
            teacher_id = f"demo-teacher-{index}"
            password = secrets.token_urlsafe(24)
            account_passwords[teacher_id] = password
            response = self.client.post(
                "/admin/teachers/create",
                data={
                    "teacher_id": teacher_id,
                    "full_name": f"Fixture Teacher {index}",
                    "subject": subject,
                    "password": password,
                    "confirm_password": password,
                    "csrf_token": self.csrf_token(),
                },
            )
            self.assertEqual(response.status_code, 302)

        listing = self.client.get("/admin/dashboard")
        self.assertEqual(listing.status_code, 200)
        self.assertIn(b"5 accounts", listing.data)
        for teacher_id in account_passwords:
            self.assertIn(teacher_id.encode(), listing.data)
        self.assertNotIn(account_passwords["demo-teacher-1"].encode(), listing.data)

        new_teacher_password = secrets.token_urlsafe(24)
        updated = self.client.post(
            "/admin/teachers/demo-teacher-1/update",
            data={
                "new_teacher_id": "demo-teacher-one",
                "full_name": "Fixture Teacher One Updated",
                "subject": "Economics for Engineers",
                "csrf_token": self.csrf_token(),
            },
        )
        self.assertEqual(updated.status_code, 302)
        reset = self.client.post(
            "/admin/teachers/demo-teacher-one/password",
            data={
                "password": new_teacher_password,
                "confirm_password": new_teacher_password,
                "csrf_token": self.csrf_token(),
            },
        )
        self.assertEqual(reset.status_code, 302)
        deactivated = self.client.post(
            "/admin/teachers/demo-teacher-2/status",
            data={"is_active": "0", "csrf_token": self.csrf_token()},
        )
        self.assertEqual(deactivated.status_code, 302)
        inactive_client = smartattend.app.test_client()
        inactive_login = self.login(
            "demo-teacher-2", account_passwords["demo-teacher-2"], inactive_client
        )
        self.assertIn(b"incorrect", inactive_login.data)
        reactivated = self.client.post(
            "/admin/teachers/demo-teacher-2/status",
            data={"is_active": "1", "csrf_token": self.csrf_token()},
        )
        self.assertEqual(reactivated.status_code, 302)
        self.assertEqual(
            self.login("demo-teacher-2", account_passwords["demo-teacher-2"], inactive_client).status_code,
            302,
        )

        incognito_client = smartattend.app.test_client()
        self.assertEqual(
            self.login("demo-teacher-one", new_teacher_password, incognito_client).status_code,
            302,
        )
        teacher_page = incognito_client.get("/attendance")
        self.assertEqual(teacher_page.status_code, 200)
        self.assertIn(b"Economics for Engineers", teacher_page.data)
        self.assertEqual(incognito_client.get("/admin/dashboard").status_code, 302)
        teacher_admin_attempt = incognito_client.post(
            "/admin/teachers/create", data={"teacher_id": "unauthorized"}
        )
        self.assertEqual(teacher_admin_attempt.status_code, 302)
        with self.connect() as connection:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM teacher_accounts").fetchone()[0],
                5,
            )
        self.assertEqual(self.client.get("/admin/dashboard").status_code, 200)

    def test_present_absent_corrections_are_in_place_and_append_history(self):
        attendance_date = "2025-10-12"
        session_id = self.create_session(DSA, attendance_date, 2, "present")
        with self.connect() as connection:
            original_rowid = connection.execute(
                "SELECT rowid FROM attendance_records WHERE attendance_session_id = ?",
                (session_id,),
            ).fetchone()[0]

        self.assertEqual(self.login().status_code, 302)
        saved = self.save_status(attendance_date, 2, "absent")
        self.assertEqual(saved.status_code, 302)

        with self.connect() as connection:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM attendance_sessions").fetchone()[0],
                1,
            )
            current = connection.execute(
                """
                SELECT sessions.id, records.status, records.rowid
                FROM attendance_sessions AS sessions
                JOIN attendance_records AS records
                    ON records.attendance_session_id = sessions.id
                WHERE sessions.id = ? AND records.student_id = ?
                """,
                (session_id, self.student_id),
            ).fetchone()
            self.assertEqual(current["id"], session_id)
            self.assertEqual(current["status"], "absent")
            self.assertEqual(current["rowid"], original_rowid)
            attribution = connection.execute(
                "SELECT teacher_id, teacher_name FROM attendance_sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            self.assertEqual(attribution["teacher_id"], "dsa-teacher")
            self.assertEqual(attribution["teacher_name"], "Fixture DSA Teacher")
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM attendance_correction_history"
                ).fetchone()[0],
                1,
            )

        reopened = self.client.get(
            "/attendance", query_string={"attendance_date": attendance_date, "period": 2}
        )
        self.assertEqual(self.checked_status(reopened), "absent")
        refreshed = self.client.get(
            "/attendance", query_string={"attendance_date": attendance_date, "period": 2}
        )
        self.assertEqual(self.checked_status(refreshed), "absent")

        self.assertEqual(self.save_status(attendance_date, 2, "present").status_code, 302)
        self.assertEqual(self.save_status(attendance_date, 2, "present").status_code, 302)
        with self.connect() as connection:
            history = connection.execute(
                """
                SELECT * FROM attendance_correction_history
                WHERE attendance_session_id = ? ORDER BY id
                """,
                (session_id,),
            ).fetchall()
            self.assertEqual(len(history), 2)
            self.assertEqual(
                [(row["previous_status"], row["new_status"]) for row in history],
                [("present", "absent"), ("absent", "present")],
            )
            self.assertEqual(history[0]["student_id"], self.student_id)
            self.assertEqual(history[0]["student_name"], "Fixture Learner")
            self.assertEqual(history[0]["registration_number"], "TEST-001")
            self.assertEqual(history[0]["teacher_id"], "dsa-teacher")
            self.assertEqual(history[0]["teacher_name"], "Fixture DSA Teacher")
            self.assertEqual(history[0]["subject"], DSA)
            self.assertEqual(history[0]["attendance_date"], attendance_date)
            self.assertEqual(history[0]["period"], 2)
            self.assertTrue(history[0]["changed_at"].endswith("Z"))

        history_page = self.client.get(
            "/attendance-correction-history",
            query_string={
                "subject": DSA,
                "student_id": self.student_id,
                "attendance_date_from": attendance_date,
                "attendance_date_to": attendance_date,
                "teacher_id": "DSA-TEACHER",
            },
        )
        self.assertEqual(history_page.status_code, 200)
        self.assertIn(b"Attendance Correction History", history_page.data)
        self.assertIn(b"Fixture Learner", history_page.data)
        self.assertEqual(self.client.post("/attendance-correction-history").status_code, 405)

        with self.connect() as connection:
            with self.assertRaises(sqlite3.DatabaseError):
                connection.execute(
                    "UPDATE attendance_correction_history SET new_status = 'absent' WHERE id = 1"
                )
            connection.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                connection.execute("DELETE FROM attendance_correction_history WHERE id = 1")
            connection.rollback()

    def test_previous_date_and_distinct_periods_keep_session_count(self):
        attendance_date = "2025-02-03"
        first_id = self.create_session(DSA, attendance_date, 1, "present")
        second_id = self.create_session(DSA, attendance_date, 2, "absent")
        self.assertEqual(self.login().status_code, 302)

        self.assertEqual(self.save_status(attendance_date, 2, "present").status_code, 302)
        with self.connect() as connection:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM attendance_sessions").fetchone()[0],
                2,
            )
            statuses = dict(
                connection.execute(
                    "SELECT attendance_session_id, status FROM attendance_records"
                ).fetchall()
            )
            history = connection.execute(
                "SELECT attendance_session_id, period FROM attendance_correction_history"
            ).fetchone()
        self.assertEqual(statuses[first_id], "present")
        self.assertEqual(statuses[second_id], "present")
        self.assertEqual((history["attendance_session_id"], history["period"]), (second_id, 2))

    def test_attendance_roster_requires_a_status_for_every_student(self):
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO students (full_name, registration_number, roll_number, class_name, section)
                VALUES ('Fixture Learner Two', 'TEST-002', '2', 'Test Class', 'A')
                """
            )
        self.assertEqual(self.login().status_code, 302)
        attendance_date = "2025-01-10"
        page = self.client.get(
            "/attendance", query_string={"attendance_date": attendance_date, "period": 1}
        )
        self.assertIn(b"Fixture Learner", page.data)
        self.assertIn(b"Fixture Learner Two", page.data)

        incomplete = self.client.post(
            "/attendance/save",
            data={
                "subject": DSA,
                "attendance_date": attendance_date,
                "period": "1",
                f"attendance_{self.student_id}": "present",
            },
        )
        self.assertEqual(incomplete.status_code, 400)
        with self.connect() as connection:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM attendance_sessions").fetchone()[0],
                0,
            )

        saved = self.client.post(
            "/attendance/save",
            data={
                "subject": DSA,
                "attendance_date": attendance_date,
                "period": "1",
                f"attendance_{self.student_id}": "present",
                "attendance_2": "absent",
            },
        )
        self.assertEqual(saved.status_code, 302)
        with self.connect() as connection:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM attendance_records").fetchone()[0],
                2,
            )

    def test_student_management_remains_available_to_authenticated_teachers(self):
        self.assertEqual(self.login().status_code, 302)
        self.assertEqual(self.client.get("/students").status_code, 200)
        created = self.client.post(
            "/students",
            data={
                "full_name": "Fixture Learner Two",
                "registration_number": "TEST-002",
                "roll_number": "2",
                "class_name": "Test Class",
                "section": "A",
            },
        )
        self.assertEqual(created.status_code, 302)
        with self.connect() as connection:
            student_id = connection.execute(
                "SELECT id FROM students WHERE registration_number = 'TEST-002'"
            ).fetchone()[0]
        self.assertEqual(self.client.get(f"/students/{student_id}/edit").status_code, 200)
        updated = self.client.post(
            f"/students/{student_id}/edit",
            data={
                "full_name": "Fixture Learner Updated",
                "registration_number": "TEST-002",
                "roll_number": "2",
                "class_name": "Test Class",
                "section": "A",
            },
        )
        self.assertEqual(updated.status_code, 302)
        deleted = self.client.post(f"/students/{student_id}/delete")
        self.assertEqual(deleted.status_code, 302)
        with self.connect() as connection:
            self.assertIsNone(
                connection.execute("SELECT id FROM students WHERE id = ?", (student_id,)).fetchone()
            )

    def test_cancelled_session_can_be_restored_without_duplicate_session(self):
        session_id = self.create_session(DSA, "2025-01-12", 1, "present")
        self.assertEqual(self.login().status_code, 302)
        self.assertEqual(self.client.post(f"/attendance/{session_id}/cancel").status_code, 302)
        cancelled = self.client.get(
            "/attendance", query_string={"attendance_date": "2025-01-12", "period": 1}
        )
        self.assertIn(b"Cancelled class", cancelled.data)
        self.assertEqual(self.save_status("2025-01-12", 1, "present").status_code, 302)
        with self.connect() as connection:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM attendance_sessions").fetchone()[0],
                1,
            )
            self.assertEqual(
                connection.execute(
                    "SELECT id, status FROM attendance_sessions WHERE id = ?", (session_id,)
                ).fetchone()["status"],
                "conducted",
            )
            self.assertEqual(
                connection.execute(
                    "SELECT status FROM attendance_records WHERE attendance_session_id = ?",
                    (session_id,),
                ).fetchone()[0],
                "present",
            )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM attendance_correction_history").fetchone()[0],
                0,
            )

    def test_audit_failure_rolls_back_attendance_update(self):
        session_id = self.create_session(DSA, "2025-01-11", 1, "present")
        self.assertEqual(self.login().status_code, 302)
        with self.connect() as connection:
            connection.execute(
                """
                CREATE TRIGGER reject_test_correction
                BEFORE INSERT ON attendance_correction_history
                BEGIN
                    SELECT RAISE(ABORT, 'test audit failure');
                END
                """
            )

        with self.assertRaises(sqlite3.IntegrityError):
            self.save_status("2025-01-11", 1, "absent")
        with self.connect() as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT status FROM attendance_records WHERE attendance_session_id = ?",
                    (session_id,),
                ).fetchone()[0],
                "present",
            )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM attendance_correction_history").fetchone()[0],
                0,
            )

    def test_subject_permissions_and_cross_subject_reports(self):
        other_session = self.create_session(DISCRETE, "2025-01-03", 1, "present")
        self.assertEqual(self.login().status_code, 302)

        self.assertEqual(
            self.client.get("/attendance", query_string={"subject": DISCRETE}).status_code,
            403,
        )
        self.assertEqual(
            self.save_status("2025-01-03", 1, "absent", subject=DISCRETE).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(f"/attendance/{other_session}/cancel").status_code, 403
        )
        self.assertEqual(
            self.client.post(f"/attendance/{other_session}/delete").status_code, 403
        )
        with self.connect() as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT status FROM attendance_records WHERE attendance_session_id = ?",
                    (other_session,),
                ).fetchone()[0],
                "present",
            )
            self.assertEqual(
                connection.execute(
                    "SELECT status FROM attendance_sessions WHERE id = ?", (other_session,)
                ).fetchone()[0],
                "conducted",
            )

        for report_subject in smartattend.SUBJECTS:
            self.assertEqual(
                self.client.get(
                    "/attendance-reports", query_string={"subject": report_subject}
                ).status_code,
                200,
            )
            self.assertEqual(
                self.client.get(
                    "/monthly-reports",
                    query_string={"subject": report_subject, "month": "2025-01"},
                ).status_code,
                200,
            )
            self.assertEqual(
                self.client.get(
                    "/exam-eligibility", query_string={"subject": report_subject}
                ).status_code,
                200,
            )

        dsa_session = self.create_session(DSA, "2025-01-04", 1, "present")
        self.assertEqual(
            self.login("discrete-teacher", DISCRETE_PASSWORD).status_code, 302
        )
        self.assertEqual(
            self.client.get("/attendance", query_string={"subject": DSA}).status_code,
            403,
        )
        self.assertEqual(
            self.save_status("2025-01-04", 1, "absent", subject=DSA).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(f"/attendance/{dsa_session}/cancel").status_code, 403
        )
        self.assertEqual(
            self.client.post(f"/attendance/{dsa_session}/delete").status_code, 403
        )

    def test_reports_dashboard_and_eligibility_recalculate_after_correction(self):
        dates = ["2025-10-01", "2025-10-02", "2025-10-03", "2025-10-04"]
        session_ids = [
            self.create_session(DSA, day, 1, "present" if index < 3 else "absent")
            for index, day in enumerate(dates)
        ]
        self.assertEqual(self.login().status_code, 302)

        before = self.client.get("/attendance-reports", query_string={"subject": DSA})
        self.assertIn(b"3</td>", before.data)
        self.assertIn(b"1</td>", before.data)
        self.assertIn(b"75.00%", before.data)
        self.assertIn(b"Meets threshold", before.data)
        monthly_before = self.client.get(
            "/monthly-reports", query_string={"subject": DSA, "month": "2025-10"}
        )
        self.assertIn(b"3 / 4", monthly_before.data)
        self.assertIn(b"75.00%", monthly_before.data)
        eligibility_before = self.client.get(
            "/exam-eligibility", query_string={"subject": DSA}
        )
        self.assertIn(b"Eligible", eligibility_before.data)
        summary_before, subjects_before, _ = smartattend.get_dashboard_statistics()
        self.assertEqual(summary_before["classes_conducted"], 4)
        self.assertEqual(subjects_before[DSA]["attendance"], 75)
        self.assertEqual(subjects_before[DSA]["teachers"], ["Fixture DSA Teacher"])

        self.assertEqual(self.save_status(dates[0], 1, "absent").status_code, 302)
        after = self.client.get("/attendance-reports", query_string={"subject": DSA})
        self.assertIn(b"2</td>", after.data)
        self.assertIn(b"50.00%", after.data)
        monthly_after = self.client.get(
            "/monthly-reports", query_string={"subject": DSA, "month": "2025-10"}
        )
        self.assertIn(b"2 / 4", monthly_after.data)
        self.assertIn(b"2</td>", monthly_after.data)
        self.assertIn(b"50.00%", monthly_after.data)
        eligibility_after = self.client.get(
            "/exam-eligibility", query_string={"subject": DSA}
        )
        self.assertIn(b"Not Eligible", eligibility_after.data)
        summary_after, subjects_after, _ = smartattend.get_dashboard_statistics()
        self.assertEqual(summary_after["classes_conducted"], 4)
        self.assertEqual(subjects_after[DSA]["attendance"], 50)
        self.assertEqual(
            len(session_ids),
            self.connect().execute("SELECT COUNT(*) FROM attendance_sessions").fetchone()[0],
        )

    def test_history_requires_authentication_and_migration_preserves_legacy_rows(self):
        self.assertEqual(self.client.get("/attendance-correction-history").status_code, 302)

        legacy_database = Path(self.tempdir.name) / "legacy.sqlite"
        connection = sqlite3.connect(legacy_database)
        with connection:
            connection.executescript(
                """
                CREATE TABLE students (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    full_name TEXT NOT NULL,
                    registration_number TEXT NOT NULL COLLATE NOCASE UNIQUE,
                    roll_number TEXT NOT NULL,
                    class_name TEXT NOT NULL,
                    section TEXT NOT NULL,
                    registered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE attendance_sessions (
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
                );
                CREATE TABLE attendance_records (
                    attendance_session_id INTEGER NOT NULL,
                    student_id INTEGER NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('present', 'absent')),
                    PRIMARY KEY (attendance_session_id, student_id),
                    FOREIGN KEY (attendance_session_id)
                        REFERENCES attendance_sessions (id) ON DELETE CASCADE,
                    FOREIGN KEY (student_id)
                        REFERENCES students (id) ON DELETE CASCADE
                );
                CREATE TABLE administrator_accounts (
                    admin_id TEXT PRIMARY KEY COLLATE NOCASE,
                    full_name TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE UNIQUE INDEX idx_single_administrator
                    ON administrator_accounts ((1));
                INSERT INTO students (id, full_name, registration_number, roll_number, class_name, section)
                VALUES (17, 'Legacy Fixture Learner', 'LEGACY-017', '17', 'Test Class', 'B');
                INSERT INTO attendance_sessions (
                    id, subject, attendance_date, period, teacher_name, teacher_subject
                ) VALUES (23, 'Data Structures and Algorithms (DSA)', '2024-12-01', 2,
                    'Legacy Fixture Teacher', 'Data Structures and Algorithms (DSA)');
                INSERT INTO attendance_records (attendance_session_id, student_id, status)
                VALUES (23, 17, 'present');
                """
            )
            connection.execute(
                """
                INSERT INTO administrator_accounts (admin_id, full_name, password_hash)
                VALUES ('legacy-admin', 'Legacy Fixture Admin', ?)
                """,
                (generate_password_hash(ADMIN_PASSWORD),),
            )
        connection.close()

        original_database = smartattend.app.config["DATABASE"]
        smartattend.app.config["DATABASE"] = str(legacy_database)
        try:
            smartattend.init_db()
            smartattend.init_db()
            connection = sqlite3.connect(legacy_database)
            with connection:
                self.assertEqual(connection.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM students").fetchone()[0], 1)
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM attendance_sessions").fetchone()[0], 1)
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM attendance_records").fetchone()[0], 1)
                administrator = connection.execute(
                    "SELECT admin_id, auth_version FROM administrator_accounts"
                ).fetchone()
                self.assertEqual(tuple(administrator), ("legacy-admin", 0))
                self.assertEqual(
                    connection.execute("SELECT id FROM attendance_sessions").fetchone()[0], 23
                )
                self.assertIn(
                    "teacher_id",
                    [row[1] for row in connection.execute("PRAGMA table_info(attendance_sessions)")],
                )
            connection.close()
        finally:
            smartattend.app.config["DATABASE"] = original_database

    def test_correction_history_features_and_permissions(self):
        # 1. Unauthenticated redirect
        unauth = self.client.get("/attendance-correction-history")
        self.assertEqual(unauth.status_code, 302)
        self.assertIn("/teacher-login", unauth.headers["Location"])

        # 2. Teacher access and permission enforcement
        self.assertEqual(self.login().status_code, 302)
        resp = self.client.get("/attendance-correction-history")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"Fixture Learner", resp.data)
        self.assertIn(b"Fixture DSA Teacher", resp.data)
        self.assertIn(b"Reset filters", resp.data)

        # Teacher forbidden on other subjects
        forbidden = self.client.get(
            "/attendance-correction-history",
            query_string={"subject": DISCRETE},
        )
        self.assertEqual(forbidden.status_code, 403)

        # 3. Create a correction: Present -> Absent
        attendance_date = "2025-10-15"
        session_id = self.create_session(DSA, attendance_date, 1, "present")
        save_res = self.save_status(attendance_date, 1, "absent")
        self.assertEqual(save_res.status_code, 302)

        # Confirm correction record is visible
        history_resp = self.client.get("/attendance-correction-history")
        self.assertEqual(history_resp.status_code, 200)
        self.assertIn(b"Fixture Learner", history_resp.data)
        self.assertIn(b"Present", history_resp.data)
        self.assertIn(b"Absent", history_resp.data)
        self.assertIn(b"1 change", history_resp.data)

        # Filter by student
        filter_student = self.client.get(
            "/attendance-correction-history",
            query_string={"student_id": self.student_id},
        )
        self.assertIn(b"1 change", filter_student.data)

        # Filter by teacher
        filter_teacher = self.client.get(
            "/attendance-correction-history",
            query_string={"teacher_id": "dsa-teacher"},
        )
        self.assertIn(b"1 change", filter_teacher.data)

        # Filter by date range matching
        filter_date_ok = self.client.get(
            "/attendance-correction-history",
            query_string={"attendance_date_from": "2025-10-01", "attendance_date_to": "2025-10-31"},
        )
        self.assertIn(b"1 change", filter_date_ok.data)

        # Filter by date range excluding
        filter_date_none = self.client.get(
            "/attendance-correction-history",
            query_string={"attendance_date_from": "2025-11-01", "attendance_date_to": "2025-11-30"},
        )
        self.assertIn(b"0 changes", filter_date_none.data)
        self.assertIn(b"No correction records found", filter_date_none.data)

        # 4. Administrator access across all subjects
        token = self.csrf_token()
        self.client.post("/logout", data={"csrf_token": token})
        self.assertEqual(self.create_web_admin().status_code, 302)
        self.assertEqual(self.admin_login("web-admin", ADMIN_PASSWORD).status_code, 302)

        admin_hist = self.client.get("/attendance-correction-history")
        self.assertEqual(admin_hist.status_code, 200)
        self.assertIn(b"All subjects", admin_hist.data)
        self.assertIn(b"Administrator audit log", admin_hist.data)
        self.assertIn(b"1 change", admin_hist.data)

        # Admin filters by specific subject
        admin_subject_filter = self.client.get(
            "/attendance-correction-history",
            query_string={"subject": DSA},
        )
        self.assertIn(b"1 change", admin_subject_filter.data)

        admin_other_subject = self.client.get(
            "/attendance-correction-history",
            query_string={"subject": DISCRETE},
        )
        self.assertIn(b"0 changes", admin_other_subject.data)


if __name__ == "__main__":
    unittest.main()