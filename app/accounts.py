"""Registration, session login and self-service profile pages."""
from datetime import date
from email.message import EmailMessage
from hashlib import sha256
import smtplib
import ssl
import re
from secrets import compare_digest, token_urlsafe

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, session, url_for
from psycopg.errors import UniqueViolation
from werkzeug.security import check_password_hash, generate_password_hash

from .db import execute, query, query_one, run_transaction, transaction
from .helpers import current_user, is_admin, to_int
from .rate_limits import limiter, reset_limit
from .teams import leave_all_teams
from .sql import load

bp = Blueprint("accounts", __name__)
SQL = load("accounts.sql")
EMAIL = re.compile(r"[^@\s]+@[^@\s]+")
DUMMY_HASH = generate_password_hash(token_urlsafe(32))


@bp.app_template_global()
def account_csrf():
    if "account_csrf" not in session:
        session["account_csrf"] = token_urlsafe(32)
    return session["account_csrf"]


def validate_form_token():
    """Runs before every request of the app (registered in create_app)."""
    if request.method == "POST":
        supplied = request.form.get("csrf_token", "").encode()
        if not compare_digest(supplied, account_csrf().encode()):
            abort(400)


def profile_fields():
    limits = {"first_name": 50, "last_name": 50, "city": 50, "district": 50, "bio": 500}
    # a line break arrives as CRLF but counts as one character, as in the text box
    values = {name: request.form.get(name, "").replace("\r\n", "\n").strip() for name in limits}
    if any(not values[name] for name in ("first_name", "last_name", "city")):
        raise ValueError("First name, last name and city are required.")
    if any(len(values[name]) > limit for name, limit in limits.items()):
        raise ValueError("A profile field is too long.")
    return values


def next_page():
    """The page of this site a guest came from (?next=/matches/12), or None.
    Only a plain path is accepted, so a link cannot lead to another site."""
    target = request.args.get("next", "")
    return target if re.fullmatch(r"(/[A-Za-z0-9_-]+)+", target) else None


@bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user():
        return redirect(url_for("accounts.profile"))
    if request.method == "POST":
        try:
            params = profile_fields()
            email = request.form.get("email", "").strip().lower()
            password = request.form.get("password", "")
            if len(email) > 254 or not EMAIL.fullmatch(email):
                raise ValueError("Enter a valid email address.")
            if not 8 <= len(password) <= 128:
                raise ValueError("Enter a password with 8 to 128 characters.")
            if password != request.form.get("password_confirm", ""):
                raise ValueError("The passwords do not match.")
            try:
                birthday = date.fromisoformat(request.form.get("birth_date", ""))
            except ValueError:
                raise ValueError("Enter a valid date of birth.") from None
            today = date.today()
            age = today.year - birthday.year - ((today.month, today.day) < (birthday.month, birthday.day))
            if birthday.year < 1900 or age < 18:
                raise ValueError("Enter a valid date of birth. Players must be at least 18.")
            params.update(email=email, birth_date=birthday, password_hash=generate_password_hash(password))
            execute(SQL["C1"], params)
        except ValueError as error:
            flash(str(error), "error")
        except UniqueViolation:
            flash("That email address is already registered.", "error")
        else:
            flash("Account created. You can now log in.", "ok")
            return redirect(url_for("accounts.login", next=next_page()))
    return render_template("accounts/register.html")


@bp.route("/login", methods=["GET", "POST"])
@limiter.limit("20 per 10 minutes", methods=["POST"])
def login():
    if current_user():
        return redirect(url_for("accounts.profile"))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = None
        if len(email) <= 254 and len(password) <= 128:
            with transaction() as conn:
                account = conn.execute(SQL["R2"], {"email": email}).fetchone()
                active = account and account["status"] == "active" and not account["locked"]
                valid = check_password_hash(account["password_hash"] if active else DUMMY_HASH, password)
                if active:
                    conn.execute(SQL["U3" if valid else "U2"], {"user_id": account["user_id"]})
                    if valid:
                        user = account
        if user:
            session.clear()
            session.update(user_id=user["user_id"], session_version=user["session_version"])
            return redirect(next_page() or url_for(
                "main.index" if user["role"] == "admin" else "accounts.profile"))
        flash("Could not log in. Check your credentials or try again later.", "error")
    return render_template("accounts/login.html")


@bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("accounts.login"))


@bp.route("/me/profile", methods=["GET", "POST"])
def profile():
    user = current_user()
    identity = {"user_id": user["user_id"]}
    if request.method == "POST":
        try:
            updated = execute(SQL["U1"], {**profile_fields(), **identity})
        except ValueError as error:
            flash(str(error), "error")
        else:
            if not updated:
                abort(404)
            flash("Profile updated.", "ok")
            return redirect(url_for("accounts.profile"))
    record = query_one(SQL["R1"], identity)
    if record is None:
        if user["role"] != "admin":
            abort(404)
        return render_template("accounts/profile.html", profile=None)
    return render_template("accounts/profile.html", profile=record,
                           teammates=query(Q()["Q-01"], identity))


def Q():
    return load("../complex_queries_m2.sql")


@bp.post("/me/profile/delete")
def delete_account():
    if request.form.get("confirm") != "yes":
        abort(400)
    user_id = current_user()["user_id"]
    identity = {"user_id": user_id}

    def work(conn):
        if conn.execute(SQL["R5"], identity).fetchone() is None:
            abort(404)
        conn.execute(load("venues_matches_crud.sql")["U-M-5"], identity)
        conn.execute(SQL["U4"], identity)
        leave_all_teams(conn, user_id)
        conn.execute(SQL["D1"], identity).fetchone()

    run_transaction(work)
    session.clear()
    flash("Your account has been deleted.", "ok")
    return redirect(url_for("accounts.login"))


