import base64
import logging
import os
import secrets
import smtplib
import sqlite3
import urllib.parse
import urllib.request
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
from email.message import EmailMessage
from functools import wraps
from pathlib import Path
from urllib.parse import urlparse

from flask import (
    Flask,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from translations import (
    DEFAULT_LANG,
    GALLERY_ITEMS,
    SERVICE_KEYS,
    SUPPORTED_LANGS,
    get_translations,
)


SERVICES = SERVICE_KEYS
APPOINTMENT_STATUSES = {
    "pending": "قيد المراجعة",
    "confirmed": "مؤكد",
    "cancelled": "ملغى",
}

SESSION_IDLE_MINUTES = 30
RESET_CODE_TTL_MINUTES = 10
MAX_RESET_ATTEMPTS = 5
MAX_LOGIN_ATTEMPTS = 5
LOGIN_WINDOW_MINUTES = 10

logger = logging.getLogger("salihi_dental")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def current_lang() -> str:
    query_lang = request.args.get("lang", "").lower()
    if query_lang in SUPPORTED_LANGS:
        session["lang"] = query_lang
        return query_lang
    stored = session.get("lang", DEFAULT_LANG)
    return stored if stored in SUPPORTED_LANGS else DEFAULT_LANG


def safe_redirect_target(referrer: str | None) -> str:
    if not referrer:
        return url_for("home")
    parsed = urlparse(referrer)
    if parsed.netloc and parsed.netloc != request.host:
        return url_for("home")
    path = parsed.path or "/"
    if not path.startswith("/") or path.startswith("//"):
        return url_for("home")
    if parsed.query:
        return f"{path}?{parsed.query}"
    return path


def smtp_configured() -> bool:
    return bool(
        os.environ.get("SMTP_HOST")
        and os.environ.get("SMTP_USER")
        and os.environ.get("SMTP_PASSWORD")
    )


def twilio_configured() -> bool:
    return bool(
        os.environ.get("TWILIO_ACCOUNT_SID")
        and os.environ.get("TWILIO_AUTH_TOKEN")
        and os.environ.get("TWILIO_FROM_NUMBER")
    )


def send_reset_email(to_email: str, code: str) -> bool:
    if not smtp_configured():
        return False
    host = os.environ["SMTP_HOST"]
    port = int(os.environ.get("SMTP_PORT", "587"))
    user = os.environ["SMTP_USER"]
    password = os.environ["SMTP_PASSWORD"]
    sender = os.environ.get("SMTP_FROM", user)

    msg = EmailMessage()
    msg["Subject"] = "Salihi Dental — Admin Password Reset Code"
    msg["From"] = sender
    msg["To"] = to_email
    msg.set_content(
        f"Your Salihi Dental admin password reset code is: {code}\n\n"
        f"This code expires in {RESET_CODE_TTL_MINUTES} minutes. "
        "If you did not request this reset, you can safely ignore this email."
    )
    with smtplib.SMTP(host, port, timeout=10) as server:
        server.starttls()
        server.login(user, password)
        server.send_message(msg)
    return True


def send_reset_sms(to_phone: str, code: str) -> bool:
    if not twilio_configured():
        return False
    sid = os.environ["TWILIO_ACCOUNT_SID"]
    token = os.environ["TWILIO_AUTH_TOKEN"]
    from_num = os.environ["TWILIO_FROM_NUMBER"]
    url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
    body = urllib.parse.urlencode(
        {
            "To": to_phone,
            "From": from_num,
            "Body": (
                f"Salihi Dental admin reset code: {code} "
                f"(valid {RESET_CODE_TTL_MINUTES} min)."
            ),
        }
    ).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST")
    auth = base64.b64encode(f"{sid}:{token}".encode("utf-8")).decode("ascii")
    req.add_header("Authorization", f"Basic {auth}")
    with urllib.request.urlopen(req, timeout=10) as resp:
        return 200 <= resp.status < 300


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("FLASK_SECRET_KEY") or secrets.token_hex(32),
        DATABASE=os.path.join(app.instance_path, "salihi_dental.sqlite3"),
        ADMIN_PASSWORD=os.environ.get("SALIHI_ADMIN_PASSWORD", ""),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "").lower()
        in {"1", "true", "yes"},
    )
    if test_config:
        app.config.update(test_config)

    os.makedirs(app.instance_path, exist_ok=True)
    initialize_database(app.config["DATABASE"], app.config["ADMIN_PASSWORD"])

    @app.before_request
    def protect_forms():
        if request.method == "POST":
            submitted_token = request.form.get("csrf_token", "")
            session_token = session.get("csrf_token", "")
            if not session_token or not secrets.compare_digest(
                submitted_token, session_token
            ):
                t = get_translations(current_lang())
                abort(400, description=t["flash_csrf"])

    @app.after_request
    def add_security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "style-src 'self' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com; "
            "script-src 'self'; "
            "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
            "base-uri 'self'; frame-ancestors 'none'"
        )
        return response

    @app.context_processor
    def provide_template_helpers():
        def csrf_token():
            if "csrf_token" not in session:
                session["csrf_token"] = secrets.token_urlsafe(32)
            return session["csrf_token"]

        lang = current_lang()
        t = get_translations(lang)
        return {
            "csrf_token": csrf_token,
            "services": SERVICES,
            "lang": lang,
            "t": t,
            "supported_langs": SUPPORTED_LANGS,
            "gallery_items": GALLERY_ITEMS,
        }

    @app.teardown_appcontext
    def close_database(_error=None):
        connection = g.pop("database", None)
        if connection is not None:
            connection.close()

    @app.route("/lang/<string:lang_code>")
    def switch_language(lang_code):
        if lang_code in SUPPORTED_LANGS:
            session["lang"] = lang_code
        return redirect(safe_redirect_target(request.referrer))

    @app.route("/")
    def home():
        connection = get_database()
        opening_hours = connection.execute(
            "SELECT value FROM settings WHERE key = 'opening_hours'"
        ).fetchone()["value"]
        return render_template(
            "index.html", opening_hours=opening_hours, today=date.today().isoformat()
        )

    @app.route("/appointments", methods=["POST"])
    def request_appointment():
        t = get_translations(current_lang())
        name = request.form.get("name", "").strip()
        phone = request.form.get("phone", "").strip()
        service = request.form.get("service", "").strip()
        preferred_date = request.form.get("preferred_date", "").strip()
        preferred_time = request.form.get("preferred_time", "").strip()

        if not name or len(name) > 100:
            flash(t["flash_name"], "error")
            return redirect(url_for("home") + "#booking")
        if not phone or len(phone) > 25 or sum(ch.isdigit() for ch in phone) < 7:
            flash(t["flash_phone"], "error")
            return redirect(url_for("home") + "#booking")
        if service not in SERVICES:
            flash(t["flash_service"], "error")
            return redirect(url_for("home") + "#booking")
        try:
            requested_day = date.fromisoformat(preferred_date)
            time.fromisoformat(preferred_time)
        except ValueError:
            flash(t["flash_datetime"], "error")
            return redirect(url_for("home") + "#booking")
        if requested_day < date.today():
            flash(t["flash_past_date"], "error")
            return redirect(url_for("home") + "#booking")

        connection = get_database()
        connection.execute(
            """
            INSERT INTO appointments
                (name, phone, service, preferred_date, preferred_time, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                name,
                phone,
                service,
                preferred_date,
                preferred_time,
                utcnow().isoformat(timespec="seconds"),
            ),
        )
        connection.commit()
        flash(t["flash_booked"], "success")
        return redirect(url_for("home") + "#booking")

    @app.route("/admin/login", methods=["GET", "POST"])
    def admin_login():
        t = get_translations(current_lang())
        connection = get_database()
        admin = connection.execute(
            "SELECT password_hash FROM admin_account WHERE id = 1"
        ).fetchone()
        if not admin or not admin["password_hash"]:
            abort(503, description=t["flash_admin_disabled"])

        if request.method == "POST":
            client_ip = request.remote_addr or "unknown"
            cutoff = (utcnow() - timedelta(minutes=LOGIN_WINDOW_MINUTES)).isoformat(
                timespec="seconds"
            )
            connection.execute(
                "DELETE FROM login_attempts WHERE attempted_at < ?", (cutoff,)
            )
            recent_fails = connection.execute(
                "SELECT COUNT(*) AS c FROM login_attempts WHERE ip = ?", (client_ip,)
            ).fetchone()["c"]
            if recent_fails >= MAX_LOGIN_ATTEMPTS:
                connection.commit()
                flash(t["flash_rate_limit"], "error")
                return render_template("admin_login.html"), 429

            password = request.form.get("password", "")
            if check_password_hash(admin["password_hash"], password):
                # Rotate single exclusive session token (kicks out any other session)
                new_token = secrets.token_urlsafe(32)
                now_iso = utcnow().isoformat(timespec="seconds")
                connection.execute(
                    "DELETE FROM login_attempts WHERE ip = ?", (client_ip,)
                )
                connection.execute(
                    """
                    UPDATE admin_account
                    SET active_session_token = ?, session_last_seen = ?
                    WHERE id = 1
                    """,
                    (new_token, now_iso),
                )
                connection.commit()

                lang_before = session.get("lang", DEFAULT_LANG)
                session.clear()
                session["admin_logged_in"] = True
                session["admin_session_token"] = new_token
                session["lang"] = lang_before
                flash(t["flash_login_ok"], "success")
                return redirect(url_for("admin_dashboard"))

            connection.execute(
                "INSERT INTO login_attempts (ip, attempted_at) VALUES (?, ?)",
                (client_ip, utcnow().isoformat(timespec="seconds")),
            )
            connection.commit()
            flash(t["flash_login_err"], "error")
        return render_template("admin_login.html")

    @app.route("/admin/forgot-password", methods=["GET", "POST"])
    def admin_forgot_password():
        t = get_translations(current_lang())
        connection = get_database()
        admin = connection.execute(
            "SELECT recovery_email, recovery_phone FROM admin_account WHERE id = 1"
        ).fetchone()

        if request.method == "POST":
            channel = request.form.get("channel", "email").strip().lower()
            destination = request.form.get("destination", "").strip()
            if channel not in ("email", "sms"):
                channel = "email"

            saved_email = (admin["recovery_email"] or "").strip().lower() if admin else ""
            saved_phone = (admin["recovery_phone"] or "").strip() if admin else ""

            if not saved_email and not saved_phone:
                flash(t["flash_recovery_not_set"], "error")
                return render_template("admin_forgot_password.html")

            def normalize_phone(p: str) -> str:
                return "".join(ch for ch in p if ch.isdigit())

            matched = False
            target = ""
            if channel == "email" and saved_email and destination.lower() == saved_email:
                matched = True
                target = saved_email
            elif (
                channel == "sms"
                and saved_phone
                and normalize_phone(destination)
                and normalize_phone(destination) == normalize_phone(saved_phone)
            ):
                matched = True
                target = saved_phone

            dev_logged = False
            if matched:
                code = f"{secrets.randbelow(1_000_000):06d}"
                expires_at = (
                    utcnow() + timedelta(minutes=RESET_CODE_TTL_MINUTES)
                ).isoformat(timespec="seconds")
                connection.execute("UPDATE password_resets SET used = 1 WHERE used = 0")
                connection.execute(
                    """
                    INSERT INTO password_resets (code_hash, channel, expires_at, attempts, used)
                    VALUES (?, ?, ?, 0, 0)
                    """,
                    (generate_password_hash(code), channel, expires_at),
                )
                connection.commit()

                sent = False
                try:
                    if channel == "email":
                        sent = send_reset_email(target, code)
                    else:
                        sent = send_reset_sms(target, code)
                except Exception as exc:
                    logger.warning("Reset code delivery failed: %s", exc)
                    sent = False

                if not sent:
                    dev_logged = True
                    # Logged ONLY to the server terminal/log (never exposed in HTML)
                    print(
                        f"[SALIHI DENTAL RESET CODE via {channel.upper()} to {target}] {code}",
                        flush=True,
                    )

            flash(t["flash_reset_sent"], "success")
            if dev_logged:
                flash(t["flash_reset_dev_log"], "error")
            return redirect(url_for("admin_reset_password"))

        return render_template(
            "admin_forgot_password.html",
            smtp_ready=smtp_configured(),
            twilio_ready=twilio_configured(),
        )

    @app.route("/admin/reset-password", methods=["GET", "POST"])
    def admin_reset_password():
        t = get_translations(current_lang())
        connection = get_database()
        if request.method == "POST":
            code = request.form.get("code", "").strip()
            new_pw = request.form.get("new_password", "")
            confirm_pw = request.form.get("confirm_password", "")

            if len(new_pw) < 6:
                flash(t["flash_pw_short"], "error")
                return render_template("admin_reset_password.html")
            if new_pw != confirm_pw:
                flash(t["flash_pw_mismatch"], "error")
                return render_template("admin_reset_password.html")

            reset_row = connection.execute(
                """
                SELECT * FROM password_resets
                WHERE used = 0
                ORDER BY id DESC LIMIT 1
                """
            ).fetchone()
            if not reset_row:
                flash(t["flash_reset_invalid"], "error")
                return render_template("admin_reset_password.html")

            if reset_row["attempts"] >= MAX_RESET_ATTEMPTS:
                connection.execute(
                    "UPDATE password_resets SET used = 1 WHERE id = ?",
                    (reset_row["id"],),
                )
                connection.commit()
                flash(t["flash_reset_locked"], "error")
                return redirect(url_for("admin_forgot_password"))

            expires_at = datetime.fromisoformat(reset_row["expires_at"])
            if utcnow() > expires_at:
                connection.execute(
                    "UPDATE password_resets SET used = 1 WHERE id = ?",
                    (reset_row["id"],),
                )
                connection.commit()
                flash(t["flash_reset_invalid"], "error")
                return redirect(url_for("admin_forgot_password"))

            if not check_password_hash(reset_row["code_hash"], code):
                connection.execute(
                    "UPDATE password_resets SET attempts = attempts + 1 WHERE id = ?",
                    (reset_row["id"],),
                )
                connection.commit()
                flash(t["flash_reset_invalid"], "error")
                return render_template("admin_reset_password.html")

            # Valid code: update password, invalidate OTP, kill any active session
            now_iso = utcnow().isoformat(timespec="seconds")
            connection.execute(
                "UPDATE password_resets SET used = 1 WHERE id = ?", (reset_row["id"],)
            )
            connection.execute(
                """
                UPDATE admin_account
                SET password_hash = ?, active_session_token = NULL, updated_at = ?
                WHERE id = 1
                """,
                (generate_password_hash(new_pw), now_iso),
            )
            connection.commit()

            lang_before = session.get("lang", DEFAULT_LANG)
            session.clear()
            session["lang"] = lang_before
            flash(t["flash_pw_changed"], "success")
            return redirect(url_for("admin_login"))

        return render_template("admin_reset_password.html")

    @app.route("/admin")
    @admin_required
    def admin_dashboard():
        connection = get_database()
        all_rows = connection.execute(
            "SELECT * FROM appointments ORDER BY created_at DESC"
        ).fetchall()

        stats = {
            "total": len(all_rows),
            "pending": sum(1 for r in all_rows if r["status"] == "pending"),
            "confirmed": sum(1 for r in all_rows if r["status"] == "confirmed"),
            "cancelled": sum(1 for r in all_rows if r["status"] == "cancelled"),
        }

        status_filter = request.args.get("status", "all").strip().lower()
        if status_filter not in ("all", "pending", "confirmed", "cancelled"):
            status_filter = "all"
        search_query = request.args.get("q", "").strip()

        appointments = all_rows
        if status_filter != "all":
            appointments = [r for r in appointments if r["status"] == status_filter]
        if search_query:
            q_lower = search_query.lower()
            appointments = [
                r
                for r in appointments
                if q_lower in r["name"].lower() or q_lower in r["phone"].lower()
            ]

        opening_hours = connection.execute(
            "SELECT value FROM settings WHERE key = 'opening_hours'"
        ).fetchone()["value"]

        admin = connection.execute(
            "SELECT recovery_email, recovery_phone FROM admin_account WHERE id = 1"
        ).fetchone()

        t = get_translations(current_lang())
        return render_template(
            "admin_dashboard.html",
            appointments=appointments,
            stats=stats,
            status_filter=status_filter,
            search_query=search_query,
            opening_hours=opening_hours,
            recovery_email=admin["recovery_email"] if admin else "",
            recovery_phone=admin["recovery_phone"] if admin else "",
            smtp_ready=smtp_configured(),
            twilio_ready=twilio_configured(),
            appointment_statuses=t["statuses"],
        )

    @app.route("/admin/settings/recovery", methods=["POST"])
    @admin_required
    def update_recovery_info():
        t = get_translations(current_lang())
        email = request.form.get("recovery_email", "").strip()
        phone = request.form.get("recovery_phone", "").strip()
        connection = get_database()
        connection.execute(
            """
            UPDATE admin_account
            SET recovery_email = ?, recovery_phone = ?, updated_at = ?
            WHERE id = 1
            """,
            (email[:160], phone[:30], utcnow().isoformat(timespec="seconds")),
        )
        connection.commit()
        flash(t["flash_recovery_saved"], "success")
        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/settings/password", methods=["POST"])
    @admin_required
    def change_admin_password():
        t = get_translations(current_lang())
        current_pw = request.form.get("current_password", "")
        new_pw = request.form.get("new_password", "")
        confirm_pw = request.form.get("confirm_password", "")

        connection = get_database()
        admin = connection.execute(
            "SELECT password_hash FROM admin_account WHERE id = 1"
        ).fetchone()
        if not admin or not check_password_hash(admin["password_hash"], current_pw):
            flash(t["flash_pw_wrong"], "error")
            return redirect(url_for("admin_dashboard"))
        if len(new_pw) < 6:
            flash(t["flash_pw_short"], "error")
            return redirect(url_for("admin_dashboard"))
        if new_pw != confirm_pw:
            flash(t["flash_pw_mismatch"], "error")
            return redirect(url_for("admin_dashboard"))

        connection.execute(
            """
            UPDATE admin_account
            SET password_hash = ?, active_session_token = NULL, updated_at = ?
            WHERE id = 1
            """,
            (generate_password_hash(new_pw), utcnow().isoformat(timespec="seconds")),
        )
        connection.commit()

        lang_before = session.get("lang", DEFAULT_LANG)
        session.clear()
        session["lang"] = lang_before
        flash(t["flash_pw_changed"], "success")
        return redirect(url_for("admin_login"))

    @app.route("/admin/appointments/<int:appointment_id>/status", methods=["POST"])
    @admin_required
    def update_appointment_status(appointment_id):
        t = get_translations(current_lang())
        status = request.form.get("status", "")
        if status not in APPOINTMENT_STATUSES:
            abort(400, description=t["flash_status_err"])
        connection = get_database()
        result = connection.execute(
            "UPDATE appointments SET status = ? WHERE id = ?",
            (status, appointment_id),
        )
        connection.commit()
        if result.rowcount == 0:
            abort(404)
        flash(t["flash_status_ok"], "success")
        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/appointments/<int:appointment_id>/delete", methods=["POST"])
    @admin_required
    def delete_appointment(appointment_id):
        t = get_translations(current_lang())
        connection = get_database()
        result = connection.execute(
            "DELETE FROM appointments WHERE id = ?", (appointment_id,)
        )
        connection.commit()
        if result.rowcount == 0:
            abort(404)
        flash(t["flash_deleted"], "success")
        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/settings/opening-hours", methods=["POST"])
    @admin_required
    def update_opening_hours():
        t = get_translations(current_lang())
        opening_hours = request.form.get("opening_hours", "").strip()
        if not opening_hours or len(opening_hours) > 500:
            flash(t["flash_hours_err"], "error")
            return redirect(url_for("admin_dashboard"))
        connection = get_database()
        connection.execute(
            """
            INSERT INTO settings (key, value) VALUES ('opening_hours', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (opening_hours,),
        )
        connection.commit()
        flash(t["flash_hours_ok"], "success")
        return redirect(url_for("admin_dashboard"))

    @app.route("/admin/logout", methods=["POST"])
    @admin_required
    def admin_logout():
        lang_before = session.get("lang", DEFAULT_LANG)
        t = get_translations(lang_before)
        connection = get_database()
        connection.execute(
            "UPDATE admin_account SET active_session_token = NULL WHERE id = 1"
        )
        connection.commit()
        session.clear()
        session["lang"] = lang_before
        flash(t["flash_logout"], "success")
        return redirect(url_for("home"))

    return app


def admin_required(view):
    @wraps(view)
    def wrapped_view(**kwargs):
        if not session.get("admin_logged_in") or not session.get("admin_session_token"):
            return redirect(url_for("admin_login"))

        connection = get_database()
        admin = connection.execute(
            "SELECT active_session_token, session_last_seen FROM admin_account WHERE id = 1"
        ).fetchone()
        t = get_translations(current_lang())

        if not admin or not admin["active_session_token"]:
            session.pop("admin_logged_in", None)
            session.pop("admin_session_token", None)
            return redirect(url_for("admin_login"))

        if not secrets.compare_digest(
            session["admin_session_token"], admin["active_session_token"]
        ):
            session.pop("admin_logged_in", None)
            session.pop("admin_session_token", None)
            flash(t["flash_session_replaced"], "error")
            return redirect(url_for("admin_login"))

        if admin["session_last_seen"]:
            last_seen = datetime.fromisoformat(admin["session_last_seen"])
            if utcnow() - last_seen > timedelta(minutes=SESSION_IDLE_MINUTES):
                connection.execute(
                    "UPDATE admin_account SET active_session_token = NULL WHERE id = 1"
                )
                connection.commit()
                session.pop("admin_logged_in", None)
                session.pop("admin_session_token", None)
                flash(t["flash_session_replaced"], "error")
                return redirect(url_for("admin_login"))

        connection.execute(
            "UPDATE admin_account SET session_last_seen = ? WHERE id = 1",
            (utcnow().isoformat(timespec="seconds"),),
        )
        connection.commit()
        return view(**kwargs)

    return wrapped_view


def get_database():
    if "database" not in g:
        from flask import current_app

        g.database = sqlite3.connect(current_app.config["DATABASE"])
        g.database.row_factory = sqlite3.Row
    return g.database


def initialize_database(database_path, env_admin_password: str = ""):
    Path(database_path).parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database_path)) as connection:
        with connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS appointments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    phone TEXT NOT NULL,
                    service TEXT NOT NULL,
                    preferred_date TEXT NOT NULL,
                    preferred_time TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending'
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                INSERT OR IGNORE INTO settings (key, value)
                VALUES ('opening_hours', 'يرجى الاتصال بالعيادة لمعرفة أوقات العمل.')
                """
            )
            # Strictly ONE admin account enforced at the database level
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS admin_account (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    password_hash TEXT NOT NULL,
                    recovery_email TEXT NOT NULL DEFAULT '',
                    recovery_phone TEXT NOT NULL DEFAULT '',
                    active_session_token TEXT,
                    session_last_seen TEXT,
                    updated_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS password_resets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    code_hash TEXT NOT NULL,
                    channel TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    used INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS login_attempts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ip TEXT NOT NULL,
                    attempted_at TEXT NOT NULL
                )
                """
            )
            if env_admin_password:
                now_iso = utcnow().isoformat(timespec="seconds")
                pw_hash = generate_password_hash(env_admin_password)
                connection.execute(
                    """
                    INSERT INTO admin_account (id, password_hash, updated_at)
                    VALUES (1, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        password_hash = excluded.password_hash,
                        updated_at = excluded.updated_at
                    """,
                    (pw_hash, now_iso),
                )


app = create_app()


if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG", "").lower() in {"1", "true", "yes"})
