"""Registration, session login and self-service profile pages."""
from datetime import date
import re
from secrets import compare_digest, token_urlsafe

from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for
from psycopg.errors import UniqueViolation
from werkzeug.security import check_password_hash, generate_password_hash

from .db import execute, query_one, transaction
from .helpers import current_user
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
    values = {name: request.form.get(name, "").strip() for name in limits}
    if any(not values[name] for name in ("first_name", "last_name", "city")):
        raise ValueError("First name, last name and city are required.")
    if any(len(values[name]) > limit for name, limit in limits.items()):
        raise ValueError("A profile field is too long.")
    return values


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
            return redirect(url_for("accounts.login"))
    return render_template("accounts/register.html")


@bp.route("/login", methods=["GET", "POST"])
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
            return redirect(url_for("main.index" if user["role"] == "admin" else "accounts.profile"))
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
    return render_template("accounts/profile.html", profile=record)