@bp.get("/players/<int:user_id>")
def public_profile(user_id):
    identity = {"user_id": user_id}
    record = query_one(SQL["R1"], identity)
    if record is None:
        abort(404)
    return render_template("accounts/public_profile.html", profile=record,
                           sports=query(SQL["R4"], identity),
                           stats=query(Q()["Q-08"], identity),
                           teammates=query(Q()["Q-01"], identity))


def new_password():
    password = request.form.get("password", "")
    if not 8 <= len(password) <= 128:
        raise ValueError("Enter a password with 8 to 128 characters.")
    if password != request.form.get("password_confirm", ""):
        raise ValueError("The passwords do not match.")
    return generate_password_hash(password)


def save_password(conn, user_id, password_hash):
    identity = {"user_id": user_id}
    row = conn.execute(SQL["U6"], {**identity, "password_hash": password_hash}).fetchone()
    conn.execute(SQL["U8"], identity)
    return row


@bp.post("/me/profile/password")
def change_password():
    user_id = current_user()["user_id"]
    try:
        password_hash = new_password()
        old_password = request.form.get("old_password", "")
        with transaction() as conn:
            account = conn.execute(SQL["R5"], {"user_id": user_id}).fetchone()
            if not account or len(old_password) > 128 or not check_password_hash(
                    account["password_hash"], old_password):
                raise ValueError("The current password is incorrect.")
            row = save_password(conn, user_id, password_hash)
        session["session_version"] = row["session_version"]
        flash("Password changed.", "ok")
    except ValueError as error:
        flash(str(error), "error")
    return redirect(url_for("accounts.profile"))


@bp.get("/admin/users")
def admin_users():
    if not is_admin():
        abort(403)
    term = request.args.get("q", "").strip()[:254]
    after = to_int(request.args.get("after"))
    rows = query(SQL["R3"], {"q": term, "after": after})
    return render_template("accounts/admin_users.html", rows=rows[:50], q=term,
                           next_id=rows[49]["user_id"] if len(rows) > 50 else None,
                           activity=query(Q()["Q-02"]))


@bp.post("/admin/users/<int:user_id>")
def manage_user(user_id):
    if not is_admin():
        abort(403)
    role = request.form.get("role") or None
    status = request.form.get("status") or None
    if (role not in (None, "player", "admin") or
            status not in (None, "active", "suspended") or not (role or status)):
        abort(400)
    rows = execute(SQL["U5"], {"role": role, "status": status, "target": user_id,
                              "admin": current_user()["user_id"]})
    flash("Account updated." if rows else "This account cannot be changed.",
          "ok" if rows else "error")
    return redirect(url_for("accounts.admin_users", q=request.form.get("q", "")))


RESET_MESSAGE = "If that email is registered, a password reset link has been sent."


def token_digest(token):
    return sha256(token.encode()).hexdigest()


def send_reset_email(email, token):
    """Send the original token only by email; the database holds its digest."""
    cfg = current_app.config
    link = cfg["RESET_BASE_URL"].rstrip("/") + url_for("accounts.reset_password", token=token)
    message = EmailMessage()
    message["From"] = cfg["SMTP_FROM"]
    message["To"] = email
    message["Subject"] = "MatchMakers password reset"
    message.set_content("Open this link within 30 minutes to reset your password:\n" + link)
    with smtplib.SMTP(cfg["SMTP_HOST"], cfg["SMTP_PORT"], timeout=5) as smtp:
        if cfg["SMTP_STARTTLS"]:
            smtp.starttls(context=ssl.create_default_context())
        if cfg["SMTP_USERNAME"]:
            smtp.login(cfg["SMTP_USERNAME"], cfg["SMTP_PASSWORD"])
        smtp.send_message(message)


@bp.route("/forgot", methods=["GET", "POST"])
@reset_limit
def forgot():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        if len(email) <= 254 and EMAIL.fullmatch(email):
            account = query_one(SQL["R6"], {"email": email})
            if account:
                token = token_urlsafe(32)
                rows = execute(SQL["C2"], {"user_id": account["user_id"],
                                          "token_hash": token_digest(token)})
                if rows:
                    try:
                        send_reset_email(account["email"], token)
                    except (OSError, smtplib.SMTPException):
                        current_app.logger.warning("Password reset email could not be sent.")
        flash(RESET_MESSAGE, "ok")
        return redirect(url_for("accounts.forgot"))
    return render_template("accounts/forgot.html")


@bp.route("/reset/<token>", methods=["GET", "POST"])
@reset_limit
def reset_password(token):
    if len(token) > 128:
        abort(404)
    digest = token_digest(token)
    identity = query_one(SQL["R7"], {"token_hash": digest})
    if not identity:
        return render_template("accounts/reset.html", valid=False), 400
    if request.method == "POST":
        try:
            password_hash = new_password()
            with transaction() as conn:
                if not conn.execute(SQL["R5"], identity).fetchone():
                    raise ValueError("This reset link is invalid or expired.")
                consumed = conn.execute(SQL["U7"], {**identity, "token_hash": digest}).fetchone()
                if not consumed:
                    raise ValueError("This reset link is invalid or expired.")
                save_password(conn, identity["user_id"], password_hash)
            session.clear()
            flash("Password changed. You can now log in.", "ok")
            return redirect(url_for("accounts.login"))
        except ValueError as error:
            flash(str(error), "error")
    return render_template("accounts/reset.html", valid=True)
