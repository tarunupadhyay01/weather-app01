
import os
from urllib.parse import urlparse, unquote

import pg8000.dbapi
import requests
from dotenv import load_dotenv
from flask import (
    Flask, render_template, request, redirect,
    url_for, session, jsonify, abort
)

load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "change-this-secret-key")

DATABASE_URL = os.getenv("DATABASE_URL")
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD")
WEATHER_API_KEY = os.getenv("WEATHER_API_KEY")


# DATABASE CONNECTION
def get_db_connection():
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL is missing in .env")

    parsed = urlparse(DATABASE_URL)

    return pg8000.dbapi.connect(
        user=unquote(parsed.username),
        password=unquote(parsed.password),
        host=parsed.hostname,
        port=parsed.port or 5432,
        database=parsed.path.lstrip("/"),
        ssl_context=True,
        timeout=15
    )


# CREATE / UPDATE DATABASE TABLE
def initialize_database():
    conn = get_db_connection()

    try:
        cursor = conn.cursor()

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id BIGSERIAL PRIMARY KEY,
                name VARCHAR(100) NOT NULL,
                gender VARCHAR(20) NOT NULL,
                created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Add block status to existing users table
        cursor.execute("""
            ALTER TABLE users
            ADD COLUMN IF NOT EXISTS is_blocked BOOLEAN
            NOT NULL DEFAULT FALSE
        """)

        conn.commit()
        cursor.close()

    finally:
        conn.close()


def rows_to_dicts(cursor, rows):
    columns = [column[0] for column in cursor.description]
    return [dict(zip(columns, row)) for row in rows]


# CHECK USER ACCESS
def user_is_blocked(user_id):
    conn = get_db_connection()

    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT is_blocked FROM users WHERE id = %s",
            (user_id,)
        )
        result = cursor.fetchone()
        cursor.close()

        return result is None or result[0] is True

    finally:
        conn.close()


# HOME
@app.route("/")
def home():
    if "user_id" not in session:
        return render_template(
            "register.html",
            blocked=request.args.get("blocked")
        )

    if user_is_blocked(session["user_id"]):
        session.clear()
        return """
            <h2>Your account has been blocked.</h2>
            <p>Please contact the administrator.</p>
        """, 403

    user = {
        "id": session["user_id"],
        "name": session["user_name"],
        "gender": session["user_gender"]
    }

    return render_template("index.html", user=user)


# USER REGISTRATION
@app.route("/register", methods=["POST"])
def register():
    name = request.form.get("name", "").strip()
    gender = request.form.get("gender", "").strip()

    if not name or not gender:
        return "Name and gender are required.", 400

    if gender not in ["Male", "Female", "Other"]:
        return "Invalid gender.", 400

    if len(name) > 100:
        return "Name must be 100 characters or fewer.", 400

    conn = get_db_connection()

    try:
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO users (name, gender)
            VALUES (%s, %s)
            RETURNING id, name, gender
            """,
            (name, gender)
        )

        user = cursor.fetchone()
        conn.commit()
        cursor.close()

        session["user_id"] = user[0]
        session["user_name"] = user[1]
        session["user_gender"] = user[2]

    finally:
        conn.close()

    return redirect(url_for("home"))


# USER LOGOUT
@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("home"))


# ADMIN LOGIN
@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    error = None

    if request.method == "POST":
        username = request.form.get("username", "")
        password = request.form.get("password", "")

        if username == ADMIN_USERNAME and password == ADMIN_PASSWORD:
            session["admin_logged_in"] = True
            return redirect(url_for("admin_dashboard"))

        error = "Invalid username or password."

    return render_template("admin_login.html", error=error)


# ADMIN DASHBOARD
@app.route("/admin")
def admin_dashboard():
    if not session.get("admin_logged_in"):
        return redirect(url_for("admin_login"))

    conn = get_db_connection()

    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id, name, gender, created_at, is_blocked
            FROM users
            ORDER BY created_at DESC
        """)

        users = rows_to_dicts(cursor, cursor.fetchall())
        cursor.close()

    finally:
        conn.close()

    male_count = sum(1 for user in users if user["gender"] == "Male")
    female_count = sum(1 for user in users if user["gender"] == "Female")
    other_count = sum(1 for user in users if user["gender"] == "Other")
    blocked_count = sum(1 for user in users if user["is_blocked"])

    return render_template(
        "admin.html",
        users=users,
        total_users=len(users),
        male_count=male_count,
        female_count=female_count,
        other_count=other_count,
        blocked_count=blocked_count
    )


# ADMIN: BLOCK USER
@app.route("/admin/user/<int:user_id>/block", methods=["POST"])
def block_user(user_id):
    if not session.get("admin_logged_in"):
        abort(403)

    conn = get_db_connection()

    try:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE users SET is_blocked = TRUE WHERE id = %s",
            (user_id,)
        )
        conn.commit()
        cursor.close()

    finally:
        conn.close()

    return redirect(url_for("admin_dashboard"))


# ADMIN: UNBLOCK USER
@app.route("/admin/user/<int:user_id>/unblock", methods=["POST"])
def unblock_user(user_id):
    if not session.get("admin_logged_in"):
        abort(403)

    conn = get_db_connection()

    try:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE users SET is_blocked = FALSE WHERE id = %s",
            (user_id,)
        )
        conn.commit()
        cursor.close()

    finally:
        conn.close()

    return redirect(url_for("admin_dashboard"))


# ADMIN: PERMANENTLY DELETE USER
@app.route("/admin/user/<int:user_id>/delete", methods=["POST"])
def delete_user(user_id):
    if not session.get("admin_logged_in"):
        abort(403)

    conn = get_db_connection()

    try:
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM users WHERE id = %s",
            (user_id,)
        )
        conn.commit()
        cursor.close()

    finally:
        conn.close()

    return redirect(url_for("admin_dashboard"))


# ADMIN LOGOUT
@app.route("/admin/logout")
def admin_logout():
    session.pop("admin_logged_in", None)
    return redirect(url_for("admin_login"))


# WEATHER API
@app.route("/api/weather")
def weather():
    if "user_id" not in session:
        return jsonify({"error": "Please register first."}), 401

    if user_is_blocked(session["user_id"]):
        session.clear()
        return jsonify({"error": "Your account has been blocked."}), 403

    city = request.args.get("city", "Agra").strip()

    if not WEATHER_API_KEY:
        return jsonify({"error": "Weather API key is missing."}), 500

    try:
        response = requests.get(
            "https://api.openweathermap.org/data/2.5/weather",
            params={
                "q": city,
                "appid": WEATHER_API_KEY,
                "units": "metric"
            },
            timeout=15
        )

        data = response.json()

        if response.status_code != 200:
            return jsonify({
                "error": data.get("message", "Weather data unavailable.")
            }), response.status_code

        return jsonify(data)

    except requests.RequestException:
        return jsonify({
            "error": "Unable to connect to weather service."
        }), 503


if __name__ == "__main__":
    initialize_database()
    app.run(debug=True)
