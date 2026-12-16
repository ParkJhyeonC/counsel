from __future__ import annotations

import os
import re
import sqlite3
import uuid
import zipfile
import ipaddress
import socket
import sys
import csv
import hashlib
import hmac
import secrets
import struct
import threading
import webbrowser
import shutil
import tempfile
from urllib import error as url_error
from urllib import request as url_request
from urllib.parse import urlsplit, urlunsplit
import json
from io import BytesIO
from importlib import import_module, util as importlib_util
from calendar import Calendar, monthrange
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from flask import (
    Flask,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    send_file,
    send_from_directory,
    url_for,
    has_app_context,
)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename
from openpyxl import Workbook, load_workbook

BASE_DIR = Path(__file__).resolve().parent
ALLOWED_EXTENSIONS = {"pdf", "png", "jpg", "jpeg", "gif", "webp", "heic", "doc", "docx", "hwp", "hwpx", "xls", "xlsx", "ppt", "pptx", "txt", "zip"}

PROJECT_ROOT = BASE_DIR
TEMPLATE_DIR = PROJECT_ROOT / "templates"
STATIC_DIR = PROJECT_ROOT / "static"


def get_runtime_data_dir() -> Path:
    configured = os.environ.get("COUNSELOG_DATA_DIR", "").strip()
    if configured:
        return Path(configured).expanduser()

    if getattr(sys, "frozen", False):
        local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app_data:
            return Path(local_app_data) / "counselog" / "data"
        return Path.home() / "AppData" / "Local" / "counselog" / "data"

    return PROJECT_ROOT / "data"


DATA_DIR = get_runtime_data_dir()
DB_PATH = DATA_DIR / "counsel.db"
UPLOAD_DIR = DATA_DIR / "uploads"
BACKUP_DIR = DATA_DIR / "backups"
PROMO_DIR = DATA_DIR / "tmp"
DEFAULT_SERVER_HOST = "0.0.0.0"
DEFAULT_SERVER_PORT = 5000
DEFAULT_BROWSER_HOST = "localhost"
MAX_BACKUP_FILES = 10
LOCK_TIMEOUT_SECONDS = 30 * 60
CASE_CONCEPT_THEORIES: list[dict[str, str]] = [
    {"value": "integrative", "label": "통합적 관점(기본)", "guide": "인지·정서·행동·관계·환경 요인을 통합적으로 사례개념화하라."},
    {"value": "cbt", "label": "인지행동치료(CBT)", "guide": "자동사고-핵심신념-행동 패턴의 연쇄와 유지기제를 중심으로 분석하라."},
    {"value": "solution_focused", "label": "해결중심(SFBT)", "guide": "문제보다 예외, 강점, 목표, 작은 변화의 실행계획을 강조하라."},
    {"value": "person_centered", "label": "인간중심", "guide": "공감·수용·진정성 관점에서 정서경험과 관계적 의미를 중심으로 기술하라."},
    {"value": "reality_therapy", "label": "현실치료/선택이론", "guide": "욕구충족, 현재 선택, 책임, 실행가능한 계획(WDEP)을 중심으로 정리하라."},
    {"value": "family_system", "label": "가족체계", "guide": "가족 상호작용, 경계, 의사소통, 반복패턴 등 체계 관점의 유지요인을 포함하라."},
]



def validate_project_layout() -> None:
    required_files = [
        TEMPLATE_DIR / "index.html",
        TEMPLATE_DIR / "base.html",
        STATIC_DIR / "style.css",
    ]
    missing = [str(path) for path in required_files if not path.exists()]
    if missing:
        raise FileNotFoundError(
            "프로젝트 폴더 구조를 찾을 수 없습니다. templates/static 파일이 같은 프로젝트 루트에 있어야 합니다. "
            f"누락 파일: {missing}"
        )


def get_server_port() -> int:
    for key in ("COUNSELOG_PORT", "FLASK_RUN_PORT"):
        raw_value = os.environ.get(key, "").strip()
        if not raw_value:
            continue
        try:
            port = int(raw_value)
        except ValueError:
            continue
        if 1 <= port <= 65535:
            return port
    return DEFAULT_SERVER_PORT


def get_server_host() -> str:
    return os.environ.get("COUNSELOG_BIND_HOST", "").strip() or os.environ.get("FLASK_RUN_HOST", "").strip() or DEFAULT_SERVER_HOST


def get_server_share_host() -> str:
    preferred = os.environ.get("COUNSELOG_PUBLIC_HOST", "").strip()
    if preferred:
        return preferred

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            candidate = sock.getsockname()[0].strip()
            if candidate and not candidate.startswith("127."):
                return candidate
    except OSError:
        pass

    return DEFAULT_BROWSER_HOST


def read_app_setting_value(key: str, default: str = "") -> str:
    if has_app_context():
        return get_app_setting(key, default)

    if not DB_PATH.exists():
        return default

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
    except sqlite3.OperationalError:
        return default
    finally:
        conn.close()

    if row and row["value"] is not None:
        return str(row["value"])
    return default


def normalize_access_url(raw_value: str, *, default_host: str | None = None, default_port: int | None = None) -> str:
    cleaned = (raw_value or "").strip()
    default_host = (default_host or DEFAULT_BROWSER_HOST).strip() or DEFAULT_BROWSER_HOST
    default_port = default_port or get_server_port()
    if not cleaned:
        return f"http://{default_host}:{default_port}"

    if "://" not in cleaned:
        cleaned = f"http://{cleaned}"

    parsed = urlsplit(cleaned)
    scheme = parsed.scheme or "http"
    netloc = parsed.netloc or parsed.path
    path = parsed.path if parsed.netloc else ""

    if not netloc:
        netloc = default_host

    host_port = netloc.rsplit("@", 1)[-1]
    if ":" not in host_port and scheme == "http" and default_port not in {80, 443}:
        netloc = f"{netloc}:{default_port}"

    normalized_path = path.rstrip("/") if path and path != "/" else ""
    return urlunsplit((scheme, netloc, normalized_path, parsed.query, parsed.fragment))


def get_public_base_url() -> str:
    configured = os.environ.get("COUNSELOG_PUBLIC_URL", "").strip()
    if configured:
        return normalize_access_url(configured)

    configured = read_app_setting_value("public_base_url", "").strip()
    if configured:
        return normalize_access_url(configured)

    return normalize_access_url("", default_host=get_server_share_host())


def get_launch_url() -> str:
    override = os.environ.get("COUNSELOG_START_URL", "").strip()
    if override:
        return normalize_access_url(override)
    return get_public_base_url()


def is_loopback_client(raw_address: str) -> bool:
    candidate = (raw_address or "").strip()
    if not candidate:
        return False

    if candidate.lower() == "localhost":
        return True

    zone_sep = candidate.find("%")
    if zone_sep != -1:
        candidate = candidate[:zone_sep]

    try:
        return ipaddress.ip_address(candidate).is_loopback
    except ValueError:
        return False


def get_request_client_address() -> str:
    # X-Forwarded-For는 누구나 위조할 수 있어, 프록시 뒤에서 돌릴 때만(COUNSELOG_TRUST_PROXY=1) 믿습니다.
    if os.environ.get("COUNSELOG_TRUST_PROXY", "").strip() == "1":
        forwarded_for = request.headers.get("X-Forwarded-For", "").split(",", 1)[0].strip()
        if forwarded_for:
            return forwarded_for
    return (request.remote_addr or "").strip()


def load_or_create_secret_key() -> str:
    env_key = os.environ.get("SECRET_KEY", "").strip()
    if env_key:
        return env_key
    key_path = DATA_DIR / ".secret_key"
    try:
        existing = key_path.read_text(encoding="utf-8").strip()
        if existing:
            return existing
    except OSError:
        pass
    key = secrets.token_hex(32)
    key_path.parent.mkdir(parents=True, exist_ok=True)
    key_path.write_text(key, encoding="utf-8")
    try:
        os.chmod(key_path, 0o600)
    except OSError:
        pass
    return key


LOGIN_FAILURES: dict[str, list[float]] = {}
LOGIN_FAILURE_LIMIT = 5
LOGIN_FAILURE_WINDOW_SECONDS = 300
LOGIN_LOCKOUT_SECONDS = 60
LOGIN_FAILURES_LOCK = threading.Lock()


def login_attempt_key(scope: str) -> str:
    return f"{scope}:{get_request_client_address()}"


def login_blocked_seconds(scope: str) -> int:
    now = datetime.now().timestamp()
    with LOGIN_FAILURES_LOCK:
        recent = [t for t in LOGIN_FAILURES.get(login_attempt_key(scope), []) if now - t < LOGIN_FAILURE_WINDOW_SECONDS]
        LOGIN_FAILURES[login_attempt_key(scope)] = recent
        if len(recent) >= LOGIN_FAILURE_LIMIT:
            return max(1, int(LOGIN_LOCKOUT_SECONDS - (now - recent[-1])))
    return 0


def record_login_failure(scope: str) -> None:
    with LOGIN_FAILURES_LOCK:
        LOGIN_FAILURES.setdefault(login_attempt_key(scope), []).append(datetime.now().timestamp())


def clear_login_failures(scope: str) -> None:
    with LOGIN_FAILURES_LOCK:
        LOGIN_FAILURES.pop(login_attempt_key(scope), None)


CSRF_FORM_RE = re.compile(r"(<form\b[^>]*\bmethod\s*=\s*[\"']?post[\"']?[^>]*>)", re.IGNORECASE)


FLASH_ERROR_WORDS = ("실패", "올바르지", "오류", "필수", "만료", "일치하지", "찾을 수 없", "선택해 주세요", "비워둘 수 없", "덮어쓰지 않은", "다시 시도", "할 수 없", "건너뛰")


def flash_is_error(category: str, message: str) -> bool:
    if category in {"error", "danger", "warning"}:
        return True
    return any(word in (message or "") for word in FLASH_ERROR_WORDS)


def get_csrf_token() -> str:
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def is_valid_csrf_request() -> bool:
    expected = session.get("_csrf_token", "")
    supplied = request.form.get("_csrf", "") or request.headers.get("X-CSRF-Token", "")
    return bool(expected) and bool(supplied) and hmac.compare_digest(str(expected), str(supplied))


def is_remote_client_request() -> bool:
    return not is_loopback_client(get_request_client_address())


def create_app() -> Flask:
    validate_project_layout()

    app = Flask(
        __name__,
        template_folder=str(TEMPLATE_DIR),
        static_folder=str(STATIC_DIR),
    )
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    app.secret_key = load_or_create_secret_key()
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024
    app.jinja_env.globals["csrf_token"] = get_csrf_token
    app.jinja_env.filters["flash_is_error"] = flash_is_error
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    init_db()

    @app.before_request
    def before_request() -> Any:
        if request.method == "POST" and not app.config.get("CSRF_DISABLED") and not is_valid_csrf_request():
            if request.is_json or request.headers.get("X-CSRF-Token") is not None:
                return jsonify({"ok": False, "error": "보안 토큰이 만료되었습니다. 페이지를 새로고침한 뒤 다시 시도해 주세요."}), 400
            flash("보안 토큰이 만료되었습니다. 다시 시도해 주세요.")
            return redirect(request.referrer or url_for("index"))
        g.db = get_db()
        security_configured = is_security_configured()
        g.security_configured = security_configured
        g.remote_client_request = is_remote_client_request()

        endpoint = request.endpoint or ""
        exempt_endpoints = {
            "security_setup",
            "unlock_screen",
            "unlock_submit",
            "lock_now",
            "password_reset",
            "static",
            "favicon",
        }
        is_homeroom_endpoint = endpoint.startswith("homeroom_")

        if not security_configured and endpoint not in {"security_setup", "static", "favicon"} and not is_homeroom_endpoint:
            return redirect(url_for("security_setup"))

        if security_configured and endpoint not in exempt_endpoints and not is_homeroom_endpoint:
            now_ts = int(datetime.now().timestamp())
            client_address = get_request_client_address()
            last_activity = int(session.get("last_activity", now_ts))
            is_unlocked = bool(session.get("is_unlocked", False))

            if g.remote_client_request and session.get("remote_unlock_verified_for") != client_address:
                session["is_unlocked"] = False
                session["last_activity"] = now_ts
                return redirect(url_for("unlock_screen"))

            lock_timeout_seconds = get_lock_timeout_seconds()
            if is_unlocked and now_ts - last_activity > lock_timeout_seconds:
                session["is_unlocked"] = False
                session.pop("remote_unlock_verified_for", None)
                flash(f"{lock_timeout_seconds // 60}분 이상 활동이 없어 화면이 잠겼습니다.")
                return redirect(url_for("unlock_screen"))

            if not session.get("is_unlocked", False):
                return redirect(url_for("unlock_screen"))

            session["last_activity"] = now_ts

        if security_configured and session.get("is_unlocked", False):
            maybe_run_google_form_pull_auto()

    @app.after_request
    def add_security_headers(response: Any) -> Any:
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        if response.mimetype == "text/html" and not response.direct_passthrough:
            body = response.get_data(as_text=True)
            if "<form" in body.lower():
                token = get_csrf_token()
                hidden = f'<input type="hidden" name="_csrf" value="{token}">'
                new_body = CSRF_FORM_RE.sub(lambda m: m.group(1) + hidden, body)
                if new_body != body:
                    response.set_data(new_body)
        return response

    @app.teardown_request
    def teardown_request(exception: Exception | None) -> None:
        db = g.pop("db", None)
        if db is not None:
            db.close()

    @app.context_processor
    def inject_global_branding() -> dict[str, str]:
        school_name = get_app_setting("school_name", "정동고등학교")
        app_title = f"{school_name} 카운슬로그"
        vacation_dday_text = get_vacation_dday_text(datetime.now().date())
        unread_notification_count = 0
        recent_notifications: list[sqlite3.Row] = []
        active_absence_badge = 0
        if is_security_configured() and session.get("is_unlocked", False):
            unread_notification_count = get_unread_notification_count()
            recent_notifications = get_recent_notifications(5)
            try:
                row = query_db("SELECT COUNT(*) AS cnt FROM unexcused_absences WHERE is_active = 1", one=True)
                active_absence_badge = int(row["cnt"] or 0)
            except sqlite3.Error:
                active_absence_badge = 0

        logo_candidates = ("logo.png", "logo.svg", "logo.webp", "logo.jpg", "logo.jpeg")
        header_logo_filename = next((name for name in logo_candidates if (STATIC_DIR / name).exists()), "")

        return {
            "school_name_global": school_name,
            "app_title": app_title,
            "vacation_dday_text": vacation_dday_text,
            "lock_timeout_minutes": get_lock_timeout_seconds() // 60,
            "unread_notification_count": unread_notification_count,
            "recent_notifications": recent_notifications,
            "header_logo_filename": header_logo_filename,
            "active_absence_badge": active_absence_badge,
        }

    @app.route("/students/lookup.json")
    def students_lookup():
        rows = query_db(
            """
            SELECT id, student_no, name, grade, class_no, class_name
            FROM students
            WHERE (status IS NULL OR status = '재학') AND student_no != 'NEIS_IMPORT'
            ORDER BY grade, class_no, name
            """
        )
        payload = [
            {
                "id": r["id"],
                "name": r["name"],
                "no": r["student_no"] or "",
                "klass": r["class_name"] or (f"{r['grade']}-{r['class_no']}" if r["grade"] and r["class_no"] else ""),
            }
            for r in rows
        ]
        resp = jsonify(payload)
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.route("/")
    def index() -> str:
        today = datetime.now().date()
        today_text = today.isoformat()
        students = query_db(
            "SELECT id, student_no, name, class_name FROM students WHERE (status IS NULL OR status = '재학') AND student_no != 'NEIS_IMPORT' ORDER BY class_name, name"
        )
        latest_logs = query_db(
            """
            SELECT l.id, s.id AS student_id, l.date, l.type, l.counsel_period, s.name AS student_name,
                   COALESCE(l.class_name_at, s.class_name) AS class_name, l.summary
            FROM counsel_logs l
            JOIN students s ON s.id = l.student_id
            ORDER BY l.date DESC, l.created_at DESC
            LIMIT 5
            """
        )

        # 오늘 교시표: 설정한 교시마다 오늘 일정을 놓고, 교시에 없는 시간은 맨 아래에 모은다.
        slots = get_schedule_slots()
        today_rows = query_db(
            """
            SELECT c.id, c.schedule_time, c.title, c.status, c.student_id,
                   s.name AS student_name, s.class_name
            FROM counsel_schedules c
            LEFT JOIN students s ON s.id = c.student_id
            WHERE c.schedule_date = ?
            ORDER BY c.schedule_time ASC, c.id ASC
            """,
            (today_text,),
        )
        today_rows = [dict(r) for r in today_rows] + get_unscheduled_logs(today_text, today_text)
        by_slot: dict[str, list[Any]] = {slot: [] for slot in slots}
        other_rows: list[Any] = []
        for row in today_rows:
            key = (row["schedule_time"] or "").strip()
            if key in by_slot:
                by_slot[key].append(row)
            else:
                other_rows.append(row)
        next_id = next((r["id"] for slot in slots for r in by_slot[slot] if r["status"] == "planned"), None)
        if next_id is None:
            next_id = next((r["id"] for r in other_rows if r["status"] == "planned"), None)
        timetable = [{"label": slot, "rows": by_slot[slot]} for slot in slots]
        if other_rows:
            timetable.append({"label": "그 밖", "rows": other_rows})

        overdue_schedules = query_db(
            """
            SELECT c.id, c.schedule_date, c.schedule_time, c.title, s.name AS student_name,
                   s.class_name, c.student_id
            FROM counsel_schedules c
            LEFT JOIN students s ON s.id = c.student_id
            WHERE c.status = 'planned' AND c.schedule_date < ?
            ORDER BY c.schedule_date DESC, c.id DESC
            LIMIT 8
            """,
            (today_text,),
        )
        week_schedules = query_db(
            """
            SELECT c.id, c.schedule_date, c.schedule_time, c.title, s.name AS student_name,
                   s.class_name, c.student_id
            FROM counsel_schedules c
            LEFT JOIN students s ON s.id = c.student_id
            WHERE c.status = 'planned' AND c.schedule_date > ? AND c.schedule_date <= ?
            ORDER BY c.schedule_date ASC, c.schedule_time ASC, c.id ASC
            LIMIT 6
            """,
            (today_text, (today + timedelta(days=7)).isoformat()),
        )
        unread_notes = [n for n in get_recent_notifications(10) if not n["is_read"]][:5]

        holidays = set(get_korean_public_holidays({today.year - 1, today.year}).keys())
        holidays |= {row["holiday_date"] for row in query_db("SELECT holiday_date FROM school_holidays")}
        holidays |= set(get_vacation_date_map(date(today.year - 1, 1, 1), today).keys())
        absence_rows = query_db(
            """
            SELECT a.id, a.student_id, a.start_date, a.home_visit_done, a.home_visit_done_at, a.is_active,
                   a.return_date, a.created_at, s.name AS student_name, s.class_name
            FROM unexcused_absences a
            JOIN students s ON s.id = a.student_id
            WHERE a.is_active = 1
            ORDER BY a.start_date ASC
            """
        )
        absences = build_absence_tracked_rows(absence_rows, holidays, today)

        backups = [p for p in list_backup_files() if not p.name.endswith(".part")]
        last_backup_text = ""
        if backups:
            stamp = datetime.fromtimestamp(backups[0].stat().st_mtime)
            last_backup_text = ("오늘 " if stamp.date() == today else stamp.strftime("%m월 %d일 ")) + stamp.strftime("%H:%M")

        weekday = "월화수목금토일"[today.weekday()]
        planned_today = sum(1 for r in today_rows if r["status"] == "planned")

        # 방금 누구와 상담했나요: 오늘 잡힌 학생 먼저, 그다음 최근 기록한 학생
        pick_students: list[dict[str, Any]] = []
        seen_ids: set[int] = set()
        for slot_row in timetable:
            for r in slot_row["rows"]:
                sid = r.get("student_id")
                if sid and sid not in seen_ids and r["status"] == "planned":
                    seen_ids.add(sid)
                    pick_students.append({"id": sid, "name": r["student_name"], "class_name": r["class_name"], "meta": f"{slot_row['label']} 예정" if slot_row["label"] != "그 밖" else "오늘 예정"})
        for r in query_db(
            """
            SELECT s.id, s.name, s.class_name, MAX(l.date) AS last_date
            FROM counsel_logs l JOIN students s ON s.id = l.student_id
            WHERE (s.status IS NULL OR s.status = '재학')
            GROUP BY s.id ORDER BY MAX(l.date) DESC, MAX(l.id) DESC LIMIT 12
            """
        ):
            if len(pick_students) >= 8:
                break
            if r["id"] in seen_ids:
                continue
            seen_ids.add(r["id"])
            last = r["last_date"] or ""
            meta = "오늘 기록" if last == today_text else (f"최근 {last[5:].replace('-', '/')}" if len(last) >= 10 else "최근")
            pick_students.append({"id": r["id"], "name": r["name"], "class_name": r["class_name"], "meta": meta})

        week_start = today - timedelta(days=today.weekday())
        week_log_count = query_db(
            "SELECT COUNT(*) AS n FROM counsel_logs WHERE date BETWEEN ? AND ?",
            (week_start.isoformat(), today_text),
            one=True,
        )["n"]

        # 오늘 흐름의 '지금' 선: 'N교시' 이름은 보통 시간표(9시 시작, 4교시 뒤 점심)로 어림한다.
        now = datetime.now()
        now_minutes = now.hour * 60 + now.minute
        def slot_start(label: str) -> int | None:
            m = re.fullmatch(r"\s*(\d+)\s*교시\s*", label)
            if not m:
                return None
            n = int(m.group(1))
            return 9 * 60 + (n - 1) * 60 + (50 if n >= 5 else 0)
        now_index = None
        if today.weekday() < 5 and 8 * 60 <= now_minutes <= 17 * 60 + 30:
            now_index = len(timetable)
            for i, slot_row in enumerate(timetable):
                start = slot_start(slot_row["label"])
                if start is None:
                    now_index = i
                    break
                if start > now_minutes:
                    now_index = i
                    break
        for i, slot_row in enumerate(timetable):
            slot_row["past"] = now_index is not None and i < now_index or (now_index is None and today.weekday() < 5 and now_minutes > 17 * 60 + 30)
        return render_template(
            "index.html",
            students=students,
            latest_logs=latest_logs,
            timetable=timetable,
            next_schedule_id=next_id,
            today_count=sum(1 for r in today_rows if r["id"]),
            today_logged=sum(1 for r in today_rows if r["status"] == "logged"),
            planned_today=planned_today,
            overdue_schedules=overdue_schedules,
            week_schedules=week_schedules,
            unread_notes=unread_notes,
            absences=absences,
            counsel_types=sort_types_by_use(get_counsel_types()),
            today_iso=today_text,
            today_title=f"{today.month}월 {today.day}일 {weekday}요일",
            last_backup_text=last_backup_text,
            pick_students=pick_students,
            week_log_count=week_log_count,
            now_index=now_index,
            now_text=now.strftime("%H:%M"),
            todo_count=planned_today + len(overdue_schedules),
        )

    @app.route("/backup/create", methods=["POST"])
    def create_backup() -> str:
        backup_name = create_backup_archive(trigger="manual")
        flash(f"백업 파일을 생성했습니다: {backup_name}")
        return redirect(url_for("backup_settings"))

    @app.route("/backup/download/<path:filename>")
    def download_backup(filename: str):
        return send_from_directory(BACKUP_DIR, filename, as_attachment=True)

    @app.route("/backup/restore", methods=["POST"])
    def restore_backup() -> str:
        backup_file = request.files.get("backup_file")
        if backup_file is None or not (backup_file.filename or "").strip():
            flash("복원할 백업 파일(.zip 또는 .zip.enc)을 선택해 주세요.")
            return redirect(url_for("backup_settings"))

        if not (backup_file.filename.lower().endswith(".zip") or backup_file.filename.lower().endswith(".zip.enc")):
            flash("백업 파일은 .zip 또는 .zip.enc 형식만 복원할 수 있습니다.")
            return redirect(url_for("backup_settings"))

        input_passphrase = request.form.get("backup_passphrase", "").strip()
        backup_passphrase = input_passphrase or get_backup_passphrase()
        try:
            pre_restore_name = create_backup_archive(trigger="pre_restore")

            db = g.pop("db", None)
            if db is not None:
                db.close()

            restore_backup_archive(backup_file, backup_passphrase=backup_passphrase)
            init_db()
            flash(f"백업 복원이 완료되었습니다. 복원 전 상태는 {pre_restore_name} 파일로 보관했습니다.")
        except Exception as exc:
            flash(f"백업 복원에 실패했습니다: {exc}")

        return redirect(url_for("backup_settings"))

    @app.route("/notifications")
    def notifications_page() -> str:
        rows = query_db(
            """
            SELECT id, type, message, link_url, is_read, related_request_id, created_at
            FROM notifications
            ORDER BY id DESC
            LIMIT 100
            """
        )
        return render_template("notifications.html", notifications=rows)

    @app.route("/notifications/<int:notification_id>/open")
    def open_notification(notification_id: int):
        row = query_db(
            "SELECT id, link_url FROM notifications WHERE id = ?",
            (notification_id,),
            one=True,
        )
        if row is None:
            flash("알림을 찾을 수 없습니다.")
            return redirect(url_for("notifications_page"))

        execute_db("UPDATE notifications SET is_read = 1 WHERE id = ?", (notification_id,))
        target = (row["link_url"] or "").strip() or url_for("notifications_page")
        return redirect(target)

    @app.route("/integrations/google-form/pull", methods=["POST"])
    def google_form_pull() -> str:
        result = pull_google_form_csv()
        if not result["ok"]:
            flash(f"Google Form Pull 실패: {result['error']}")
        else:
            flash(f"Google Form Pull 완료: {result['processed']}건 처리, 신규 {result['inserted']}건")
        return redirect(url_for("school_settings"))

    @app.route("/students/<int:student_id>/ai/case-conceptualization", methods=["POST"])
    def ai_case_conceptualization(student_id: int):
        student = query_db(
            "SELECT id, student_no, name, class_name FROM students WHERE id = ?",
            (student_id,),
            one=True,
        )
        if student is None:
            return jsonify({"ok": False, "error": "학생을 찾을 수 없습니다."}), 404

        payload = request.get_json(silent=True) or {}
        selected_theory = str(payload.get("theory", "integrative")).strip().lower()
        theory_guide = get_case_concept_theory_guide(selected_theory)

        provider = get_ai_provider()
        api_key = get_configured_ai_api_key(provider)
        if not api_key:
            label = AI_PROVIDER_LABELS[provider]
            return jsonify({"ok": False, "error": f"활성화된 {label} API 키가 없습니다. AI 설정에서 키를 등록하세요."}), 503

        log_rows = query_db(
            """
            SELECT date, type, summary, detail, action_plan, next_date
            FROM counsel_logs
            WHERE student_id = ?
            ORDER BY date ASC, created_at ASC
            """,
            (student_id,),
        )
        if not log_rows:
            return jsonify({"ok": False, "error": "이 학생의 상담일지가 없어 사례개념화를 생성할 수 없습니다."}), 400

        # 이름·학번은 AI로 보내지 않습니다. 학년 정도만 남깁니다.
        grade_text = (student["class_name"] or "").split("-")[0].strip()
        student_label = f"{grade_text}학년 학생" if grade_text.isdigit() else "고등학생"
        targets, others, teachers = collect_ai_mask_names(student["id"], student["name"])
        case_context = build_case_context_from_logs(student_label, log_rows, targets, others, teachers)

        system_prompt = (
            "당신은 한국 고등학교 상담교사를 돕는 상담 수퍼바이저다. "
            "제공된 학생의 누적 상담기록을 종합하여 사례개념화 초안을 한국어로 작성하라. "
            f"이론적 기반은 다음 지침을 우선 적용하라: {theory_guide} "
            "출력은 반드시 다음 항목 순서를 지켜라: "
            "1) 핵심문제 2) 경과요약(시간흐름) 3) 유지요인(개인/가정/학교/또래) "
            "4) 보호요인 5) 개입가설 6) 다음회기 질문(3개) 7) 단기개입계획(1~2주)."
        )

        try:
            if provider == "claude":
                result_text = request_claude_case_conceptualization(
                    api_key=api_key,
                    system_prompt=system_prompt,
                    user_prompt=case_context,
                )
            elif provider == "gemini":
                result_text = request_gemini_case_conceptualization(
                    api_key=api_key,
                    system_prompt=system_prompt,
                    user_prompt=case_context,
                )
            else:
                result_text = request_openai_case_conceptualization(
                    api_key=api_key,
                    system_prompt=system_prompt,
                    user_prompt=case_context,
                )
            return jsonify({"ok": True, "result": result_text})
        except RuntimeError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 502


    @app.route("/settings")
    def settings_index() -> str:
        return redirect(url_for("school_settings"))



    @app.route("/settings/backup", methods=["GET", "POST"])
    def backup_settings() -> str:
        if request.method == "POST":
            action = request.form.get("action", "").strip()

            if action == "save":
                passphrase = request.form.get("backup_passphrase", "").strip()
                confirm = request.form.get("backup_passphrase_confirm", "").strip()
                if len(passphrase) < 8:
                    flash("백업 암호는 8자 이상으로 설정해 주세요.")
                elif passphrase != confirm:
                    flash("백업 암호 확인이 일치하지 않습니다.")
                else:
                    set_app_setting("backup_passphrase", passphrase)
                    flash("암호화 백업 암호를 저장했습니다.")
                return redirect(url_for("backup_settings"))

            if action == "clear":
                execute_db("DELETE FROM app_settings WHERE key = ?", ("backup_passphrase",))
                flash("저장된 백업 암호를 삭제했습니다. (환경변수 암호가 있으면 계속 사용됩니다)")
                return redirect(url_for("backup_settings"))

        env_configured = bool(os.environ.get("COUNSELOG_BACKUP_PASSPHRASE", "").strip())
        stored_passphrase = get_app_setting("backup_passphrase", "").strip()
        effective_source = "환경변수" if env_configured else ("설정 탭" if stored_passphrase else "미설정")

        return render_template(
            "settings_backup.html",
            backup_files=list_backup_files(),
            env_configured=env_configured,
            has_stored_passphrase=bool(stored_passphrase),
            effective_source=effective_source,
        )

    @app.route("/settings/ai", methods=["GET", "POST"])
    def ai_settings() -> str:
        if request.method == "POST":
            action = request.form.get("action", "").strip()

            if action == "set_provider":
                provider = request.form.get("provider", "openai").strip().lower()
                if provider not in AI_PROVIDER_LABELS:
                    flash("지원하지 않는 AI 제공자입니다.")
                else:
                    set_app_setting("ai_provider", provider)
                    flash(f"기본 AI 제공자를 {AI_PROVIDER_LABELS[provider]}로 설정했습니다.")
                return redirect(url_for("ai_settings"))

            if action == "clear_claude":
                execute_db("DELETE FROM app_settings WHERE key = ?", ("claude_api_key",))
                flash("Claude API 키를 삭제했습니다.")
                return redirect(url_for("ai_settings"))

            if action == "save_claude":
                api_key = request.form.get("claude_api_key", "").strip()
                model = request.form.get("claude_model", "").strip()
                if model:
                    if model not in CLAUDE_MODEL_IDS:
                        flash("지원하지 않는 Claude 모델입니다.")
                        return redirect(url_for("ai_settings"))
                    set_app_setting("claude_model", model)
                if api_key:
                    set_app_setting("claude_api_key", api_key)
                    flash("Claude 설정을 저장했습니다.")
                elif model:
                    flash("Claude 모델을 저장했습니다.")
                else:
                    flash("Claude API 키를 입력해주세요.")
                return redirect(url_for("ai_settings"))

            if action == "clear_openai":
                execute_db("DELETE FROM app_settings WHERE key = ?", ("openai_api_key",))
                flash("OpenAI API 키를 삭제했습니다.")
                return redirect(url_for("ai_settings"))

            if action == "save_openai":
                api_key = request.form.get("openai_api_key", "").strip()
                if not api_key:
                    flash("OpenAI API 키를 입력해주세요.")
                else:
                    set_app_setting("openai_api_key", api_key)
                    flash("OpenAI API 키를 저장했습니다.")
                return redirect(url_for("ai_settings"))

            if action == "clear_gemini":
                execute_db("DELETE FROM app_settings WHERE key = ?", ("gemini_api_key",))
                flash("Gemini API 키를 삭제했습니다.")
                return redirect(url_for("ai_settings"))

            if action == "save_gemini":
                api_key = request.form.get("gemini_api_key", "").strip()
                if not api_key:
                    flash("Gemini API 키를 입력해주세요.")
                else:
                    set_app_setting("gemini_api_key", api_key)
                    flash("Gemini API 키를 저장했습니다.")
                return redirect(url_for("ai_settings"))

        openai_stored_key = get_app_setting("openai_api_key", "").strip()
        gemini_stored_key = get_app_setting("gemini_api_key", "").strip()
        claude_stored_key = get_app_setting("claude_api_key", "").strip()
        claude_key_masked = f"{'*' * max(len(claude_stored_key) - 4, 0)}{claude_stored_key[-4:]}" if claude_stored_key else ""
        openai_key_masked = f"{'*' * max(len(openai_stored_key) - 4, 0)}{openai_stored_key[-4:]}" if openai_stored_key else ""
        gemini_key_masked = f"{'*' * max(len(gemini_stored_key) - 4, 0)}{gemini_stored_key[-4:]}" if gemini_stored_key else ""

        has_openai_env_key = bool(os.environ.get("OPENAI_API_KEY", "").strip())
        has_gemini_env_key = bool(os.environ.get("GEMINI_API_KEY", "").strip())
        has_claude_env_key = bool(os.environ.get("ANTHROPIC_API_KEY", "").strip())
        provider = get_ai_provider()

        return render_template(
            "settings_ai.html",
            ai_provider=provider,
            has_openai_stored_key=bool(openai_stored_key),
            openai_key_masked=openai_key_masked,
            has_openai_env_key=has_openai_env_key,
            has_gemini_stored_key=bool(gemini_stored_key),
            gemini_key_masked=gemini_key_masked,
            has_gemini_env_key=has_gemini_env_key,
            has_claude_stored_key=bool(claude_stored_key),
            claude_key_masked=claude_key_masked,
            has_claude_env_key=has_claude_env_key,
            claude_model=get_claude_model(),
            claude_models=CLAUDE_MODELS,
            claude_sdk_ready=claude_sdk_available(),
            provider_labels=AI_PROVIDER_LABELS,
        )

    @app.route("/settings/ai/validate", methods=["POST"])
    def ai_settings_validate():
        payload = request.get_json(silent=True) or {}
        requested_provider = str(payload.get("provider", "")).strip().lower()
        provider = requested_provider if requested_provider in AI_PROVIDER_LABELS else get_ai_provider()

        if provider == "claude":
            api_key = get_configured_claude_api_key()
            if not api_key:
                return jsonify({"ok": False, "message": "활성화된 Claude API 키가 없습니다."}), 200
            try:
                model_name = request_claude_api_health(api_key)
                return jsonify({"ok": True, "message": f"정상: Claude 연결에 성공했습니다. (모델: {model_name})"}), 200
            except RuntimeError as exc:
                return jsonify({"ok": False, "message": str(exc)}), 200

        if provider == "gemini":
            api_key = get_configured_gemini_api_key()
            if not api_key:
                return jsonify({"ok": False, "message": "활성화된 Gemini API 키가 없습니다."}), 200
            try:
                request_gemini_api_health(api_key)
                return jsonify({"ok": True, "message": "정상: API 키로 Gemini 연결에 성공했습니다."}), 200
            except RuntimeError as exc:
                return jsonify({"ok": False, "message": str(exc)}), 200

        api_key = get_configured_openai_api_key()
        if not api_key:
            return jsonify({"ok": False, "message": "활성화된 OpenAI API 키가 없습니다."}), 200
        try:
            request_openai_api_health(api_key)
            return jsonify({"ok": True, "message": "정상: API 키로 OpenAI 연결에 성공했습니다."}), 200
        except RuntimeError as exc:
            return jsonify({"ok": False, "message": str(exc)}), 200

    @app.route("/setup/security", methods=["GET", "POST"])
    def security_setup() -> str:
        if is_security_configured():
            return redirect(url_for("index"))

        if is_remote_client_request():
            # 최초 암호는 서버 PC에서만 정할 수 있게 합니다. 같은 망의 다른 PC가 먼저 암호를 정해 버리는 것을 막습니다.
            return render_template("security_setup.html", remote_blocked=True), 403

        if request.method == "POST":
            password = request.form.get("password", "")
            password_confirm = request.form.get("password_confirm", "")
            reset_phone = normalize_phone(request.form.get("reset_phone", ""))

            if len(password) < 4:
                flash("암호는 4자리 이상으로 설정해 주세요.")
            elif password != password_confirm:
                flash("암호 확인이 일치하지 않습니다.")
            elif len(reset_phone) < 8:
                flash("히든 넘버(전화번호)를 올바르게 입력해 주세요.")
            else:
                set_app_setting("screen_lock_password_hash", generate_password_hash(password))
                set_app_setting("screen_lock_reset_phone", reset_phone)
                session["is_unlocked"] = True
                session["last_activity"] = int(datetime.now().timestamp())
                if is_remote_client_request():
                    session["remote_unlock_verified_for"] = get_request_client_address()
                else:
                    session.pop("remote_unlock_verified_for", None)
                flash("보안 설정이 완료되었습니다.")
                return redirect(url_for("index"))

        return render_template("security_setup.html")

    @app.route("/lock", methods=["GET"])
    def unlock_screen() -> str:
        if not is_security_configured():
            return redirect(url_for("security_setup"))
        return render_template("lock_screen.html")

    @app.route("/lock", methods=["POST"])
    def unlock_submit() -> str:
        if not is_security_configured():
            return redirect(url_for("security_setup"))

        wait = login_blocked_seconds("unlock")
        if wait:
            flash(f"암호를 여러 번 틀렸습니다. {wait}초 뒤에 다시 시도해 주세요.")
            return redirect(url_for("unlock_screen"))
        password = request.form.get("password", "")
        stored_hash = get_app_setting("screen_lock_password_hash", "")
        if not stored_hash or not check_password_hash(stored_hash, password):
            record_login_failure("unlock")
            flash("암호가 올바르지 않습니다.")
            return redirect(url_for("unlock_screen"))
        clear_login_failures("unlock")

        session["is_unlocked"] = True
        session["last_activity"] = int(datetime.now().timestamp())
        if is_remote_client_request():
            session["remote_unlock_verified_for"] = get_request_client_address()
        else:
            session.pop("remote_unlock_verified_for", None)
        flash("잠금이 해제되었습니다.")
        return redirect(url_for("index"))

    @app.route("/lock/now", methods=["POST"])
    def lock_now() -> str:
        session["is_unlocked"] = False
        session["last_activity"] = int(datetime.now().timestamp())
        session.pop("remote_unlock_verified_for", None)
        flash("화면을 잠갔습니다.")
        return redirect(url_for("unlock_screen"))

    @app.route("/lock/reset", methods=["GET", "POST"])
    def password_reset() -> str:
        if not is_security_configured():
            return redirect(url_for("security_setup"))

        if is_remote_client_request():
            # 전화번호만 알면 암호를 바꿀 수 있으므로, 재설정은 서버 PC에서만 허용합니다.
            flash("암호 재설정은 카운슬로그가 설치된 서버 PC에서만 할 수 있습니다.")
            return redirect(url_for("unlock_screen"))

        if request.method == "POST":
            reset_phone = normalize_phone(request.form.get("reset_phone", ""))
            password = request.form.get("password", "")
            password_confirm = request.form.get("password_confirm", "")

            if len(password) < 4:
                flash("새 암호는 4자리 이상으로 입력해 주세요.")
            elif password != password_confirm:
                flash("새 암호 확인이 일치하지 않습니다.")
            elif reset_phone != get_app_setting("screen_lock_reset_phone", ""):
                flash("히든 넘버(전화번호)가 일치하지 않습니다.")
            else:
                set_app_setting("screen_lock_password_hash", generate_password_hash(password))
                session["is_unlocked"] = True
                session["last_activity"] = int(datetime.now().timestamp())
                if is_remote_client_request():
                    session["remote_unlock_verified_for"] = get_request_client_address()
                else:
                    session.pop("remote_unlock_verified_for", None)
                flash("암호를 재설정했습니다.")
                return redirect(url_for("index"))

        return render_template("password_reset.html")

    @app.route("/homeroom/login", methods=["GET", "POST"])
    def homeroom_login() -> str:
        if request.method == "POST":
            teacher_name = request.form.get("teacher_name", "").strip()
            password = request.form.get("password", "")
            wait = login_blocked_seconds("homeroom")
            if wait:
                flash(f"로그인을 여러 번 실패했습니다. {wait}초 뒤에 다시 시도해 주세요.")
                return redirect(url_for("homeroom_login"))
            account = get_homeroom_account_by_name(teacher_name)

            if account is None:
                if password != HOMEROOM_INITIAL_PASSWORD:
                    record_login_failure("homeroom")
                    flash("담임교사 이름 또는 비밀번호가 올바르지 않습니다.")
                    return redirect(url_for("homeroom_login"))
                if not has_homeroom_students(teacher_name):
                    flash("등록된 담임교사 이름이 아닙니다. 학생 정보의 담임선생님 이름을 확인해 주세요.")
                    return redirect(url_for("homeroom_login"))
                now_text = datetime.now().isoformat(timespec="seconds")
                execute_db(
                    """
                    INSERT INTO homeroom_teacher_accounts(name, password_hash, must_change_password, created_at, updated_at)
                    VALUES (?, ?, 1, ?, ?)
                    """,
                    (teacher_name, generate_password_hash(HOMEROOM_INITIAL_PASSWORD), now_text, now_text),
                )
                account = get_homeroom_account_by_name(teacher_name)

            stored_hash = account["password_hash"] if account else ""
            if not stored_hash or not check_password_hash(stored_hash, password):
                record_login_failure("homeroom")
                flash("담임교사 이름 또는 비밀번호가 올바르지 않습니다.")
                return redirect(url_for("homeroom_login"))
            clear_login_failures("homeroom")
            session.clear()

            session["homeroom_teacher_name"] = teacher_name
            session["homeroom_authenticated"] = True
            session["homeroom_needs_password_change"] = bool(account["must_change_password"] if account else 1)
            if session["homeroom_needs_password_change"]:
                flash("초기 비밀번호로 접속했습니다. 바로 새 비밀번호로 변경해 주세요.")
                return redirect(url_for("homeroom_change_password"))

            flash(f"{teacher_name} 담임교사 페이지에 접속했습니다.")
            return redirect(url_for("homeroom_dashboard"))

        return render_template("homeroom_login.html")

    @app.route("/homeroom/logout", methods=["POST"])
    def homeroom_logout() -> str:
        session.pop("homeroom_teacher_name", None)
        session.pop("homeroom_authenticated", None)
        session.pop("homeroom_needs_password_change", None)
        flash("담임교사 페이지에서 로그아웃했습니다.")
        return redirect(url_for("homeroom_login"))

    @app.route("/homeroom/change-password", methods=["GET", "POST"])
    def homeroom_change_password() -> str:
        teacher_name = get_current_homeroom_teacher_name()
        if not teacher_name:
            return redirect(url_for("homeroom_login"))

        account = get_homeroom_account_by_name(teacher_name)
        if account is None:
            flash("담임교사 계정을 찾지 못했습니다.")
            return redirect(url_for("homeroom_login"))

        if request.method == "POST":
            current_password = request.form.get("current_password", "")
            new_password = request.form.get("new_password", "")
            new_password_confirm = request.form.get("new_password_confirm", "")

            if not check_password_hash(account["password_hash"], current_password):
                flash("현재 비밀번호가 올바르지 않습니다.")
            elif len(new_password) < 4:
                flash("새 비밀번호는 4자리 이상이어야 합니다.")
            elif new_password == HOMEROOM_INITIAL_PASSWORD:
                flash("초기 비밀번호와 다른 비밀번호를 정해 주세요.")
            elif new_password != new_password_confirm:
                flash("새 비밀번호 확인이 일치하지 않습니다.")
            else:
                execute_db(
                    """
                    UPDATE homeroom_teacher_accounts
                    SET password_hash = ?, must_change_password = 0, updated_at = ?
                    WHERE name = ?
                    """,
                    (generate_password_hash(new_password), datetime.now().isoformat(timespec="seconds"), teacher_name),
                )
                session["homeroom_needs_password_change"] = False
                flash("담임교사 비밀번호를 변경했습니다.")
                return redirect(url_for("homeroom_dashboard"))

        return render_template("homeroom_change_password.html", teacher_name=teacher_name)

    @app.route("/homeroom", methods=["GET", "POST"])
    def homeroom_dashboard() -> str:
        teacher_name = get_current_homeroom_teacher_name()
        if not teacher_name:
            return redirect(url_for("homeroom_login"))
        if session.get("homeroom_needs_password_change"):
            return redirect(url_for("homeroom_change_password"))

        homeroom_students = query_db(
            """
            SELECT id, student_no, name, grade, class_no, class_name, guardian_phone
            FROM students
            WHERE homeroom_teacher = ? AND (status IS NULL OR status = '재학')
            ORDER BY grade, class_no, name
            """,
            (teacher_name,),
        )

        if request.method == "POST":
            action = request.form.get("action", "").strip()
            if action == "add_absence":
                student_id = request.form.get("student_id", "").strip()
                start_date = request.form.get("start_date", "").strip()
                student_row = query_db(
                    "SELECT id, name, grade, class_no, class_name FROM students WHERE id = ? AND homeroom_teacher = ?",
                    (int(student_id), teacher_name),
                    one=True,
                ) if student_id.isdigit() else None
                if student_row is None or not start_date:
                    flash("자기 반 학생과 시작일을 확인해 주세요.")
                else:
                    execute_db(
                        "INSERT INTO unexcused_absences(student_id, start_date, home_visit_done, created_at) VALUES (?, ?, 0, ?)",
                        (int(student_id), start_date, datetime.now().isoformat(timespec="seconds")),
                    )
                    create_notification(
                        "homeroom_absence",
                        f"담임교사 {teacher_name}: 미인정결석 등록 - {student_row['name']}",
                        url_for("absence_tracker"),
                    )
                    flash("미인정결석 학생을 등록했습니다.")
                    return redirect(url_for("homeroom_dashboard"))
            elif action == "mark_return":
                absence_id = request.form.get("absence_id", "").strip()
                row = query_db(
                    """
                    SELECT a.id, s.name AS student_name
                    FROM unexcused_absences a
                    JOIN students s ON s.id = a.student_id
                    WHERE a.id = ? AND s.homeroom_teacher = ?
                    """,
                    (int(absence_id), teacher_name),
                    one=True,
                ) if absence_id.isdigit() else None
                if row is None:
                    flash("복귀 처리할 대상을 찾을 수 없습니다.")
                else:
                    execute_db(
                        "UPDATE unexcused_absences SET is_active = 0, return_date = ? WHERE id = ?",
                        (datetime.now().date().isoformat(), int(absence_id)),
                    )
                    create_notification(
                        "homeroom_absence_return",
                        f"담임교사 {teacher_name}: 복귀 처리 - {row['student_name']}",
                        url_for("absence_tracker"),
                    )
                    flash("복귀 처리했습니다.")
                    return redirect(url_for("homeroom_dashboard"))

        today = datetime.now().date()
        temp_holiday_rows = query_db("SELECT holiday_date, name FROM school_holidays")
        years = {today.year, today.year - 1, today.year + 1}
        for r in query_db(
            """
            SELECT a.start_date, a.return_date
            FROM unexcused_absences a
            JOIN students s ON s.id = a.student_id
            WHERE s.homeroom_teacher = ?
            """,
            (teacher_name,),
        ):
            for key in ("start_date", "return_date"):
                value = (r[key] or "").strip() if r[key] else ""
                if value:
                    try:
                        years.add(date.fromisoformat(value).year)
                    except ValueError:
                        pass
        auto_holidays = get_korean_public_holidays(years)
        temp_holidays = {row["holiday_date"]: (row["name"] or "임시공휴일") for row in temp_holiday_rows}
        holidays = set(auto_holidays.keys()) | set(temp_holidays.keys())
        vacation_holidays = get_vacation_date_map(date(today.year - 1, 1, 1), date(today.year + 1, 12, 31))
        holidays |= set(vacation_holidays.keys())
        absence_rows = query_db(
            """
            SELECT a.id, a.student_id, a.start_date, a.home_visit_done, a.home_visit_done_at, a.is_active, a.return_date, a.created_at,
                   s.student_no, s.name AS student_name, s.grade, s.class_no, s.class_name
            FROM unexcused_absences a
            JOIN students s ON s.id = a.student_id
            WHERE s.homeroom_teacher = ?
            ORDER BY a.is_active DESC, a.start_date ASC, a.id DESC
            """,
            (teacher_name,),
        )
        tracked = build_absence_tracked_rows(absence_rows, holidays, today)

        referral_rows = query_db(
            """
            SELECT r.id, r.student_id, r.student_name_snapshot, r.created_at, r.parent_consent,
                   s.grade, s.class_no, s.class_name
            FROM homeroom_referrals r
            LEFT JOIN students s ON s.id = r.student_id
            WHERE r.teacher_name = ?
            ORDER BY r.id DESC
            LIMIT 20
            """,
            (teacher_name,),
        )

        return render_template(
            "homeroom_dashboard.html",
            teacher_name=teacher_name,
            students=homeroom_students,
            tracked=tracked,
            today=today.isoformat(),
            referral_rows=referral_rows,
        )

    @app.route("/homeroom/referrals/new", methods=["GET", "POST"])
    def homeroom_referral_new() -> str:
        teacher_name = get_current_homeroom_teacher_name()
        if not teacher_name:
            return redirect(url_for("homeroom_login"))
        if session.get("homeroom_needs_password_change"):
            return redirect(url_for("homeroom_change_password"))

        students = query_db(
            "SELECT id, student_no, name, grade, class_no, class_name, guardian_phone FROM students WHERE homeroom_teacher = ? AND (status IS NULL OR status = '재학') ORDER BY grade, class_no, name",
            (teacher_name,),
        )

        if request.method == "POST":
            student_id_raw = request.form.get("student_id", "").strip()
            student = query_db(
                "SELECT id, student_no, name, grade, class_no, class_name, guardian_phone FROM students WHERE id = ? AND homeroom_teacher = ?",
                (int(student_id_raw), teacher_name),
                one=True,
            ) if student_id_raw.isdigit() else None
            if student is None:
                flash("자기 반 학생을 선택해 주세요.")
                return redirect(url_for("homeroom_referral_new"))

            concern_flags = request.form.getlist("concern_flags")
            family_types = request.form.getlist("family_types")
            parent_consent = 1 if request.form.get("parent_consent") == "1" else 0
            now_text = datetime.now().isoformat(timespec="seconds")
            referral_id = execute_db(
                """
                INSERT INTO homeroom_referrals(
                    teacher_name, student_id, student_name_snapshot, consult_time_first, consult_time_second, consult_time_other,
                    parent_contact, birth_date, recent_grade_level, concern_flags, family_types,
                    request_reason, behavior_traits, past_history, counseling_notes,
                    parent_consent, parent_name, consent_date, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    teacher_name,
                    int(student_id_raw),
                    student["name"],
                    request.form.get("consult_time_first", "").strip(),
                    request.form.get("consult_time_second", "").strip(),
                    request.form.get("consult_time_other", "").strip(),
                    request.form.get("parent_contact", "").strip(),
                    request.form.get("birth_date", "").strip(),
                    request.form.get("recent_grade_level", "").strip(),
                    ", ".join(concern_flags),
                    ", ".join(family_types),
                    request.form.get("request_reason", "").strip(),
                    request.form.get("behavior_traits", "").strip(),
                    request.form.get("past_history", "").strip(),
                    request.form.get("counseling_notes", "").strip(),
                    parent_consent,
                    request.form.get("parent_name", "").strip(),
                    request.form.get("consent_date", "").strip(),
                    now_text,
                    now_text,
                ),
            )

            request_title = f"담임교사 상담의뢰 - {student['name']}"
            request_content = (
                f"의뢰 사유: {request.form.get('request_reason', '').strip()}\n"
                f"행동특성: {request.form.get('behavior_traits', '').strip()}\n"
                f"과거사항: {request.form.get('past_history', '').strip()}"
            ).strip()
            counselor_request_id = execute_db(
                """
                INSERT INTO incoming_counsel_requests(
                    external_response_id, source, student_name, student_no, grade, class_no, phone,
                    request_title, request_content, requested_date, requested_time,
                    payload_json, source_ip, status, submitted_at, created_at, updated_at
                )
                VALUES (?, 'homeroom_teacher', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'new', ?, ?, ?)
                """,
                (
                    f"homeroom-referral-{referral_id}",
                    student["name"],
                    student["student_no"],
                    student["grade"],
                    student["class_no"],
                    student["guardian_phone"],
                    request_title,
                    request_content,
                    "",
                    "",
                    json.dumps({"referral_id": referral_id}, ensure_ascii=False),
                    request.remote_addr or "",
                    now_text,
                    now_text,
                    now_text,
                ),
            )
            create_notification(
                "homeroom_referral",
                f"담임교사 {teacher_name}: 상담의뢰서 제출 - {student['name']}",
                url_for("homeroom_referral_detail", referral_id=referral_id),
                related_request_id=counselor_request_id,
            )
            flash("상담의뢰서를 제출했습니다. 상담교사에게 알림이 전송됩니다.")
            return redirect(url_for("homeroom_dashboard"))

        return render_template(
            "homeroom_referral_form.html",
            teacher_name=teacher_name,
            students=students,
            concern_options=HOMEROOM_REFERRAL_CONCERNS,
            family_options=HOMEROOM_REFERRAL_FAMILY_TYPES,
            today=datetime.now().date().isoformat(),
        )

    @app.route("/homeroom/referrals/<int:referral_id>")
    def homeroom_referral_detail(referral_id: int) -> str:
        teacher_name = get_current_homeroom_teacher_name()
        counselor_unlocked = bool(session.get("is_unlocked", False))
        if not teacher_name and not counselor_unlocked:
            return redirect(url_for("homeroom_login"))

        referral = query_db(
            """
            SELECT r.*, s.student_no, s.grade, s.class_no, s.class_name, s.guardian_phone
            FROM homeroom_referrals r
            LEFT JOIN students s ON s.id = r.student_id
            WHERE r.id = ?
            """,
            (referral_id,),
            one=True,
        )
        if referral is None:
            flash("의뢰서를 찾을 수 없습니다.")
            return redirect(url_for("homeroom_dashboard") if teacher_name else url_for("notifications_page"))
        if teacher_name and referral["teacher_name"] != teacher_name and not counselor_unlocked:
            flash("다른 담임교사의 의뢰서는 볼 수 없습니다.")
            return redirect(url_for("homeroom_dashboard"))

        request_row = query_db(
            "SELECT id FROM incoming_counsel_requests WHERE external_response_id = ?",
            (f"homeroom-referral-{referral_id}",),
            one=True,
        )
        return render_template(
            "homeroom_referral_detail.html",
            base_template="base.html" if counselor_unlocked else "homeroom_base.html",
            referral=referral,
            concern_list=split_csv_text(referral["concern_flags"]),
            family_list=split_csv_text(referral["family_types"]),
            teacher_name=teacher_name,
            counselor_unlocked=counselor_unlocked,
            request_id=request_row["id"] if request_row else None,
        )


    @app.route("/settings/lock", methods=["GET", "POST"])
    def lock_settings() -> str:
        if not is_security_configured():
            return redirect(url_for("security_setup"))

        if request.method == "POST":
            action = request.form.get("action", "").strip()
            if action == "change_password":
                current_password = request.form.get("current_password", "")
                new_password = request.form.get("new_password", "")
                new_password_confirm = request.form.get("new_password_confirm", "")
                stored_hash = get_app_setting("screen_lock_password_hash", "")

                if not check_password_hash(stored_hash, current_password):
                    flash("현재 비밀번호가 올바르지 않습니다.")
                elif len(new_password) < 4:
                    flash("새 비밀번호는 4자리 이상이어야 합니다.")
                elif new_password != new_password_confirm:
                    flash("새 비밀번호 확인이 일치하지 않습니다.")
                else:
                    set_app_setting("screen_lock_password_hash", generate_password_hash(new_password))
                    flash("잠금 비밀번호를 변경했습니다.")
                    return redirect(url_for("lock_settings"))

            elif action == "set_timeout":
                timeout_text = request.form.get("lock_timeout_minutes", "").strip()
                if not timeout_text.isdigit():
                    flash("잠금 카운트다운 시간은 숫자로 입력해 주세요.")
                else:
                    minutes = int(timeout_text)
                    if minutes < 1 or minutes > 240:
                        flash("잠금 카운트다운 시간은 1~240분 사이로 입력해 주세요.")
                    else:
                        set_app_setting("screen_lock_timeout_minutes", str(minutes))
                        flash("잠금 카운트다운 시간을 저장했습니다.")
                        return redirect(url_for("lock_settings"))

        return render_template("settings_lock.html", lock_timeout_minutes=get_lock_timeout_seconds() // 60)


    @app.route("/settings/school", methods=["GET", "POST"])
    def school_settings() -> str:
        if request.method == "POST":
            school_name = request.form.get("school_name", "").strip()
            counselor_name = request.form.get("counselor_name", "").strip()
            public_base_url = request.form.get("public_base_url", "").strip()
            pull_csv_url = request.form.get("google_form_pull_csv_url", "").strip()
            pull_auto_sync_enabled = "1" if request.form.get("google_form_pull_auto_sync_enabled") == "1" else "0"
            pull_interval_text = request.form.get("google_form_pull_interval_minutes", "").strip()
            if not pull_interval_text.isdigit():
                pull_interval_text = "10"
            pull_interval_minutes = str(max(1, min(1440, int(pull_interval_text))))

            normalized_public_base_url = ""
            if public_base_url:
                normalized_public_base_url = normalize_access_url(public_base_url)

            execute_db(
                """
                INSERT INTO app_settings(key, value)
                VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                ("school_name", school_name),
            )
            execute_db(
                """
                INSERT INTO app_settings(key, value)
                VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                ("counselor_name", counselor_name),
            )
            execute_db(
                """
                INSERT INTO app_settings(key, value)
                VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                ("public_base_url", normalized_public_base_url),
            )
            execute_db(
                """
                INSERT INTO app_settings(key, value)
                VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                ("google_form_pull_csv_url", pull_csv_url),
            )
            set_app_setting("google_form_pull_auto_sync_enabled", pull_auto_sync_enabled)
            set_app_setting("google_form_pull_interval_minutes", pull_interval_minutes)
            flash("학교 설정을 저장했습니다.")
            return redirect(url_for("school_settings"))

        school_name = get_app_setting("school_name", "정동고등학교")
        counselor_name = get_app_setting("counselor_name", "전문상담교사")
        public_base_url = get_app_setting("public_base_url", "").strip()
        public_base_url_display = public_base_url or get_public_base_url()
        pull_csv_url = get_app_setting("google_form_pull_csv_url", "")
        pull_auto_sync_enabled = get_app_setting("google_form_pull_auto_sync_enabled", "0") == "1"
        pull_interval_minutes = get_app_setting("google_form_pull_interval_minutes", "10")
        pull_last_at = get_app_setting("google_form_pull_last_at", "")
        return render_template(
            "settings_school.html",
            school_name=school_name,
            counselor_name=counselor_name,
            public_base_url=public_base_url_display,
            resolved_launch_url=get_launch_url(),
            pull_csv_url=pull_csv_url,
            pull_auto_sync_enabled=pull_auto_sync_enabled,
            pull_interval_minutes=pull_interval_minutes,
            pull_last_at=pull_last_at,
        )

    @app.route("/settings/schedule-slots", methods=["GET", "POST"])
    def schedule_slots_settings() -> str:
        if request.method == "POST":
            raw_slots = request.form.get("schedule_slots", "")
            slots = normalize_schedule_slots(raw_slots)
            set_app_setting("schedule_slots", "\n".join(slots))
            flash("시간/교시 설정을 저장했습니다.")
            return redirect(url_for("schedule_slots_settings"))

        configured_slots = get_schedule_slots()
        return render_template(
            "settings_schedule_slots.html",
            schedule_slots_text="\n".join(configured_slots),
            default_schedule_slots=DEFAULT_SCHEDULE_SLOTS,
        )

    @app.route("/settings/counsel-types", methods=["GET", "POST"])
    def counsel_types_settings() -> str:
        if request.method == "POST":
            action = request.form.get("action", "").strip()
            if action == "add":
                name = request.form.get("name", "").strip()
                if not name:
                    flash("추가할 상담유형 이름을 입력해 주세요.")
                else:
                    try:
                        execute_db("INSERT INTO counsel_types(name, sort_order) VALUES(?, ?)", (name, get_next_counsel_type_order()))
                        flash("상담유형을 추가했습니다.")
                    except sqlite3.IntegrityError:
                        flash("이미 존재하는 상담유형입니다.")
            elif action == "update":
                type_id = request.form.get("type_id", "").strip()
                name = request.form.get("name", "").strip()
                if type_id.isdigit() and name:
                    try:
                        execute_db("UPDATE counsel_types SET name = ? WHERE id = ?", (name, int(type_id)))
                        flash("상담유형을 수정했습니다.")
                    except sqlite3.IntegrityError:
                        flash("이미 존재하는 상담유형입니다.")
                else:
                    flash("수정할 상담유형 정보를 확인해 주세요.")
            elif action == "delete":
                type_id = request.form.get("type_id", "").strip()
                if type_id.isdigit():
                    row = query_db("SELECT name FROM counsel_types WHERE id = ?", (int(type_id),), one=True)
                    if row is not None:
                        used = query_db("SELECT COUNT(*) AS cnt FROM counsel_logs WHERE type = ?", (row["name"],), one=True)
                        if used and used["cnt"] > 0:
                            flash("이미 사용된 상담유형은 삭제할 수 없습니다.")
                        else:
                            execute_db("DELETE FROM counsel_types WHERE id = ?", (int(type_id),))
                            flash("상담유형을 삭제했습니다.")
                else:
                    flash("삭제할 상담유형을 찾을 수 없습니다.")
            return redirect(url_for("counsel_types_settings"))

        counsel_types = get_counsel_types()
        return render_template("counsel_types.html", counsel_types=counsel_types)


    @app.route("/stats")
    def stats() -> str:
        selected_year = request.args.get("year", str(datetime.now().year)).strip()
        if not selected_year.isdigit():
            selected_year = str(datetime.now().year)

        monthly_rows = query_db(
            """
            SELECT substr(date, 1, 7) AS month, COUNT(*) AS count
            FROM counsel_logs
            WHERE substr(date, 1, 4) = ?
            GROUP BY substr(date, 1, 7)
            ORDER BY month
            """,
            (selected_year,),
        )
        monthly_map = {row["month"]: row["count"] for row in monthly_rows}
        monthly_stats = []
        for month in range(1, 13):
            key = f"{selected_year}-{month:02d}"
            monthly_stats.append({"month": key, "count": monthly_map.get(key, 0)})

        yearly_stats = query_db(
            """
            SELECT substr(date, 1, 4) AS year, COUNT(*) AS count
            FROM counsel_logs
            GROUP BY substr(date, 1, 4)
            ORDER BY year DESC
            """
        )

        type_stats = query_db(
            """
            SELECT type, COUNT(*) AS count
            FROM counsel_logs
            WHERE substr(date, 1, 4) = ?
            GROUP BY type
            ORDER BY count DESC, type ASC
            """,
            (selected_year,),
        )

        total_count = query_db("SELECT COUNT(*) AS count FROM counsel_logs", one=True)["count"]
        selected_year_count = sum(row["count"] for row in monthly_stats)

        return render_template(
            "stats.html",
            selected_year=selected_year,
            monthly_stats=monthly_stats,
            yearly_stats=yearly_stats,
            total_count=total_count,
            selected_year_count=selected_year_count,
            type_stats=type_stats,
        )

    @app.route("/stats/neis-monthly-export")
    def stats_neis_monthly_export():
        selected_year = request.args.get("year", str(datetime.now().year)).strip()
        selected_month = request.args.get("month", "").strip()

        if not selected_year.isdigit():
            selected_year = str(datetime.now().year)
        if not selected_month.isdigit() or not (1 <= int(selected_month) <= 12):
            flash("월을 선택해 주세요.")
            return redirect(url_for("stats", year=selected_year))

        month_int = int(selected_month)
        month_key = f"{selected_year}-{month_int:02d}"

        rows = query_db(
            """
            SELECT l.id, l.date, l.type, l.summary, l.detail, l.duration_minutes,
                   l.main_category, l.sub_category, l.media_type,
                   s.student_no, COALESCE(l.grade_at, s.grade) AS grade
            FROM counsel_logs l
            JOIN students s ON s.id = l.student_id
            WHERE substr(l.date, 1, 7) = ?
            ORDER BY l.date ASC, l.created_at ASC
            """,
            (month_key,),
        )

        wb = Workbook()
        ws = wb.active
        ws.title = f"{selected_year}-{month_int:02d}"

        headers = [
            "*상담분류", "*Wee클래스", "*대분류", "*중분류", "*상담구분", "*상담인원", "*학년도", "*상담일자",
            "학년", "성별", "*상담제목", "*상담내용", "*상담시간(시)", "*상담시간(분)", "*상담자소속", "*상담매체구분",
        ]
        ws.append(headers)

        for row in rows:
            duration = int(row["duration_minutes"] or 0)
            hour = duration // 60
            minute = duration % 60
            neis_counsel_type = normalize_neis_counsel_type(
                row["sub_category"],
                row["type"],
                row["main_category"],
            )
            ws.append([
                "전문상담",          # 고정
                "Wee클래스",         # 고정
                row["main_category"] or "상담",
                row["sub_category"] or "개인상담",
                neis_counsel_type,
                1,
                selected_year,
                (row["date"] or "").replace("-", ""),
                "",
                "",
                row["summary"] or "",
                row["summary"] or "",
                hour,
                minute,
                "전문상담교사",
                normalize_media_type(row["media_type"]),
            ])

        for col in ws.columns:
            max_len = 0
            col_letter = col[0].column_letter
            for cell in col:
                value = "" if cell.value is None else str(cell.value)
                max_len = max(max_len, len(value))
            ws.column_dimensions[col_letter].width = min(max_len + 2, 40)

        out = BytesIO()
        wb.save(out)
        out.seek(0)

        filename = f"neis_monthly_counsel_{selected_year}_{month_int:02d}.xlsx"
        return send_file(
            out,
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            as_attachment=True,
            download_name=filename,
        )

    @app.route("/stats/neis-import", methods=["POST"])
    def stats_neis_monthly_import() -> str:
        selected_year = request.form.get("year", str(datetime.now().year)).strip()
        if not selected_year.isdigit():
            selected_year = str(datetime.now().year)

        excel_file = request.files.get("neis_excel")
        if excel_file is None or not (excel_file.filename or "").strip():
            flash("불러올 나이스 엑셀 파일(.xlsx)을 선택해 주세요.")
            return redirect(url_for("stats", year=selected_year))

        if not (excel_file.filename or "").lower().endswith(".xlsx"):
            flash(".xlsx 형식 파일만 불러올 수 있습니다.")
            return redirect(url_for("stats", year=selected_year))

        try:
            imported, skipped = import_counsel_logs_from_neis_excel(excel_file.stream)
            flash(f"나이스 엑셀 불러오기 완료: {imported}건 저장, {skipped}건 건너뜀")
        except Exception as exc:
            flash(f"나이스 엑셀 처리 중 오류가 발생했습니다: {exc}")

        return redirect(url_for("stats", year=selected_year))

    @app.route("/stats/annual-ledger")
    def stats_annual_ledger() -> str:
        selected_year = request.args.get("year", str(datetime.now().year)).strip()
        if not selected_year.isdigit():
            selected_year = str(datetime.now().year)

        rows = query_db(
            """
            SELECT l.id, l.date, l.type, l.summary, l.detail, l.action_plan,
                   l.counsel_period, l.duration_minutes,
                   s.name AS student_name, COALESCE(l.grade_at, s.grade) AS grade, COALESCE(l.class_no_at, s.class_no) AS class_no
            FROM counsel_logs l
            JOIN students s ON s.id = l.student_id
            WHERE substr(l.date, 1, 4) = ?
            ORDER BY l.date ASC, l.created_at ASC
            """,
            (selected_year,),
        )

        return render_template(
            "stats_annual_ledger_print.html",
            selected_year=selected_year,
            rows=rows,
            printed_at=datetime.now().strftime("%Y-%m-%d %H:%M"),
        )


    @app.route("/schedule", methods=["GET", "POST"])
    def schedule() -> str:
        requested_date = request.args.get("date", "").strip()
        try:
            selected_date_obj = date.fromisoformat(requested_date) if requested_date else datetime.now().date()
        except ValueError:
            selected_date_obj = datetime.now().date()
        selected_date = selected_date_obj.isoformat()

        month_param = request.args.get("month", "").strip()
        try:
            if month_param:
                year, month = month_param.split("-")
                calendar_year = int(year)
                calendar_month = int(month)
            else:
                calendar_year = selected_date_obj.year
                calendar_month = selected_date_obj.month
        except ValueError:
            calendar_year = selected_date_obj.year
            calendar_month = selected_date_obj.month

        first_day_of_month = date(calendar_year, calendar_month, 1)
        last_day_of_month = date(calendar_year, calendar_month, monthrange(calendar_year, calendar_month)[1])
        prev_month = date(calendar_year - 1, 12, 1) if calendar_month == 1 else date(calendar_year, calendar_month - 1, 1)
        next_month = date(calendar_year + 1, 1, 1) if calendar_month == 12 else date(calendar_year, calendar_month + 1, 1)

        student_rows = query_db("SELECT id, student_no, name, grade, class_no, class_name FROM students WHERE (status IS NULL OR status = '재학') ORDER BY grade, class_no, name")
        grades, grade_class_map = get_grade_class_filters(student_rows)
        schedule_slots = get_schedule_slots()
        edit_schedule_id = request.values.get("edit_id", "").strip()
        request_id_param = request.values.get("request_id", "").strip()
        prefill_request = None
        if request_id_param.isdigit():
            prefill_request = query_db(
                """
                SELECT id, student_name, student_no, grade, class_no, phone,
                       request_title, request_content, requested_date, requested_time,
                       status, linked_schedule_id
                FROM incoming_counsel_requests
                WHERE id = ?
                """,
                (int(request_id_param),),
                one=True,
            )

        prefill_student_id = ""
        prefill_title = ""
        prefill_note = ""
        prefill_date = selected_date
        prefill_slot = ""
        prefill_custom_slot = ""

        if prefill_request:
            matched_student = find_student_for_incoming_request(prefill_request)
            if matched_student is not None:
                prefill_student_id = str(matched_student["id"])
            prefill_title = (prefill_request["request_title"] or "").strip()
            prefill_note = (prefill_request["request_content"] or "").strip()
            prefill_date = (prefill_request["requested_date"] or "").strip() or selected_date
            req_time = (prefill_request["requested_time"] or "").strip()
            if req_time in schedule_slots:
                prefill_slot = req_time
            elif req_time:
                prefill_slot = "직접입력"
                prefill_custom_slot = req_time

        student_param = request.args.get("student_id", "").strip()
        if student_param.isdigit() and not prefill_request:
            prefill_student_id = student_param

        slot_param = request.args.get("slot", "").strip()
        if slot_param and not prefill_request:
            if slot_param in schedule_slots:
                prefill_slot = slot_param
            else:
                prefill_slot = "직접입력"
                prefill_custom_slot = slot_param

        edit_schedule = None
        if edit_schedule_id.isdigit():
            edit_schedule = query_db(
                """
                SELECT id, student_id, schedule_date, schedule_time, title, note, status
                FROM counsel_schedules
                WHERE id = ?
                """,
                (int(edit_schedule_id),),
                one=True,
            )

        if request.method == "POST":
            action = request.form.get("action", "save").strip()
            if action == "delete_schedule":
                schedule_id_raw = request.form.get("schedule_id", "").strip()
                redirect_date = request.form.get("selected_date", selected_date).strip() or selected_date
                redirect_month = request.form.get("selected_month", selected_date[:7]).strip() or selected_date[:7]
                if not schedule_id_raw.isdigit():
                    flash("삭제할 일정을 찾을 수 없습니다.")
                else:
                    row = query_db(
                        "SELECT id, status FROM counsel_schedules WHERE id = ?",
                        (int(schedule_id_raw),),
                        one=True,
                    )
                    if row is None:
                        flash("삭제할 일정을 찾을 수 없습니다.")
                    elif row["status"] != "planned":
                        flash("완료된 일정은 삭제할 수 없습니다.")
                    else:
                        execute_db("DELETE FROM counsel_schedules WHERE id = ?", (int(schedule_id_raw),))
                        execute_db(
                            """
                            UPDATE incoming_counsel_requests
                            SET status = 'new', linked_schedule_id = NULL, updated_at = ?
                            WHERE linked_schedule_id = ?
                            """,
                            (datetime.now().isoformat(timespec="seconds"), int(schedule_id_raw)),
                        )
                        flash("상담 일정을 삭제했습니다.")
                return redirect(url_for("schedule", date=redirect_date, month=redirect_month))

            student_id = request.form.get("student_id", "").strip()
            schedule_date = request.form.get("schedule_date", "").strip()
            schedule_slot = request.form.get("schedule_slot", "").strip()
            custom_slot = request.form.get("custom_slot", "").strip()
            title = request.form.get("title", "").strip()
            note = request.form.get("note", "").strip()
            request_id_raw = request.form.get("request_id", "").strip()

            schedule_time = schedule_slot
            if schedule_slot == "직접입력":
                schedule_time = custom_slot

            if not schedule_date or not title:
                flash("상담일과 일정 제목은 필수입니다.")
            elif schedule_slot == "직접입력" and not custom_slot:
                flash("직접입력을 선택한 경우 시간/교시를 입력해 주세요.")
            else:
                if edit_schedule and edit_schedule["status"] == "planned":
                    execute_db(
                        """
                        UPDATE counsel_schedules
                        SET student_id = ?, schedule_date = ?, schedule_time = ?, title = ?, note = ?
                        WHERE id = ?
                        """,
                        (
                            student_id or None,
                            schedule_date,
                            schedule_time or None,
                            title,
                            note,
                            edit_schedule["id"],
                        ),
                    )
                    flash("상담 일정이 수정되었습니다.")
                else:
                    new_schedule_id = execute_db(
                        """
                        INSERT INTO counsel_schedules(student_id, schedule_date, schedule_time, title, note, status, created_at)
                        VALUES (?, ?, ?, ?, ?, 'planned', ?)
                        """,
                        (
                            student_id or None,
                            schedule_date,
                            schedule_time or None,
                            title,
                            note,
                            datetime.now().isoformat(timespec="seconds"),
                        ),
                    )
                    if request_id_raw.isdigit():
                        execute_db(
                            """
                            UPDATE incoming_counsel_requests
                            SET status = 'scheduled', linked_schedule_id = ?, processed_at = ?, updated_at = ?
                            WHERE id = ?
                            """,
                            (
                                int(new_schedule_id),
                                datetime.now().isoformat(timespec="seconds"),
                                datetime.now().isoformat(timespec="seconds"),
                                int(request_id_raw),
                            ),
                        )
                        execute_db(
                            "UPDATE notifications SET is_read = 1 WHERE related_request_id = ?",
                            (int(request_id_raw),),
                        )
                    flash("상담 일정이 등록되었습니다.")
                return redirect(url_for("schedule", date=schedule_date, month=schedule_date[:7]))

        schedules_for_date = query_db(
            """
            SELECT c.id, c.schedule_date, c.schedule_time, c.title, c.note, c.status,
                   s.id AS student_id, s.name AS student_name, s.grade, s.class_no, s.class_name
            FROM counsel_schedules c
            LEFT JOIN students s ON s.id = c.student_id
            WHERE c.schedule_date = ?
            ORDER BY c.schedule_time ASC, c.id ASC
            """,
            (selected_date,),
        )
        schedules_for_date = [dict(r) for r in schedules_for_date] + get_unscheduled_logs(selected_date, selected_date)
        schedules_for_date.sort(key=lambda r: (slot_order(r["schedule_time"], schedule_slots), r["schedule_time"] or ""))

        month_rows = query_db(
            """
            SELECT c.id, c.schedule_date, c.schedule_time, c.title, c.status,
                   s.name AS student_name
            FROM counsel_schedules c
            LEFT JOIN students s ON s.id = c.student_id
            WHERE c.schedule_date BETWEEN ? AND ?
            ORDER BY c.schedule_date ASC, c.schedule_time ASC, c.id ASC
            """,
            (first_day_of_month.isoformat(), last_day_of_month.isoformat()),
        )
        month_rows = [dict(r) for r in month_rows] + get_unscheduled_logs(first_day_of_month.isoformat(), last_day_of_month.isoformat())
        month_rows.sort(key=lambda r: (r["schedule_date"], slot_order(r["schedule_time"], schedule_slots), r["schedule_time"] or ""))

        month_counts: dict[str, int] = {}
        schedules_by_date: dict[str, list[dict[str, Any]]] = {}
        for row in month_rows:
            day_key = row["schedule_date"]
            month_counts[day_key] = month_counts.get(day_key, 0) + 1
            schedules_by_date.setdefault(day_key, []).append(dict(row))

        cal = Calendar(firstweekday=6)
        calendar_dates = [d for week in cal.monthdatescalendar(calendar_year, calendar_month) for d in week]
        holiday_years = {d.year for d in calendar_dates}
        auto_holidays = get_korean_public_holidays(holiday_years)
        temp_holiday_rows = query_db("SELECT holiday_date, name FROM school_holidays")
        holiday_map: dict[str, str] = dict(auto_holidays)
        for row in temp_holiday_rows:
            holiday_map[row["holiday_date"]] = row["name"] or "임시공휴일"
        vacation_map = get_vacation_date_map(first_day_of_month, last_day_of_month)
        holiday_map.update(vacation_map)

        calendar_weeks: list[list[dict[str, Any]]] = []
        for week_dates in cal.monthdatescalendar(calendar_year, calendar_month):
            week_items: list[dict[str, Any]] = []
            for day_obj in week_dates:
                day_key = day_obj.isoformat()
                day_schedules = schedules_by_date.get(day_key, [])
                week_items.append(
                    {
                        "date": day_key,
                        "day": day_obj.day,
                        "is_current_month": day_obj.month == calendar_month,
                        "is_selected": day_key == selected_date,
                        "is_today": day_key == datetime.now().date().isoformat(),
                        "is_saturday": day_obj.weekday() == 5,
                        "is_sunday": day_obj.weekday() == 6,
                        "is_holiday": day_obj.weekday() == 6 or day_key in holiday_map,
                        "holiday_name": holiday_map.get(day_key, "일요일" if day_obj.weekday() == 6 else ""),
                        "schedules": day_schedules[:3],
                        "extra_count": max(0, len(day_schedules) - 3),
                    }
                )
            calendar_weeks.append(week_items)

        upcoming_schedules = query_db(
            """
            SELECT c.id, c.schedule_date, c.schedule_time, c.title, c.status,
                   s.id AS student_id, s.name AS student_name, s.grade, s.class_no
            FROM counsel_schedules c
            LEFT JOIN students s ON s.id = c.student_id
            WHERE c.status = 'planned' AND c.schedule_date >= ?
            ORDER BY c.schedule_date ASC, c.schedule_time ASC, c.id ASC
            LIMIT 20
            """,
            (datetime.now().date().isoformat(),),
        )

        # 주간 교시표: 고른 날짜가 든 주(월~금, 주말에 일정이 있으면 주말도)
        view = request.args.get("view", "week").strip()
        week_start = selected_date_obj - timedelta(days=selected_date_obj.weekday())
        week_end = week_start + timedelta(days=6)
        week_rows = query_db(
            """
            SELECT c.id, c.schedule_date, c.schedule_time, c.title, c.status,
                   s.id AS student_id, s.name AS student_name, s.class_name
            FROM counsel_schedules c
            LEFT JOIN students s ON s.id = c.student_id
            WHERE c.schedule_date BETWEEN ? AND ?
            ORDER BY c.schedule_time ASC, c.id ASC
            """,
            (week_start.isoformat(), week_end.isoformat()),
        )
        week_rows = [dict(r) for r in week_rows] + get_unscheduled_logs(week_start.isoformat(), week_end.isoformat())
        week_holidays = dict(get_korean_public_holidays({week_start.year, week_end.year}))
        for row in temp_holiday_rows:
            week_holidays[row["holiday_date"]] = row["name"] or "임시공휴일"
        week_holidays.update(get_vacation_date_map(week_start, week_end))
        today_d = datetime.now().date()
        weekend_used = any(date.fromisoformat(r["schedule_date"]).weekday() >= 5 for r in week_rows)
        week_days = []
        for i in range(7 if weekend_used else 5):
            d = week_start + timedelta(days=i)
            week_days.append({
                "date": d.isoformat(),
                "label": f"{'월화수목금토일'[i]} {d.month}/{d.day}",
                "is_today": d == today_d,
                "is_past": d < today_d,
                "holiday": week_holidays.get(d.isoformat(), ""),
            })
        week_cells: dict[str, dict[str, list[Any]]] = {}
        other_label = "그 밖"
        has_other = False
        for r in week_rows:
            key = (r["schedule_time"] or "").strip()
            if key not in schedule_slots:
                key = other_label
                has_other = True
            week_cells.setdefault(key, {}).setdefault(r["schedule_date"], []).append(r)
        week_slots = list(schedule_slots) + ([other_label] if has_other else [])
        for d in week_days:
            items = [r for r in week_rows if r["schedule_date"] == d["date"]]
            items.sort(key=lambda r: (slot_order(r["schedule_time"], schedule_slots), r["schedule_time"] or ""))
            d["items"] = items
            d["day"] = int(d["date"][8:])
            d["weekday"] = d["label"].split(" ")[0]
        week_missed = sorted(
            (r for r in week_rows if r["status"] == "planned" and r["schedule_date"] < today_d.isoformat()),
            key=lambda r: (r["schedule_date"], slot_order(r["schedule_time"], schedule_slots)),
        )
        # 몇째 주: 그 주의 목요일이 든 달로 센다
        thursday = week_start + timedelta(days=3)
        nth = "첫째 둘째 셋째 넷째 다섯째".split()[min(4, (thursday.day - 1) // 7)]
        week_heading = f"{thursday.month}월 {nth} 주"

        # 고른 날의 흐름: 교시마다 일정·기록을 놓고, 교시에 없는 시간은 '그 밖'으로
        day_map: dict[str, list[Any]] = {slot: [] for slot in schedule_slots}
        day_other: list[Any] = []
        for r in schedules_for_date:
            key = (r["schedule_time"] or "").strip()
            (day_map[key] if key in day_map else day_other).append(r)
        day_flow = [{"label": slot, "rows": day_map[slot]} for slot in schedule_slots]
        if day_other:
            day_flow.append({"label": other_label, "rows": day_other})
        sel_weekday = "월화수목금토일"[selected_date_obj.weekday()]
        selected_day_title = f"{selected_date_obj.month}월 {selected_date_obj.day}일 {sel_weekday}요일"

        # 월간: 학년도(3월~이듬해 2월) 달 고르기와 이달 요약
        school_year = calendar_year if calendar_month >= 3 else calendar_year - 1
        span_start = date(school_year - 1, 3, 1).isoformat()
        span_end = date(school_year + 2, 2, monthrange(school_year + 2, 2)[1]).isoformat()
        month_log_counts = {
            row["ym"]: row["n"]
            for row in query_db(
                "SELECT substr(date, 1, 7) AS ym, COUNT(*) AS n FROM counsel_logs WHERE date BETWEEN ? AND ? GROUP BY ym",
                (span_start, span_end),
            )
        }
        current_ym = today_d.strftime("%Y-%m")
        shown_ym = first_day_of_month.strftime("%Y-%m")
        picker_years = []
        for sy in (school_year - 1, school_year, school_year + 1):
            months_list = []
            for i in range(12):
                m = (3 + i - 1) % 12 + 1
                y = sy if m >= 3 else sy + 1
                ym = f"{y}-{m:02d}"
                months_list.append({
                    "ym": ym,
                    "label": f"{m}월",
                    "year_note": f"{y}년" if m in (3, 1) else "",
                    "count": month_log_counts.get(ym, 0),
                    "is_selected": ym == shown_ym,
                    "is_current": ym == current_ym,
                })
            picker_years.append({"year": sy, "months": months_list, "is_shown": sy == school_year})
        month_logs_total = query_db(
            "SELECT COUNT(*) AS n FROM counsel_logs WHERE date BETWEEN ? AND ?",
            (first_day_of_month.isoformat(), last_day_of_month.isoformat()),
            one=True,
        )["n"]
        month_summary = {
            "logs": month_logs_total,
            "missed": sum(1 for r in month_rows if r["status"] == "planned" and r["schedule_date"] < today_d.isoformat()),
            "planned": sum(1 for r in month_rows if r["status"] == "planned" and r["schedule_date"] >= today_d.isoformat()),
        }
        week_title = f"{week_start.month}월 {week_start.day}일 – {(week_start + timedelta(days=len(week_days) - 1)).month}월 {(week_start + timedelta(days=len(week_days) - 1)).day}일"

        return render_template(
            "schedule.html",
            view="month" if view == "month" else "week",
            week_heading=week_heading,
            week_missed=week_missed,
            day_flow=day_flow,
            selected_day_title=selected_day_title,
            picker_years=picker_years,
            school_year=school_year,
            month_summary=month_summary,
            month_label=f"{calendar_year}년 {calendar_month}월",
            week_days=week_days,
            week_slots=week_slots,
            week_cells=week_cells,
            week_title=week_title,
            other_slot_label=other_label,
            prev_week=(week_start - timedelta(days=7)).isoformat(),
            next_week=(week_start + timedelta(days=7)).isoformat(),
            this_week=today_d.isoformat(),
            today_iso=today_d.isoformat(),
            students=student_rows,
            selected_date=selected_date,
            selected_month=first_day_of_month.strftime("%Y-%m"),
            month_title=first_day_of_month.strftime("%Y년 %m월"),
            prev_month=prev_month.strftime("%Y-%m"),
            next_month=next_month.strftime("%Y-%m"),
            calendar_weeks=calendar_weeks,
            schedules_for_date=schedules_for_date,
            month_counts=month_counts,
            upcoming_schedules=upcoming_schedules,
            edit_schedule=edit_schedule,
            grades=grades,
            grade_class_map=grade_class_map,
            schedule_slots=schedule_slots,
            prefill_request=prefill_request,
            prefill_student_id=prefill_student_id,
            prefill_title=prefill_title,
            prefill_note=prefill_note,
            prefill_date=prefill_date,
            prefill_slot=prefill_slot,
            prefill_custom_slot=prefill_custom_slot,
        )

    @app.route("/settings/power", methods=["GET", "POST"])
    def power_settings() -> str:
        if request.method == "POST":
            action = request.form.get("action", "").strip()
            if action == "shutdown":
                flash("서버를 종료합니다. 창을 닫아 주세요.")

                shutdown_func = request.environ.get("werkzeug.server.shutdown")
                if callable(shutdown_func):
                    shutdown_func()
                    return render_template("settings_power.html", shutting_down=True)

                def _force_shutdown() -> None:
                    os._exit(0)

                timer = threading.Timer(0.6, _force_shutdown)
                timer.daemon = True
                timer.start()
                return render_template("settings_power.html", shutting_down=True)

        return render_template("settings_power.html", shutting_down=False)


    @app.route("/settings/vacations", methods=["GET", "POST"])
    def vacation_settings() -> str:
        if request.method == "POST":
            action = request.form.get("action", "").strip()
            if action == "add_vacation":
                start_date = request.form.get("start_date", "").strip()
                end_date = request.form.get("end_date", "").strip()
                name = request.form.get("name", "").strip() or "방학"
                if not start_date or not end_date:
                    flash("방학 시작일과 종료일을 입력해 주세요.")
                else:
                    try:
                        s = date.fromisoformat(start_date)
                        e = date.fromisoformat(end_date)
                        if e < s:
                            flash("종료일은 시작일 이후여야 합니다.")
                        else:
                            execute_db(
                                "INSERT INTO school_vacations(start_date, end_date, name) VALUES (?, ?, ?)",
                                (start_date, end_date, name),
                            )
                            flash("방학기간을 저장했습니다.")
                            return redirect(url_for("vacation_settings"))
                    except ValueError:
                        flash("방학기간 날짜 형식이 올바르지 않습니다.")
            elif action == "delete_vacation":
                vacation_id = request.form.get("vacation_id", "").strip()
                if vacation_id.isdigit():
                    execute_db("DELETE FROM school_vacations WHERE id = ?", (int(vacation_id),))
                    flash("방학기간을 삭제했습니다.")
                    return redirect(url_for("vacation_settings"))

        vacation_rows = query_db("SELECT id, start_date, end_date, name FROM school_vacations ORDER BY start_date")
        return render_template("settings_vacations.html", vacation_rows=vacation_rows)

    @app.route("/settings/holidays", methods=["GET", "POST"])
    def holiday_settings() -> str:
        if request.method == "POST":
            action = request.form.get("action", "").strip()
            if action == "add_holiday":
                holiday_date = request.form.get("holiday_date", "").strip()
                holiday_name = request.form.get("holiday_name", "").strip()
                if not holiday_date:
                    flash("임시공휴일 날짜를 입력해 주세요.")
                else:
                    try:
                        date.fromisoformat(holiday_date)
                        execute_db(
                            """
                            INSERT INTO school_holidays(holiday_date, name)
                            VALUES (?, ?)
                            ON CONFLICT(holiday_date) DO UPDATE SET name = excluded.name
                            """,
                            (holiday_date, holiday_name or "공휴일"),
                        )
                        flash("임시공휴일을 저장했습니다.")
                        return redirect(url_for("holiday_settings"))
                    except ValueError:
                        flash("임시공휴일 날짜 형식이 올바르지 않습니다.")
            elif action == "delete_holiday":
                holiday_date = request.form.get("holiday_date", "").strip()
                if holiday_date:
                    execute_db("DELETE FROM school_holidays WHERE holiday_date = ?", (holiday_date,))
                    flash("임시공휴일을 삭제했습니다.")
                    return redirect(url_for("holiday_settings"))
            elif action == "import_auto_holidays":
                year_text = request.form.get("import_year", "").strip()
                if not year_text.isdigit():
                    flash("불러올 연도를 숫자로 입력해 주세요.")
                else:
                    year = int(year_text)
                    if year < 2000 or year > 2100:
                        flash("연도는 2000~2100 사이로 입력해 주세요.")
                    else:
                        holidays_map = get_korean_public_holidays({year})
                        imported_count = 0
                        for holiday_date, holiday_name in holidays_map.items():
                            execute_db(
                                """
                                INSERT INTO school_holidays(holiday_date, name)
                                VALUES (?, ?)
                                ON CONFLICT(holiday_date) DO UPDATE SET name = excluded.name
                                """,
                                (holiday_date, holiday_name or "공휴일"),
                            )
                            imported_count += 1
                        flash(f"{year}년 대한민국 공휴일 {imported_count}일을 불러왔습니다.")
                        return redirect(url_for("holiday_settings"))

        temp_holiday_rows = query_db("SELECT holiday_date, name FROM school_holidays ORDER BY holiday_date")
        years = {datetime.now().year}
        auto_holidays = get_korean_public_holidays(years)
        return render_template(
            "settings_holidays.html",
            temp_holiday_rows=temp_holiday_rows,
            auto_holiday_count=len(auto_holidays),
            import_year=datetime.now().year,
        )

    @app.route("/absence", methods=["GET", "POST"])
    def absence_tracker() -> str:
        if request.method == "POST":
            action = request.form.get("action", "").strip()
            if action == "add_absence":
                student_id = request.form.get("student_id", "").strip()
                start_date = request.form.get("start_date", "").strip()
                if not student_id or not student_id.isdigit() or not start_date:
                    flash("학생과 시작일을 입력해 주세요.")
                else:
                    try:
                        date.fromisoformat(start_date)
                        execute_db(
                            """
                            INSERT INTO unexcused_absences(student_id, start_date, home_visit_done, created_at)
                            VALUES (?, ?, 0, ?)
                            """,
                            (int(student_id), start_date, datetime.now().isoformat(timespec="seconds")),
                        )
                        flash("미인정결석 학생을 등록했습니다.")
                        return redirect(url_for("absence_tracker"))
                    except ValueError:
                        flash("시작일 형식이 올바르지 않습니다.")
            elif action == "mark_return":
                absence_id = request.form.get("absence_id", "").strip()
                if absence_id.isdigit():
                    execute_db(
                        "UPDATE unexcused_absences SET is_active = 0, return_date = ? WHERE id = ?",
                        (datetime.now().date().isoformat(), int(absence_id)),
                    )
                    flash("복귀 처리되었습니다.")
                    return redirect(url_for("absence_tracker"))
            elif action == "update_absence":
                absence_id = request.form.get("absence_id", "").strip()
                start_date = request.form.get("start_date", "").strip()
                if not absence_id.isdigit() or not start_date:
                    flash("수정할 대상과 시작일을 확인해 주세요.")
                else:
                    try:
                        date.fromisoformat(start_date)
                        execute_db(
                            "UPDATE unexcused_absences SET start_date = ? WHERE id = ?",
                            (start_date, int(absence_id)),
                        )
                        flash("시작일을 수정했습니다.")
                        return redirect(url_for("absence_tracker"))
                    except ValueError:
                        flash("시작일 형식이 올바르지 않습니다.")
            elif action == "delete_absence":
                absence_id = request.form.get("absence_id", "").strip()
                if absence_id.isdigit():
                    execute_db("DELETE FROM unexcused_absences WHERE id = ?", (int(absence_id),))
                    flash("대상자를 삭제했습니다.")
                    return redirect(url_for("absence_tracker"))

        student_rows = query_db(
            "SELECT id, student_no, name, grade, class_no, class_name FROM students WHERE (status IS NULL OR status = '재학') ORDER BY grade, class_no, name"
        )
        temp_holiday_rows = query_db("SELECT holiday_date, name FROM school_holidays ORDER BY holiday_date")

        years = {datetime.now().year}
        for r in query_db("SELECT start_date FROM unexcused_absences"):
            try:
                years.add(date.fromisoformat(r["start_date"]).year)
            except ValueError:
                continue
        auto_holidays = get_korean_public_holidays(years)
        temp_holidays = {row["holiday_date"]: (row["name"] or "임시공휴일") for row in temp_holiday_rows}
        holidays = set(auto_holidays.keys()) | set(temp_holidays.keys())
        today = datetime.now().date()
        vacation_holidays = get_vacation_date_map(date(today.year - 1, 1, 1), date(today.year + 1, 12, 31))
        holidays |= set(vacation_holidays.keys())

        rows = query_db(
            """
            SELECT a.id, a.student_id, a.start_date, a.home_visit_done, a.home_visit_done_at, a.is_active, a.return_date, a.created_at,
                   s.student_no, s.name AS student_name, s.grade, s.class_no, s.class_name
            FROM unexcused_absences a
            JOIN students s ON s.id = a.student_id
            ORDER BY a.is_active DESC, a.start_date ASC, a.id DESC
            """
        )

        tracked = build_absence_tracked_rows(rows, holidays, today)

        return render_template(
            "absence_tracker.html",
            students=student_rows,
            tracked=tracked,
            auto_holiday_count=len(auto_holidays),
            today=today.isoformat(),
        )

    @app.route("/absence/<int:absence_id>/home-visit", methods=["POST"])
    def mark_home_visit(absence_id: int) -> str:
        row = query_db("SELECT id, home_visit_done, is_active FROM unexcused_absences WHERE id = ?", (absence_id,), one=True)
        if row is None:
            flash("대상을 찾을 수 없습니다.")
            return redirect(url_for("absence_tracker"))

        if not row["is_active"]:
            flash("이미 복귀 처리된 대상입니다.")
            return redirect(url_for("absence_tracker"))

        if row["home_visit_done"]:
            flash("이미 가정방문 완료로 처리되었습니다.")
            return redirect(url_for("absence_tracker"))

        execute_db(
            "UPDATE unexcused_absences SET home_visit_done = 1, home_visit_done_at = ? WHERE id = ?",
            (datetime.now().isoformat(timespec="seconds"), absence_id),
        )
        flash("가정방문 완료 처리되었습니다.")
        return redirect(url_for("absence_tracker"))

    @app.route("/students/import-template")
    def students_import_template():
        wb = Workbook()
        ws = wb.active
        ws.title = "1-1"
        ws["A1"] = "담임: 홍길동"
        ws["A2"] = "번호"
        ws["B2"] = "이름"
        ws["C2"] = "비고(선택)"

        sample_rows = [
            (1, "김학생", ""),
            (2, "이학생", ""),
            (3, "박학생", ""),
        ]
        for idx, row in enumerate(sample_rows, start=3):
            ws.cell(row=idx, column=1, value=row[0])
            ws.cell(row=idx, column=2, value=row[1])
            ws.cell(row=idx, column=3, value=row[2])

        ws.column_dimensions["A"].width = 10
        ws.column_dimensions["B"].width = 18
        ws.column_dimensions["C"].width = 22

        guide = wb.create_sheet("작성가이드")
        guide["A1"] = "명렬표 일괄등록 템플릿 사용법"
        guide["A3"] = "1) 각 시트 이름을 '학년-반' 형식으로 입력하세요. 예: 1-4, 2-7"
        guide["A4"] = "2) 시트 상단(1~8행 아무 곳)에 '담임: 이름' 형식으로 담임을 적으면 자동 반영됩니다."
        guide["A5"] = "3) 학생 목록은 A열(번호), B열(이름) 기준으로 읽습니다."
        guide["A6"] = "4) A열은 숫자만, B열 이름은 2~20자 한글/영문 권장."
        guide["A7"] = "5) 파일의 모든 시트를 순회하여 등록/갱신합니다."
        guide.column_dimensions["A"].width = 90

        output = BytesIO()
        wb.save(output)
        output.seek(0)
        return send_file(
            output,
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            as_attachment=True,
            download_name="학생_명렬표_일괄등록_예시.xlsx",
        )


    @app.route("/students", methods=["GET", "POST"])
    def students() -> str:
        if request.method == "POST":
            form_action = request.form.get("form_action", "manual").strip()
            if form_action == "import_excel":
                excel_file = request.files.get("student_excel")
                if not excel_file or excel_file.filename == "":
                    flash("엑셀 파일을 선택해 주세요.")
                else:
                    try:
                        result = import_students_from_excel(excel_file.stream)
                        flash(
                            f"엑셀 일괄등록 완료: 새로 등록 {result['inserted']}명, 정보 갱신 {result['updated']}명, "
                            f"건너뜀 {result['skipped']}건"
                        )
                        if result["conflicts"]:
                            shown = ", ".join(result["conflicts"][:10])
                            more = f" 외 {len(result['conflicts']) - 10}건" if len(result["conflicts"]) > 10 else ""
                            flash(
                                f"학번은 같은데 이름이 달라 덮어쓰지 않은 학생: {shown}{more}. "
                                "새 학년도 명렬표라면 아래 '새 학년도 진급'을 이용해 주세요."
                            )
                        if result["bad_sheets"]:
                            flash("학년-반을 읽지 못해 건너뛴 시트: " + ", ".join(result["bad_sheets"]))
                        return redirect(url_for("students"))
                    except Exception as exc:
                        flash(f"엑셀 처리 중 오류가 발생했습니다: {exc}")
            else:
                student_no = request.form.get("student_no", "").strip()
                name = request.form.get("name", "").strip()
                grade = request.form.get("grade", "").strip()
                class_no = request.form.get("class_no", "").strip()
                class_name = request.form.get("class_name", "").strip() or (f"{grade}-{class_no}" if grade and class_no else "")
                homeroom_teacher = request.form.get("homeroom_teacher", "").strip()
                phone = request.form.get("phone", "").strip()
                guardian_phone = request.form.get("guardian_phone", "").strip()
                note = request.form.get("note", "").strip()

                if not student_no or not name:
                    flash("학번과 이름은 필수입니다.")
                else:
                    try:
                        execute_db(
                            """
                            INSERT INTO students(student_no, name, grade, class_no, class_name, homeroom_teacher, phone, guardian_phone, note)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (student_no, name, grade or None, class_no or None, class_name or None, homeroom_teacher or None, phone, guardian_phone, note),
                        )
                        flash("학생 정보가 저장되었습니다.")
                        return redirect(url_for("students"))
                    except sqlite3.IntegrityError:
                        flash("이미 등록된 학번입니다.")

        q = request.args.get("q", "").strip()
        status_f = request.args.get("status", "active").strip() or "active"
        sy = str(current_school_year())
        where = ["s.student_no NOT IN ('NEIS_IMPORT')"]
        params: list[Any] = []
        if status_f == "active":
            where.append(ACTIVE_SQL)
        elif status_f == "stale":
            where.append(ACTIVE_SQL + " AND COALESCE(s.school_year, '') < ?")
            params.append(sy)
        elif status_f in STUDENT_STATUSES:
            where.append("COALESCE(s.status, '재학') = ?")
            params.append(status_f)
        class_rows = query_db(
            f"""
            SELECT s.class_name, COUNT(*) AS cnt
            FROM students s
            WHERE s.student_no NOT IN ('NEIS_IMPORT') AND {ACTIVE_SQL} AND COALESCE(s.class_name, '') != ''
            GROUP BY s.class_name
            ORDER BY MIN(CAST(s.grade AS INTEGER)), MIN(CAST(s.class_no AS INTEGER)), s.class_name
            """
        )
        class_f = request.args.get("class", "").strip()
        if not class_f and not q and status_f == "active" and class_rows:
            class_f = class_rows[0]["class_name"]
        if class_f:
            where.append("s.class_name = ?")
            params.append(class_f)
        if q:
            where.append(
                "(s.student_no LIKE ? OR s.name LIKE ? OR s.class_name LIKE ? OR s.grade LIKE ? OR s.class_no LIKE ? OR s.homeroom_teacher LIKE ?)"
            )
            params.extend([f"%{q}%"] * 6)
        student_rows = query_db(
            f"""
            SELECT s.id, s.student_no, s.name, s.grade, s.class_no, s.class_name, s.homeroom_teacher,
                   s.phone, s.guardian_phone, s.note, COALESCE(s.status, '재학') AS status, s.school_year,
                   (SELECT COUNT(*) FROM counsel_logs l WHERE l.student_id = s.id) AS log_count,
                   (SELECT MAX(l.date) FROM counsel_logs l WHERE l.student_id = s.id) AS last_log_date
            FROM students s
            WHERE {" AND ".join(where)}
            ORDER BY s.grade, CAST(s.class_no AS INTEGER), s.student_no, s.name
            """,
            tuple(params),
        )
        stale_row = query_db(
            f"SELECT COUNT(*) AS cnt FROM students s WHERE {ACTIVE_SQL} AND COALESCE(s.school_year, '') < ? AND s.student_no != 'NEIS_IMPORT'",
            (sy,),
            one=True,
        )
        grades, grade_class_map = get_grade_class_filters(student_rows)
        today_d = datetime.now().date()
        return render_template(
            "students.html",
            students=student_rows,
            class_rows=class_rows,
            class_f=class_f,
            q=q,
            grades=grades,
            grade_class_map=grade_class_map,
            status_f=status_f,
            stale_count=int(stale_row["cnt"] or 0) if stale_row else 0,
            student_statuses=STUDENT_STATUSES,
            # 1~4월: 올해 학년도(3월 전후 진급 작업), 5~12월: 다음 학년도
            promo_year=today_d.year if today_d.month <= 4 else today_d.year + 1,
        )

    @app.route("/students/promotion", methods=["POST"])
    def promotion_preview():
        excel_file = request.files.get("student_excel")
        if not excel_file or not excel_file.filename:
            flash("새 학년도 명렬표 엑셀 파일을 선택해 주세요.")
            return redirect(url_for("students") + "#promotion")
        try:
            parsed = parse_roster(excel_file.stream)
        except Exception as exc:  # noqa: BLE001
            flash(f"엑셀을 읽지 못했습니다: {exc}")
            return redirect(url_for("students") + "#promotion")
        if not parsed["rows"]:
            flash("명렬표에서 학생을 찾지 못했습니다. 시트 이름(1-3)과 A열 번호·B열 이름을 확인해 주세요.")
            return redirect(url_for("students") + "#promotion")
        year_text = request.form.get("new_year", "").strip()
        new_year = int(year_text) if year_text.isdigit() else datetime.now().year
        token = secrets.token_hex(12)
        PROMO_DIR.mkdir(parents=True, exist_ok=True)
        for old in PROMO_DIR.glob("promo_*.json"):
            old.unlink(missing_ok=True)
        (PROMO_DIR / f"promo_{token}.json").write_text(json.dumps(parsed, ensure_ascii=False), encoding="utf-8")
        plan = plan_promotion(parsed["rows"], new_year)
        return render_template("promotion_preview.html", plan=plan, parsed=parsed, token=token, new_year=new_year)

    @app.route("/students/promotion/apply", methods=["POST"])
    def promotion_apply():
        token = request.form.get("token", "")
        year_text = request.form.get("new_year", "")
        path = PROMO_DIR / f"promo_{token}.json"
        if not re.fullmatch(r"[0-9a-f]{24}", token) or not path.exists() or not year_text.isdigit():
            flash("미리보기가 만료되었습니다. 명렬표를 다시 올려 주세요.")
            return redirect(url_for("students") + "#promotion")
        parsed = json.loads(path.read_text(encoding="utf-8"))
        backup_name = create_backup_archive(trigger="before_promotion")
        overrides = {
            int(k[len("assign_"):]): v
            for k, v in request.form.items()
            if k.startswith("assign_") and k[len("assign_"):].isdigit() and v
        }
        plan = apply_promotion(parsed["rows"], int(year_text), overrides)
        path.unlink(missing_ok=True)
        flash(
            f"{year_text}학년도 진급 처리 완료: 진급·유지 {len(plan['matches'])}명, 신입·전입 {len(plan['new'])}명, "
            f"졸업 {len(plan['graduating'])}명. (적용 전 백업: {backup_name})"
        )
        if plan["ambiguous"]:
            flash(
                "동명이인이라 자동으로 정하지 못한 학생: "
                + ", ".join(f"{a['row']['grade']}-{a['row']['class_no']} {a['row']['name']}" for a in plan["ambiguous"])
                + ". 학생 상세 > 정보 수정에서 학번·학년·반을 직접 바꿔 주세요."
            )
        if plan["missing"]:
            flash(
                f"새 명렬표에 없는 재학생 {len(plan['missing'])}명은 그대로 두었습니다(전학·유예 등). "
                "'지난 학년도' 필터로 확인해 상태를 바꿔 주세요."
            )
            return redirect(url_for("students", status="stale"))
        return redirect(url_for("students"))


    @app.route("/logs")
    def logs_list() -> str:
        q = request.args.get("q", "").strip()
        page_raw = request.args.get("page", "1").strip()
        page = int(page_raw) if page_raw.isdigit() and int(page_raw) > 0 else 1
        page_size = 20
        offset = (page - 1) * page_size

        if q:
            count_row = query_db(
                """
                SELECT COUNT(*) AS cnt
                FROM counsel_logs l
                JOIN students s ON s.id = l.student_id
                WHERE l.summary LIKE ? OR l.type LIKE ? OR s.name LIKE ? OR l.date LIKE ?
                """,
                (f"%{q}%", f"%{q}%", f"%{q}%", f"%{q}%"),
                one=True,
            )
            total_count = int(count_row["cnt"] or 0) if count_row else 0
            rows = query_db(
                """
                SELECT l.id, l.date, l.type, l.summary, s.id AS student_id, s.name AS student_name,
                       COALESCE(l.grade_at, s.grade) AS grade, COALESCE(l.class_no_at, s.class_no) AS class_no, COALESCE(l.class_name_at, s.class_name) AS class_name
                FROM counsel_logs l
                JOIN students s ON s.id = l.student_id
                WHERE l.summary LIKE ? OR l.type LIKE ? OR s.name LIKE ? OR l.date LIKE ?
                ORDER BY l.date DESC, l.created_at DESC
                LIMIT ? OFFSET ?
                """,
                (f"%{q}%", f"%{q}%", f"%{q}%", f"%{q}%", page_size, offset),
            )
        else:
            count_row = query_db("SELECT COUNT(*) AS cnt FROM counsel_logs", one=True)
            total_count = int(count_row["cnt"] or 0) if count_row else 0
            rows = query_db(
                """
                SELECT l.id, l.date, l.type, l.summary, s.id AS student_id, s.name AS student_name,
                       COALESCE(l.grade_at, s.grade) AS grade, COALESCE(l.class_no_at, s.class_no) AS class_no, COALESCE(l.class_name_at, s.class_name) AS class_name
                FROM counsel_logs l
                JOIN students s ON s.id = l.student_id
                ORDER BY l.date DESC, l.created_at DESC
                LIMIT ? OFFSET ?
                """,
                (page_size, offset),
            )

        total_pages = max(1, (total_count + page_size - 1) // page_size)
        page = min(page, total_pages)
        if (page - 1) * page_size != offset:
            offset = (page - 1) * page_size
            if q:
                rows = query_db(
                    """
                    SELECT l.id, l.date, l.type, l.summary, s.id AS student_id, s.name AS student_name,
                           COALESCE(l.grade_at, s.grade) AS grade, COALESCE(l.class_no_at, s.class_no) AS class_no, COALESCE(l.class_name_at, s.class_name) AS class_name
                    FROM counsel_logs l
                    JOIN students s ON s.id = l.student_id
                    WHERE l.summary LIKE ? OR l.type LIKE ? OR s.name LIKE ? OR l.date LIKE ?
                    ORDER BY l.date DESC, l.created_at DESC
                    LIMIT ? OFFSET ?
                    """,
                    (f"%{q}%", f"%{q}%", f"%{q}%", f"%{q}%", page_size, offset),
                )
            else:
                rows = query_db(
                    """
                    SELECT l.id, l.date, l.type, l.summary, s.id AS student_id, s.name AS student_name,
                           COALESCE(l.grade_at, s.grade) AS grade, COALESCE(l.class_no_at, s.class_no) AS class_no, COALESCE(l.class_name_at, s.class_name) AS class_name
                    FROM counsel_logs l
                    JOIN students s ON s.id = l.student_id
                    ORDER BY l.date DESC, l.created_at DESC
                    LIMIT ? OFFSET ?
                    """,
                    (page_size, offset),
                )

        return render_template(
            "logs.html",
            logs=rows,
            q=q,
            page=page,
            total_pages=total_pages,
            total_count=total_count,
            page_size=page_size,
        )

    @app.route("/logs/new", methods=["GET", "POST"])
    def new_log() -> str:
        requested_student = request.values.get("student_id", "").strip()
        student_rows = query_db(
            "SELECT id, student_no, name, grade, class_no, class_name FROM students WHERE (status IS NULL OR status = '재학') OR id = ? ORDER BY grade, class_no, name",
            (int(requested_student) if requested_student.isdigit() else -1,),
        )
        grades, grade_class_map = get_grade_class_filters(student_rows)
        schedule_id = request.values.get("schedule_id", "").strip()
        counsel_types = get_counsel_types()

        prefill_schedule = None
        if schedule_id.isdigit():
            prefill_schedule = query_db(
                """
                SELECT c.id, c.schedule_date, c.schedule_time, c.title, c.note, c.status,
                       s.id AS student_id, s.name AS student_name, s.grade, s.class_no, s.class_name
                FROM counsel_schedules c
                LEFT JOIN students s ON s.id = c.student_id
                WHERE c.id = ?
                """,
                (int(schedule_id),),
                one=True,
            )

        if request.method == "POST":
            student_id = request.form.get("student_id", "").strip() or request.form.get("student_id_other", "").strip()
            date = request.form.get("date", "").strip()
            date = normalize_iso_date(date) or date
            log_type = request.form.get("type", "").strip()
            summary = request.form.get("summary", "").strip()
            detail = request.form.get("detail", "").strip()
            action_plan = request.form.get("action_plan", "").strip()
            main_category = request.form.get("main_category", "").strip() or "상담"
            sub_category = request.form.get("sub_category", "").strip() or "개인상담"
            media_type = request.form.get("media_type", "").strip() or "면담"
            media_type = normalize_media_type(media_type)
            main_category, sub_category, log_type = normalize_log_classification(main_category, sub_category, log_type)
            counsel_period = request.form.get("counsel_period", "").strip()
            duration_minutes_raw = request.form.get("duration_minutes", "").strip()
            next_date = request.form.get("next_date", "").strip()
            linked_schedule_id = request.form.get("schedule_id", "").strip()

            duration_minutes = None
            field_errors = log_form_errors(student_id, date, log_type, summary, duration_minutes_raw)
            if duration_minutes_raw and "duration_minutes" not in field_errors:
                duration_minutes = int(duration_minutes_raw)

            if field_errors:
                flash(f"저장하지 못했습니다. {len(field_errors)}곳을 확인해 주세요.", "error")
                g.field_errors = field_errors
                g.posted = {k: v for k, v in request.form.items() if k != "_csrf"}
            else:
                log_id = execute_db(
                    """
                    INSERT INTO counsel_logs(
                        student_id, date, type, summary, detail, action_plan,
                        main_category, sub_category, media_type,
                        counsel_period, duration_minutes, next_date, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        student_id,
                        date,
                        log_type,
                        summary,
                        detail,
                        action_plan,
                        main_category,
                        sub_category,
                        media_type,
                        counsel_period or None,
                        duration_minutes,
                        next_date or None,
                        datetime.now().isoformat(timespec="seconds"),
                    ),
                )

                files = request.files.getlist("attachments")
                for file in files:
                    if not file or file.filename == "":
                        continue
                    if not allowed_file(file.filename):
                        flash(f"첨부할 수 없는 파일 형식이라 건너뛰었습니다: {clean_display_filename(file.filename)}")
                        continue
                    original_name = file.filename
                    ext = original_name.rsplit(".", 1)[1].lower()
                    new_name = f"{uuid.uuid4().hex}.{ext}"
                    save_path = UPLOAD_DIR / secure_filename(new_name)
                    file.save(save_path)
                    execute_db(
                        """
                        INSERT INTO attachments(log_id, file_path, original_name, created_at)
                        VALUES (?, ?, ?, ?)
                        """,
                        (
                            log_id,
                            save_path.name,
                            clean_display_filename(original_name),
                            datetime.now().isoformat(timespec="seconds"),
                        ),
                    )

                if linked_schedule_id.isdigit():
                    execute_db(
                        """
                        UPDATE counsel_schedules
                        SET status = 'done'
                        WHERE id = ?
                        """,
                        (int(linked_schedule_id),),
                    )
                    execute_db("UPDATE counsel_logs SET schedule_id = ? WHERE id = ?", (int(linked_schedule_id), log_id))
                    flash("연결된 상담 일정이 완료 처리되었습니다.")
                else:
                    # 일정에서 들어오지 않았어도, 그날 그 학생 예정 일정이 하나뿐이면 그 일정의 기록으로 본다.
                    same_day = query_db(
                        "SELECT id FROM counsel_schedules WHERE student_id = ? AND schedule_date = ? AND status = 'planned'",
                        (int(student_id), date),
                    )
                    if len(same_day) == 1:
                        execute_db("UPDATE counsel_schedules SET status = 'done' WHERE id = ?", (same_day[0]["id"],))
                        execute_db("UPDATE counsel_logs SET schedule_id = ? WHERE id = ?", (same_day[0]["id"], log_id))
                        flash("같은 날 잡혀 있던 상담 일정을 완료 처리했습니다.")

                followup_result = sync_followup_schedule_for_log(
                    log_id=log_id,
                    student_id=int(student_id),
                    next_date=next_date,
                    summary=summary,
                    action_plan=action_plan,
                )
                if followup_result == "created":
                    flash("다음 상담일이 일정에 자동 등록되었습니다.")
                elif followup_result == "updated":
                    flash("다음 상담일 일정이 자동 업데이트되었습니다.")

                flash("상담일지가 저장되었습니다.")
                return redirect(url_for("student_detail", student_id=student_id))

        return render_template(
            "new_log.html",
            schedule_slots=get_schedule_slots(),
            yesterday_iso=(datetime.now().date() - timedelta(days=1)).isoformat(),
            students=student_rows,
            requested_student_id=int(requested_student) if requested_student.isdigit() else None,
            today_iso=datetime.now().date().isoformat(),
            prefill_schedule=prefill_schedule,
            grades=grades,
            grade_class_map=grade_class_map,
            counsel_types=counsel_types,
            counsel_type_names=[row["name"] for row in counsel_types],
        )

    @app.route("/logs/<int:log_id>/confirmation")
    def log_confirmation(log_id: int) -> str:
        row = query_db(
            """
            SELECT l.id, l.date, l.type, l.summary, l.detail, l.counsel_period,
                   s.id AS student_id, s.name AS student_name, COALESCE(l.grade_at, s.grade) AS grade, COALESCE(l.class_no_at, s.class_no) AS class_no, COALESCE(l.class_name_at, s.class_name) AS class_name
            FROM counsel_logs l
            JOIN students s ON s.id = l.student_id
            WHERE l.id = ?
            """,
            (log_id,),
            one=True,
        )
        if row is None:
            flash("상담일지를 찾을 수 없습니다.")
            return redirect(url_for("logs_list"))

        return render_template(
            "log_confirmation_print.html",
            log=row,
            printed_at=datetime.now().strftime("%Y-%m-%d"),
            school_name=get_app_setting("school_name", "정동고등학교"),
            counselor_name=get_app_setting("counselor_name", "전문상담교사"),
        )

    @app.route("/logs/<int:log_id>/edit", methods=["GET", "POST"])
    def edit_log(log_id: int) -> str:
        log_row = query_db(
            """
            SELECT id, student_id, date, type, summary, detail, action_plan, main_category, sub_category, media_type, counsel_period, duration_minutes, next_date
            FROM counsel_logs
            WHERE id = ?
            """,
            (log_id,),
            one=True,
        )
        if log_row is None:
            flash("상담일지를 찾을 수 없습니다.")
            return redirect(url_for("students"))

        student_rows = query_db(
            "SELECT id, student_no, name, grade, class_no, class_name FROM students "
            "WHERE (status IS NULL OR status = '재학') OR id = (SELECT student_id FROM counsel_logs WHERE id = ?) ORDER BY grade, class_no, name",
            (log_id,),
        )
        counsel_types = get_counsel_types()
        grades, grade_class_map = get_grade_class_filters(student_rows)

        if request.method == "POST":
            student_id = request.form.get("student_id", "").strip()
            log_date = request.form.get("date", "").strip()
            log_date = normalize_iso_date(log_date) or log_date
            log_type = request.form.get("type", "").strip()
            summary = request.form.get("summary", "").strip()
            detail = request.form.get("detail", "").strip()
            action_plan = request.form.get("action_plan", "").strip()
            main_category = request.form.get("main_category", "").strip() or "상담"
            sub_category = request.form.get("sub_category", "").strip() or "개인상담"
            media_type = request.form.get("media_type", "").strip() or "면담"
            media_type = normalize_media_type(media_type)
            main_category, sub_category, log_type = normalize_log_classification(main_category, sub_category, log_type)
            counsel_period = request.form.get("counsel_period", "").strip()
            duration_minutes_raw = request.form.get("duration_minutes", "").strip()
            next_date = request.form.get("next_date", "").strip()

            duration_minutes = None
            field_errors = log_form_errors(student_id, log_date, log_type, summary, duration_minutes_raw)
            if duration_minutes_raw and "duration_minutes" not in field_errors:
                duration_minutes = int(duration_minutes_raw)

            if field_errors:
                flash(f"저장하지 못했습니다. {len(field_errors)}곳을 확인해 주세요.", "error")
                g.field_errors = field_errors
                g.posted = {k: v for k, v in request.form.items() if k != "_csrf"}
            else:
                execute_db(
                    """
                    UPDATE counsel_logs
                    SET student_id = ?, date = ?, type = ?, summary = ?, detail = ?, action_plan = ?,
                        main_category = ?, sub_category = ?, media_type = ?,
                        counsel_period = ?, duration_minutes = ?, next_date = ?
                    WHERE id = ?
                    """,
                    (
                        student_id,
                        log_date,
                        log_type,
                        summary,
                        detail,
                        action_plan,
                        main_category,
                        sub_category,
                        media_type,
                        counsel_period or None,
                        duration_minutes,
                        next_date or None,
                        log_id,
                    ),
                )
                followup_result = sync_followup_schedule_for_log(
                    log_id=log_id,
                    student_id=int(student_id),
                    next_date=next_date,
                    summary=summary,
                    action_plan=action_plan,
                )
                if followup_result == "created":
                    flash("다음 상담일이 일정에 자동 등록되었습니다.")
                elif followup_result == "updated":
                    flash("다음 상담일 일정이 자동 업데이트되었습니다.")
                elif followup_result == "deleted":
                    flash("비어 있는 다음 상담일 일정은 자동 삭제되었습니다.")
                flash("상담일지를 수정했습니다.")
                return redirect(url_for("student_detail", student_id=student_id))

        attachments = query_db(
            "SELECT id, file_path, original_name FROM attachments WHERE log_id = ? ORDER BY id",
            (log_id,),
        )
        return render_template(
            "edit_log.html",
            schedule_slots=get_schedule_slots(),
            today_iso=datetime.now().date().isoformat(),
            yesterday_iso=(datetime.now().date() - timedelta(days=1)).isoformat(),
            log=log_row,
            attachments=attachments,
            students=student_rows,
            grades=grades,
            grade_class_map=grade_class_map,
            counsel_types=counsel_types,
            counsel_type_names=[row["name"] for row in counsel_types],
        )

    @app.route("/logs/<int:log_id>/delete", methods=["POST"])
    def delete_log(log_id: int) -> str:
        log_row = query_db("SELECT id, student_id FROM counsel_logs WHERE id = ?", (log_id,), one=True)
        if log_row is None:
            flash("상담일지를 찾을 수 없습니다.")
            return redirect(url_for("students"))

        files = query_db("SELECT file_path FROM attachments WHERE log_id = ?", (log_id,))
        for file_row in files:
            (UPLOAD_DIR / file_row["file_path"]).unlink(missing_ok=True)

        execute_db("DELETE FROM attachments WHERE log_id = ?", (log_id,))
        execute_db("DELETE FROM counsel_schedules WHERE linked_log_id = ?", (log_id,))
        execute_db("DELETE FROM counsel_logs WHERE id = ?", (log_id,))
        flash("상담일지를 삭제했습니다.")
        return redirect(url_for("student_detail", student_id=log_row["student_id"]))


    @app.route("/students/<int:student_id>/update", methods=["POST"])
    def update_student(student_id: int) -> str:
        student = query_db("SELECT id FROM students WHERE id = ?", (student_id,), one=True)
        if student is None:
            flash("학생을 찾을 수 없습니다.")
            return redirect(url_for("students"))

        current = query_db("SELECT * FROM students WHERE id = ?", (student_id,), one=True)
        student_no = request.form.get("student_no", "").strip()
        name = request.form.get("name", current["name"] or "").strip()
        grade = request.form.get("grade", current["grade"] or "").strip()
        class_no = request.form.get("class_no", current["class_no"] or "").strip()
        homeroom_teacher = request.form.get("homeroom_teacher", current["homeroom_teacher"] or "").strip()
        status = request.form.get("status", current["status"] or ACTIVE_STATUS).strip()
        if status not in STUDENT_STATUSES:
            status = ACTIVE_STATUS
        phone = request.form.get("phone", "").strip()
        guardian_phone = request.form.get("guardian_phone", "").strip()
        note = request.form.get("note", "").strip()

        if not student_no or not name:
            flash("학번과 이름은 비워둘 수 없습니다.")
            return redirect(url_for("student_detail", student_id=student_id))

        class_name = f"{grade}-{class_no}" if grade and class_no else (current["class_name"] or "")
        try:
            execute_db(
                """
                UPDATE students
                SET student_no = ?, name = ?, grade = ?, class_no = ?, class_name = ?, homeroom_teacher = ?,
                    status = ?, phone = ?, guardian_phone = ?, note = ?
                WHERE id = ?
                """,
                (student_no, name, grade or None, class_no or None, class_name or None, homeroom_teacher or None,
                 status, phone, guardian_phone, note, student_id),
            )
            flash("학생 정보를 수정했습니다.")
        except sqlite3.IntegrityError:
            flash("이미 등록된 학번입니다.")

        return redirect(url_for("student_detail", student_id=student_id))

    @app.route("/students/<int:student_id>/record-form")
    def student_record_form(student_id: int) -> str:
        student = query_db(
            "SELECT id, student_no, name, grade, class_no, class_name, homeroom_teacher, phone, guardian_phone, note FROM students WHERE id = ?",
            (student_id,),
            one=True,
        )
        if student is None:
            flash("학생을 찾을 수 없습니다.")
            return redirect(url_for("students"))

        logs = query_db(
            """
            SELECT id, date, type, summary, detail, action_plan,
                   main_category, sub_category, media_type,
                   counsel_period, duration_minutes, next_date
            FROM counsel_logs
            WHERE student_id = ?
            ORDER BY date ASC, created_at ASC
            """,
            (student_id,),
        )

        counseling_dates = [row["date"] for row in logs[:18]]
        date_slots_first = counseling_dates[:9]
        date_slots_second = counseling_dates[9:18]
        while len(date_slots_first) < 9:
            date_slots_first.append("")
        while len(date_slots_second) < 9:
            date_slots_second.append("")

        counselor_name = get_app_setting("counselor_name", student["homeroom_teacher"] or "-")
        school_name = get_app_setting("school_name", "정동고등학교")
        end_date = logs[-1]["date"] if logs else ""
        closing_comment = logs[-1]["action_plan"] if logs and logs[-1]["action_plan"] else ""

        return render_template(
            "student_record_form_print.html",
            student=student,
            logs=logs,
            date_slots_first=date_slots_first,
            date_slots_second=date_slots_second,
            counselor_name=counselor_name,
            school_name=school_name,
            end_date=end_date,
            closing_comment=closing_comment,
            printed_at=datetime.now().strftime("%Y-%m-%d %H:%M"),
        )


    @app.route("/students/<int:student_id>/print")
    def student_print(student_id: int) -> str:
        student = query_db(
            "SELECT id, student_no, name, grade, class_no, class_name, homeroom_teacher, phone, guardian_phone, note FROM students WHERE id = ?",
            (student_id,),
            one=True,
        )
        if student is None:
            flash("학생을 찾을 수 없습니다.")
            return redirect(url_for("students"))

        date_from = request.args.get("date_from", "").strip()
        date_to = request.args.get("date_to", "").strip()

        query = (
            """
            SELECT id, date, type, summary, detail, action_plan, main_category, sub_category, media_type, counsel_period, duration_minutes, next_date, created_at
            FROM counsel_logs
            WHERE student_id = ?
            """
        )
        params: list[Any] = [student_id]
        if date_from:
            query += " AND date >= ?"
            params.append(date_from)
        if date_to:
            query += " AND date <= ?"
            params.append(date_to)

        query += " ORDER BY date DESC, created_at DESC"
        logs = query_db(query, tuple(params))

        return render_template(
            "student_print.html",
            student=student,
            logs=logs,
            date_from=date_from,
            date_to=date_to,
            printed_at=datetime.now().strftime("%Y-%m-%d %H:%M"),
        )


    @app.route("/students/<int:student_id>/voucher-referral", methods=["GET", "POST"])
    def student_voucher_referral(student_id: int) -> str:
        student = query_db(
            "SELECT id, student_no, name, grade, class_no, class_name, homeroom_teacher, phone, guardian_phone FROM students WHERE id = ?",
            (student_id,),
            one=True,
        )
        if student is None:
            flash("학생을 찾을 수 없습니다.")
            return redirect(url_for("students"))

        if request.method == "POST":
            birth_date = request.form.get("birth_date", "").strip()
            address = request.form.get("address", "").strip()
            chief_complaint = request.form.get("chief_complaint", "").strip()
            referral_reason = request.form.get("referral_reason", "").strip()
            now = datetime.now().isoformat(timespec="seconds")
            execute_db(
                """
                INSERT INTO student_voucher_referrals(
                    student_id, birth_date, address, chief_complaint, referral_reason, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(student_id) DO UPDATE SET
                    birth_date = excluded.birth_date,
                    address = excluded.address,
                    chief_complaint = excluded.chief_complaint,
                    referral_reason = excluded.referral_reason,
                    updated_at = excluded.updated_at
                """,
                (student_id, birth_date or None, address or None, chief_complaint or None, referral_reason or None, now, now),
            )
            flash("바우처사업 의뢰서 내용을 저장했습니다.")
            return redirect(url_for("student_voucher_referral", student_id=student_id))

        referral = query_db(
            """
            SELECT birth_date, address, chief_complaint, referral_reason, updated_at
            FROM student_voucher_referrals
            WHERE student_id = ?
            """,
            (student_id,),
            one=True,
        )
        return render_template(
            "student_voucher_referral_form.html",
            student=student,
            referral=referral,
        )

    @app.route("/students/<int:student_id>/voucher-referral/print")
    def student_voucher_referral_print(student_id: int) -> str:
        student = query_db(
            "SELECT id, student_no, name, grade, class_no, class_name, homeroom_teacher, phone, guardian_phone FROM students WHERE id = ?",
            (student_id,),
            one=True,
        )
        if student is None:
            flash("학생을 찾을 수 없습니다.")
            return redirect(url_for("students"))

        referral = query_db(
            """
            SELECT birth_date, address, chief_complaint, referral_reason, updated_at
            FROM student_voucher_referrals
            WHERE student_id = ?
            """,
            (student_id,),
            one=True,
        )
        if referral is None:
            flash("먼저 바우처사업 의뢰서 내용을 저장해 주세요.")
            return redirect(url_for("student_voucher_referral", student_id=student_id))

        school_name = get_app_setting("school_name", "정동고등학교")
        counselor_name = get_app_setting("counselor_name", student["homeroom_teacher"] or "")

        logs = query_db(
            """
            SELECT date, summary
            FROM counsel_logs
            WHERE student_id = ?
            ORDER BY date DESC, created_at DESC
            LIMIT 8
            """,
            (student_id,),
        )
        logs_ordered = list(reversed(logs))
        counsel_detail_rows: list[tuple[Any | None, Any | None]] = []
        for idx in range(0, 8, 2):
            left = logs_ordered[idx] if idx < len(logs_ordered) else None
            right = logs_ordered[idx + 1] if idx + 1 < len(logs_ordered) else None
            counsel_detail_rows.append((left, right))

        return render_template(
            "student_voucher_referral_print.html",
            student=student,
            referral=referral,
            school_name=school_name,
            counselor_name=counselor_name,
            counsel_detail_rows=counsel_detail_rows,
            printed_at=datetime.now().strftime("%Y-%m-%d %H:%M"),
        )


    @app.route("/students/<int:student_id>/case-concept", methods=["POST"])
    def save_case_concept(student_id: int) -> str:
        student = query_db("SELECT id FROM students WHERE id = ?", (student_id,), one=True)
        if student is None:
            flash("학생을 찾을 수 없습니다.")
            return redirect(url_for("students"))

        content = request.form.get("case_concept", "").strip()
        if not content:
            flash("사례개념화 내용을 입력해 주세요.")
            return redirect(url_for("student_detail", student_id=student_id))

        execute_db(
            """
            INSERT INTO student_case_concepts(student_id, content, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(student_id) DO UPDATE SET
                content = excluded.content,
                updated_at = excluded.updated_at
            """,
            (student_id, content, datetime.now().isoformat(timespec="seconds")),
        )
        flash("사례개념화를 저장했습니다.")
        return redirect(url_for("student_detail", student_id=student_id))

    @app.route("/students/<int:student_id>")
    def student_detail(student_id: int) -> str:
        student = query_db(
            "SELECT id, student_no, name, grade, class_no, class_name, homeroom_teacher, phone, guardian_phone, note, COALESCE(status, '재학') AS status, school_year FROM students WHERE id = ?",
            (student_id,),
            one=True,
        )
        if student is None:
            flash("학생을 찾을 수 없습니다.")
            return redirect(url_for("students"))

        # 기록 순서: 날짜순(오래된 것부터, 기본) / 최신순. 한 번 고르면 기억합니다.
        requested_order = request.args.get("order", "").strip().lower()
        if requested_order in {"asc", "desc"}:
            set_app_setting("timeline_order", requested_order)
            log_order = requested_order
        else:
            log_order = get_app_setting("timeline_order", "asc").strip().lower()
            if log_order not in {"asc", "desc"}:
                log_order = "asc"
        sql_dir = "ASC" if log_order == "asc" else "DESC"
        log_rows = query_db(
            f"""
            SELECT id, date, type, summary, detail, action_plan, main_category, sub_category, media_type, counsel_period, duration_minutes, next_date, created_at
            FROM counsel_logs
            WHERE student_id = ?
            ORDER BY date {sql_dir}, created_at {sql_dir}, id {sql_dir}
            """,
            (student_id,),
        )
        concept_row = query_db(
            "SELECT content, updated_at FROM student_case_concepts WHERE student_id = ?",
            (student_id,),
            one=True,
        )

        logs_with_files: list[dict[str, Any]] = []
        for row in log_rows:
            files = query_db(
                "SELECT id, file_path, original_name FROM attachments WHERE log_id = ? ORDER BY id",
                (row["id"],),
            )
            logs_with_files.append({"log": row, "files": files})

        roster = query_db(
            """
            SELECT s.id, s.name, s.student_no, s.class_no,
                   (SELECT COUNT(*) FROM counsel_logs l WHERE l.student_id = s.id) AS log_count,
                   (SELECT COUNT(*) FROM homeroom_referrals r WHERE r.student_id = s.id) AS referral_count
            FROM students s
            WHERE COALESCE(s.class_name, '') = COALESCE(?, '') AND (s.status IS NULL OR s.status = '재학' OR s.id = ?)
              AND s.student_no != 'NEIS_IMPORT'
            ORDER BY s.student_no, s.name
            """,
            (student["class_name"], student_id),
        ) if student["class_name"] else []
        referrals = query_db(
            "SELECT id, teacher_name, request_reason, created_at FROM homeroom_referrals WHERE student_id = ? ORDER BY created_at DESC",
            (student_id,),
        )
        absences = query_db(
            "SELECT id, start_date, home_visit_done, home_visit_done_at, is_active, return_date FROM unexcused_absences WHERE student_id = ? ORDER BY start_date DESC",
            (student_id,),
        )
        next_schedule = query_db(
            """
            SELECT schedule_date, schedule_time, title FROM counsel_schedules
            WHERE student_id = ? AND status = 'planned' AND schedule_date >= ?
            ORDER BY schedule_date, schedule_time LIMIT 1
            """,
            (student_id, datetime.now().date().isoformat()),
            one=True,
        )
        type_counts: dict[str, int] = {}
        months: list[dict[str, Any]] = []
        for item in logs_with_files:
            log = item["log"]
            type_counts[log["type"]] = type_counts.get(log["type"], 0) + 1
            key = (log["date"] or "")[:7]
            if not months or months[-1]["key"] != key:
                label = f"{int(key[:4])}년 {int(key[5:7])}월" if len(key) == 7 and key[:4].isdigit() and key[5:7].isdigit() else "날짜 없음"
                months.append({"key": key, "label": label, "entries": []})
            try:
                item["weekday"] = "월화수목금토일"[date.fromisoformat(log["date"]).weekday()] + "요일"
            except (TypeError, ValueError):
                item["weekday"] = ""
            months[-1]["entries"].append(item)
        top_types = [name for name, _ in sorted(type_counts.items(), key=lambda kv: -kv[1])[:2]]

        return render_template(
            "student_detail.html",
            student=student,
            logs=logs_with_files,
            log_months=months,
            log_order=log_order,
            roster=roster,
            referrals=referrals,
            absences=absences,
            next_schedule=next_schedule,
            top_types=top_types,
            case_concept=concept_row,
            case_concept_theories=CASE_CONCEPT_THEORIES,
            student_statuses=STUDENT_STATUSES,
            counsel_types=sort_types_by_use(get_counsel_types()),
            today_iso=datetime.now().date().isoformat(),
        )

    @app.route("/students/<int:student_id>/recent-logs.json")
    def student_recent_logs(student_id: int):
        exclude = request.args.get("exclude", "").strip()
        rows = query_db(
            """
            SELECT id, date, type, counsel_period, summary, action_plan
            FROM counsel_logs
            WHERE student_id = ? AND id != ?
            ORDER BY date DESC, created_at DESC
            LIMIT 3
            """,
            (student_id, int(exclude) if exclude.isdigit() else -1),
        )
        total = query_db("SELECT COUNT(*) AS cnt FROM counsel_logs WHERE student_id = ?", (student_id,), one=True)["cnt"]
        resp = jsonify({
            "total": total,
            "detail_url": url_for("student_detail", student_id=student_id),
            "logs": [
                {
                    "id": r["id"], "date": r["date"], "type": r["type"], "period": r["counsel_period"] or "",
                    "summary": r["summary"], "plan": r["action_plan"] or "",
                    "url": url_for("edit_log", log_id=r["id"]),
                }
                for r in rows
            ],
        })
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.route("/uploads/<path:filename>")
    def uploaded_file(filename: str):
        row = query_db("SELECT original_name FROM attachments WHERE file_path = ? ORDER BY id DESC LIMIT 1", (filename,), one=True)
        download_name = (row["original_name"] if row and row["original_name"] else None) or filename
        return send_from_directory(UPLOAD_DIR, filename, as_attachment=True, download_name=download_name)

    @app.route("/favicon.ico")
    def favicon():
        for name in ("counselog.ico", "favicon.ico"):
            icon_path = STATIC_DIR / name
            if icon_path.exists():
                return send_from_directory(STATIC_DIR, name)
        return "", 204

    @app.route("/init-db")
    def init_db_route() -> str:
        init_db()
        flash("데이터베이스를 초기화했습니다.")
        return redirect(url_for("index"))

    return app


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def sync_followup_schedule_for_log(
    log_id: int,
    student_id: int,
    next_date: str,
    summary: str,
    action_plan: str,
) -> str:
    existing = query_db(
        "SELECT id FROM counsel_schedules WHERE linked_log_id = ? ORDER BY id LIMIT 1",
        (log_id,),
        one=True,
    )
    if not next_date:
        if existing is not None:
            execute_db("DELETE FROM counsel_schedules WHERE linked_log_id = ?", (log_id,))
            return "deleted"
        return "none"

    title = f"후속상담 - {(summary or '상담').strip()}"
    note = (action_plan or "").strip() or None
    now = datetime.now().isoformat(timespec="seconds")

    if existing is not None:
        execute_db(
            """
            UPDATE counsel_schedules
            SET student_id = ?, schedule_date = ?, schedule_time = NULL, title = ?, note = ?, status = 'planned'
            WHERE linked_log_id = ?
            """,
            (student_id, next_date, title, note, log_id),
        )
        return "updated"

    execute_db(
        """
        INSERT INTO counsel_schedules(student_id, schedule_date, schedule_time, title, note, status, created_at, linked_log_id)
        VALUES (?, ?, NULL, ?, ?, 'planned', ?, ?)
        """,
        (student_id, next_date, title, note, now, log_id),
    )
    return "created"


HOMEROOM_INITIAL_PASSWORD = "1234"
HOMEROOM_REFERRAL_CONCERNS = [
    "교우관계",
    "가족갈등",
    "대인관계",
    "진로",
    "과잉행동/주의력 결핍",
    "사별경험",
    "소극적 성격",
    "불안/우울",
    "충동/분노조절",
    "품행/문제행동",
    "목표부재",
    "선택적 함구",
    "음주/흡연",
    "이성문제",
    "주의산만",
    "학업부진",
    "무단/잦은 결석",
    "인터넷/스마트폰 과의존",
    "학습부적응",
    "기타",
]
HOMEROOM_REFERRAL_FAMILY_TYPES = ["일반가정", "다문화", "한부모", "조손가정"]


def split_csv_text(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [part.strip() for part in str(raw).split(",") if part.strip()]


def create_notification(notification_type: str, message: str, link_url: str = "", related_request_id: int | None = None) -> int:
    return execute_db(
        """
        INSERT INTO notifications(type, message, link_url, related_request_id, is_read, created_at)
        VALUES (?, ?, ?, ?, 0, ?)
        """,
        (notification_type, message, link_url or None, related_request_id, datetime.now().isoformat(timespec="seconds")),
    )


def get_homeroom_account_by_name(name: str):
    if not name:
        return None
    return query_db("SELECT name, password_hash, must_change_password FROM homeroom_teacher_accounts WHERE name = ?", (name,), one=True)


def has_homeroom_students(name: str) -> bool:
    if not name:
        return False
    row = query_db("SELECT COUNT(*) AS cnt FROM students WHERE homeroom_teacher = ? AND (status IS NULL OR status = '재학')", (name,), one=True)
    return bool(row and row["cnt"])


def get_current_homeroom_teacher_name() -> str:
    if not session.get("homeroom_authenticated"):
        return ""
    return str(session.get("homeroom_teacher_name", "")).strip()


def build_absence_tracked_rows(rows, holidays: set[str], today: date) -> list[dict[str, Any]]:
    tracked: list[dict[str, Any]] = []
    for row in rows:
        try:
            start = date.fromisoformat(row["start_date"])
        except ValueError:
            continue
        is_active = bool(row["is_active"] if row["is_active"] is not None else 1)
        end_date = today
        if not is_active:
            try:
                end_date = date.fromisoformat((row["return_date"] or "").strip())
            except ValueError:
                end_date = today

        absence_days = business_days_count(start, end_date, holidays)
        danger_ratio = min(max(absence_days / 7.0, 0), 1)
        tracked.append(
            {
                "row": row,
                "absence_days": absence_days,
                "is_report_due": absence_days >= 7,
                "is_home_visit_due": absence_days >= 2,
                "danger_ratio": danger_ratio,
                "is_active": is_active,
            }
        )
    return tracked


def init_db() -> None:
    conn = get_db()
    with conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS students (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_no TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                grade TEXT,
                class_no TEXT,
                class_name TEXT,
                homeroom_teacher TEXT,
                phone TEXT,
                guardian_phone TEXT,
                note TEXT
            );

            CREATE TABLE IF NOT EXISTS counsel_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id INTEGER NOT NULL,
                date TEXT NOT NULL,
                type TEXT NOT NULL,
                summary TEXT NOT NULL,
                detail TEXT,
                action_plan TEXT,
                main_category TEXT,
                sub_category TEXT,
                media_type TEXT,
                counsel_period TEXT,
                duration_minutes INTEGER,
                next_date TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY(student_id) REFERENCES students(id)
            );

            CREATE TABLE IF NOT EXISTS attachments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                log_id INTEGER NOT NULL,
                file_path TEXT NOT NULL,
                original_name TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(log_id) REFERENCES counsel_logs(id)
            );

            CREATE TABLE IF NOT EXISTS counsel_schedules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id INTEGER,
                schedule_date TEXT NOT NULL,
                schedule_time TEXT,
                title TEXT NOT NULL,
                note TEXT,
                status TEXT NOT NULL DEFAULT 'planned',
                created_at TEXT NOT NULL,
                FOREIGN KEY(student_id) REFERENCES students(id)
            );

            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS student_case_concepts (
                student_id INTEGER PRIMARY KEY,
                content TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(student_id) REFERENCES students(id)
            );

            CREATE TABLE IF NOT EXISTS student_voucher_referrals (
                student_id INTEGER PRIMARY KEY,
                birth_date TEXT,
                address TEXT,
                chief_complaint TEXT,
                referral_reason TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(student_id) REFERENCES students(id)
            );

            CREATE TABLE IF NOT EXISTS unexcused_absences (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id INTEGER NOT NULL,
                start_date TEXT NOT NULL,
                home_visit_done INTEGER NOT NULL DEFAULT 0,
                home_visit_done_at TEXT,
                is_active INTEGER NOT NULL DEFAULT 1,
                return_date TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY(student_id) REFERENCES students(id)
            );

            CREATE TABLE IF NOT EXISTS school_holidays (
                holiday_date TEXT PRIMARY KEY,
                name TEXT
            );

            CREATE TABLE IF NOT EXISTS school_vacations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                start_date TEXT NOT NULL,
                end_date TEXT NOT NULL,
                name TEXT
            );

            CREATE TABLE IF NOT EXISTS incoming_counsel_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                external_response_id TEXT UNIQUE,
                source TEXT NOT NULL DEFAULT 'google_form',
                student_name TEXT,
                student_no TEXT,
                grade TEXT,
                class_no TEXT,
                phone TEXT,
                request_title TEXT,
                request_content TEXT,
                requested_date TEXT,
                requested_time TEXT,
                payload_json TEXT,
                source_ip TEXT,
                status TEXT NOT NULL DEFAULT 'new',
                linked_schedule_id INTEGER,
                submitted_at TEXT,
                processed_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                type TEXT NOT NULL,
                message TEXT NOT NULL,
                link_url TEXT,
                related_request_id INTEGER,
                is_read INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS homeroom_teacher_accounts (
                name TEXT PRIMARY KEY,
                password_hash TEXT NOT NULL,
                must_change_password INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS homeroom_referrals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                teacher_name TEXT NOT NULL,
                student_id INTEGER NOT NULL,
                student_name_snapshot TEXT NOT NULL,
                consult_time_first TEXT,
                consult_time_second TEXT,
                consult_time_other TEXT,
                parent_contact TEXT,
                birth_date TEXT,
                recent_grade_level TEXT,
                concern_flags TEXT,
                family_types TEXT,
                request_reason TEXT,
                behavior_traits TEXT,
                past_history TEXT,
                counseling_notes TEXT,
                parent_consent INTEGER NOT NULL DEFAULT 0,
                parent_name TEXT,
                consent_date TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(student_id) REFERENCES students(id)
            );

            CREATE TABLE IF NOT EXISTS counsel_types (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                sort_order INTEGER NOT NULL DEFAULT 0
            );
            """
        )
        add_column_if_missing(conn, "students", "grade", "TEXT")
        add_column_if_missing(conn, "students", "class_no", "TEXT")
        add_column_if_missing(conn, "students", "homeroom_teacher", "TEXT")
        add_column_if_missing(conn, "counsel_logs", "main_category", "TEXT")
        add_column_if_missing(conn, "counsel_logs", "sub_category", "TEXT")
        add_column_if_missing(conn, "counsel_logs", "media_type", "TEXT")
        add_column_if_missing(conn, "counsel_logs", "counsel_period", "TEXT")
        add_column_if_missing(conn, "counsel_logs", "duration_minutes", "INTEGER")
        add_column_if_missing(conn, "counsel_schedules", "linked_log_id", "INTEGER")
        # 이 상담일지를 낳은 일정(일정에서 '기록 쓰기'로 들어왔거나 같은 날 예정 일정과 묶인 경우)
        add_column_if_missing(conn, "counsel_logs", "schedule_id", "INTEGER")
        # 예전에 '2026. 3. 5'처럼 저장된 날짜를 2026-03-05로 맞춰 날짜순 정렬이 어긋나지 않게 합니다.
        for row in conn.execute(
            "SELECT id, date FROM counsel_logs WHERE date IS NOT NULL AND date != '' AND date NOT GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'"
        ).fetchall():
            fixed = normalize_iso_date(row[1])
            if fixed:
                conn.execute("UPDATE counsel_logs SET date = ? WHERE id = ?", (fixed, row[0]))
        add_column_if_missing(conn, "unexcused_absences", "is_active", "INTEGER NOT NULL DEFAULT 1")
        add_column_if_missing(conn, "unexcused_absences", "return_date", "TEXT")
        # 학년도 진급: 학생 상태·학년도, 상담 당시 학년/반 기록
        add_column_if_missing(conn, "students", "status", "TEXT NOT NULL DEFAULT '재학'")
        add_column_if_missing(conn, "students", "school_year", "TEXT")
        conn.execute("UPDATE students SET school_year = ? WHERE school_year IS NULL OR school_year = ''", (str(current_school_year()),))
        add_column_if_missing(conn, "counsel_logs", "grade_at", "TEXT")
        add_column_if_missing(conn, "counsel_logs", "class_no_at", "TEXT")
        add_column_if_missing(conn, "counsel_logs", "class_name_at", "TEXT")
        conn.execute(
            """
            UPDATE counsel_logs SET
                grade_at = (SELECT grade FROM students WHERE students.id = counsel_logs.student_id),
                class_no_at = (SELECT class_no FROM students WHERE students.id = counsel_logs.student_id),
                class_name_at = (SELECT class_name FROM students WHERE students.id = counsel_logs.student_id)
            WHERE class_name_at IS NULL AND grade_at IS NULL
            """
        )
        # 새 상담 기록에는 그때의 학년/반을 자동으로 함께 저장합니다(진급 뒤에도 지난 대장·통계가 바뀌지 않게).
        conn.execute(
            """
            CREATE TRIGGER IF NOT EXISTS counsel_logs_snapshot_class
            AFTER INSERT ON counsel_logs
            WHEN NEW.grade_at IS NULL AND NEW.class_name_at IS NULL
            BEGIN
                UPDATE counsel_logs SET
                    grade_at = (SELECT grade FROM students WHERE id = NEW.student_id),
                    class_no_at = (SELECT class_no FROM students WHERE id = NEW.student_id),
                    class_name_at = (SELECT class_name FROM students WHERE id = NEW.student_id)
                WHERE id = NEW.id;
            END
            """
        )
        conn.commit()
        seed_default_counsel_types(conn)
    conn.close()



def add_column_if_missing(conn: sqlite3.Connection, table: str, column: str, col_type: str) -> None:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    existing = {row[1] for row in rows}
    if column not in existing:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_type}")


def get_korean_public_holidays(years: set[int]) -> dict[str, str]:
    years = {y for y in years if isinstance(y, int)}
    if not years:
        years = {datetime.now().year}

    # `holidays` 패키지가 설치된 경우 한국 공휴일(대체공휴일 포함)을 사용
    if importlib_util.find_spec("holidays") is not None:
        try:
            holidays_mod = import_module("holidays")
            kr = holidays_mod.KR(years=sorted(years))
            return {d.isoformat(): str(name) for d, name in kr.items()}
        except Exception:
            # 패키징 환경에서 holidays 내부 의존성이 누락되더라도 앱은 fallback으로 동작
            pass

    # 패키지가 없을 때 최소한의 고정 공휴일 fallback
    fixed: dict[str, str] = {}
    for y in years:
        for md, name in [
            ("01-01", "신정"),
            ("03-01", "삼일절"),
            ("05-05", "어린이날"),
            ("06-06", "현충일"),
            ("08-15", "광복절"),
            ("10-03", "개천절"),
            ("10-09", "한글날"),
            ("12-25", "성탄절"),
        ]:
            fixed[f"{y}-{md}"] = name

    # fallback에서도 대체공휴일(주말 겹침 시 다음 평일)을 최대한 반영
    for holiday_date, holiday_name in list(fixed.items()):
        try:
            d = date.fromisoformat(holiday_date)
        except ValueError:
            continue
        if d.weekday() not in {5, 6}:  # 토/일만 대체공휴일 생성
            continue

        substitute = d + timedelta(days=(7 - d.weekday()))
        while substitute.isoformat() in fixed:
            substitute += timedelta(days=1)
        fixed[substitute.isoformat()] = f"대체공휴일({holiday_name})"

    return fixed


def normalize_media_type(media_type: str | None) -> str:
    raw = (media_type or "").strip()
    if raw in {"면담", "전화상담", "사이버상담"}:
        return raw
    if raw == "전화":
        return "전화상담"
    if raw == "사이버":
        return "사이버상담"
    return "면담"


def normalize_log_classification(main_category: str | None, sub_category: str | None, counsel_type: str | None) -> tuple[str, str, str]:
    main = (main_category or "상담").strip() or "상담"
    sub = (sub_category or "").strip()
    typ = (counsel_type or "").strip()

    if main not in {"상담", "검사", "자문"}:
        main = "상담"

    if main == "검사":
        sub = "심리검사"
        allowed = {"개인심리검사", "집단심리검사", "기타"}
        if typ not in allowed:
            typ = "기타"
        return main, sub, typ

    if main == "자문":
        sub = "교원자문"
        allowed = {"학교학습", "사회성발달", "정서발달", "진로발달", "행동발달", "기타"}
        if typ not in allowed:
            typ = "기타"
        return main, sub, typ

    # main == 상담
    if sub not in {"개인상담", "학부모상담", "집단상담"}:
        sub = "개인상담"

    if sub == "학부모상담":
        allowed = {"학생관련상담", "교사관련상담", "학습관련상담", "기타"}
        if typ not in allowed:
            typ = "기타"
        return main, sub, typ

    if sub == "집단상담":
        aliases = {
            "성격": "성격/대인관계",
            "대인관계": "성격/대인관계",
            "학교폭력 가해": "학교폭력",
            "학교폭력 피해": "학교폭력",
        }
        if typ in aliases:
            typ = aliases[typ]
        allowed = {"학업", "진로", "학교폭력", "성격/대인관계"}
        if typ not in allowed:
            typ = "학업"
        return main, sub, typ

    # 개인상담
    return main, sub, typ


def normalize_neis_counsel_type(sub_category: str | None, counsel_type: str | None, main_category: str | None) -> str:
    _, _, normalized_type = normalize_log_classification(main_category, sub_category, counsel_type)
    return normalized_type


def get_vacation_date_map(range_start: date, range_end: date) -> dict[str, str]:
    rows = query_db("SELECT start_date, end_date, name FROM school_vacations")
    mapped: dict[str, str] = {}
    for row in rows:
        try:
            start = date.fromisoformat(row["start_date"])
            end = date.fromisoformat(row["end_date"])
        except ValueError:
            continue
        if end < start:
            continue
        overlap_start = max(start, range_start)
        overlap_end = min(end, range_end)
        if overlap_end < overlap_start:
            continue
        label = row["name"] or "방학"
        current = overlap_start
        while current <= overlap_end:
            mapped[current.isoformat()] = label
            current += timedelta(days=1)
    return mapped


def get_vacation_dday_text(today: date) -> str:
    rows = query_db("SELECT start_date FROM school_vacations ORDER BY start_date")
    upcoming_days: list[int] = []
    for row in rows:
        try:
            start = date.fromisoformat(row["start_date"])
        except ValueError:
            continue
        if start >= today:
            upcoming_days.append((start - today).days)
    if not upcoming_days:
        return ""
    return f"D-{min(upcoming_days)}일"


def business_days_count(start: date, end: date, holiday_dates: set[str]) -> int:
    if end < start:
        return 0
    count = 0
    current = start
    while current <= end:
        iso = current.isoformat()
        if current.weekday() < 5 and iso not in holiday_dates:
            count += 1
        current += timedelta(days=1)
    return count


def parse_grade_class_from_text(text: str) -> tuple[str, str]:
    match = re.search(r"(\d+)\s*[-반]\s*(\d+)", text)
    if not match:
        return "", ""
    return match.group(1), match.group(2)


def parse_homeroom_teacher(ws) -> str:
    for row in ws.iter_rows(min_row=1, max_row=8, min_col=1, max_col=8, values_only=True):
        for value in row:
            if not value:
                continue
            text = str(value).strip()
            match = re.search(r"담임\s*[:：]?\s*([^\s]+)", text)
            if match:
                return match.group(1).strip()
    return ""


def get_or_create_neis_import_student_id() -> int:
    row = query_db("SELECT id FROM students WHERE student_no = ?", ("NEIS_IMPORT",), one=True)
    if row is not None:
        return int(row["id"])

    return execute_db(
        """
        INSERT INTO students(student_no, name, grade, class_no, class_name, homeroom_teacher, phone, guardian_phone, note)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "NEIS_IMPORT",
            "나이스 불러오기",
            "",
            "",
            "",
            "",
            "",
            "",
            "나이스 월간 업로드 양식에서 불러온 상담일지 임시 학생",
        ),
    )


def parse_neis_excel_headers(header_cells: list[Any]) -> dict[str, int]:
    aliases = {
        "대분류": "main_category",
        "중분류": "sub_category",
        "상담구분": "counsel_type",
        "상담일자": "date",
        "상담제목": "summary",
        "상담내용": "detail",
        "상담시간(시)": "hour",
        "상담시간(분)": "minute",
        "상담매체구분": "media_type",
    }
    mapping: dict[str, int] = {}
    for idx, cell in enumerate(header_cells):
        raw = str(cell or "").strip().replace("*", "")
        key = aliases.get(raw)
        if key:
            mapping[key] = idx
    required = {"main_category", "sub_category", "counsel_type", "date", "summary"}
    missing = required - set(mapping.keys())
    if missing:
        raise ValueError("나이스 양식 헤더를 찾지 못했습니다. 내보낸 월간통계 양식을 그대로 사용해 주세요.")
    return mapping


def import_counsel_logs_from_neis_excel(file_stream) -> tuple[int, int]:
    wb = load_workbook(filename=file_stream, data_only=True)
    ws = wb.active
    rows = ws.iter_rows(values_only=True)

    header = next(rows, None)
    if header is None:
        raise ValueError("엑셀 파일이 비어 있습니다.")

    mapping = parse_neis_excel_headers(list(header))
    student_id = get_or_create_neis_import_student_id()

    imported = 0
    skipped = 0

    for row in rows:
        if not row:
            continue

        def val(name: str) -> str:
            idx = mapping.get(name)
            if idx is None or idx >= len(row):
                return ""
            v = row[idx]
            return "" if v is None else str(v).strip()

        main_category = val("main_category") or "상담"
        sub_category = val("sub_category") or "개인상담"
        raw_type = val("counsel_type") or "기타"
        summary = val("summary")
        detail = val("detail") or summary
        date_text = val("date")
        media_type = normalize_media_type(val("media_type") or "면담")

        if not summary or not date_text:
            skipped += 1
            continue

        normalized_date = normalize_neis_date_to_iso(date_text)
        if not normalized_date:
            skipped += 1
            continue

        hour = safe_int(val("hour"))
        minute = safe_int(val("minute"))
        duration_minutes = max(0, hour * 60 + minute) or None

        main_category, sub_category, log_type = normalize_log_classification(main_category, sub_category, raw_type)

        exists = query_db(
            """
            SELECT id FROM counsel_logs
            WHERE student_id = ? AND date = ? AND summary = ? AND COALESCE(detail, '') = ?
              AND COALESCE(main_category, '') = ? AND COALESCE(sub_category, '') = ?
            LIMIT 1
            """,
            (student_id, normalized_date, summary, detail, main_category, sub_category),
            one=True,
        )
        if exists is not None:
            skipped += 1
            continue

        execute_db(
            """
            INSERT INTO counsel_logs(
                student_id, date, type, summary, detail, action_plan,
                main_category, sub_category, media_type,
                counsel_period, duration_minutes, next_date, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                student_id,
                normalized_date,
                log_type,
                summary,
                detail,
                "",
                main_category,
                sub_category,
                media_type,
                None,
                duration_minutes,
                None,
                datetime.now().isoformat(timespec="seconds"),
            ),
        )
        imported += 1

    return imported, skipped


def normalize_neis_date_to_iso(raw: str) -> str | None:
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) != 8:
        return None
    yyyy, mm, dd = digits[:4], digits[4:6], digits[6:8]
    try:
        date(int(yyyy), int(mm), int(dd))
    except ValueError:
        return None
    return f"{yyyy}-{mm}-{dd}"


def safe_int(raw: str) -> int:
    try:
        return max(0, int(float((raw or "0").strip())))
    except (ValueError, TypeError):
        return 0


ACTIVE_STATUS = "재학"
STUDENT_STATUSES = ["재학", "졸업", "전학", "기타"]
ACTIVE_SQL = "(s.status IS NULL OR s.status = '재학')"
PLACEHOLDER_STUDENT_NOS = ("NEIS_IMPORT",)


def school_year_of(iso_date: str) -> int:
    """3월~이듬해 2월을 한 학년도로 봅니다."""
    d = date.fromisoformat(iso_date[:10])
    return d.year if d.month >= 3 else d.year - 1


def current_school_year() -> int:
    return school_year_of(datetime.now().date().isoformat())


ROSTER_NAME_PATTERN = re.compile(r"[가-힣A-Za-z][가-힣A-Za-z\s·.\-]{0,29}")


def parse_roster(file_stream) -> dict[str, Any]:
    """명렬표 엑셀을 읽어 학생 행 목록으로 만듭니다. 시트 이름 '1-3', A열 번호, B열 이름."""
    wb = load_workbook(file_stream, data_only=True)
    parsed: dict[str, Any] = {"rows": [], "skipped": 0, "bad_sheets": []}
    for ws in wb.worksheets:
        grade, class_no = parse_grade_class_from_text(ws.title)
        if not grade or not class_no or not str(grade).isdigit() or not str(class_no).isdigit():
            parsed["bad_sheets"].append(ws.title)
            continue
        grade, class_no = str(int(grade)), str(int(class_no))
        teacher = parse_homeroom_teacher(ws)
        for row in ws.iter_rows(min_row=1, max_col=3, values_only=True):
            if len(row) < 2:
                continue
            raw_no, raw_name = row[0], row[1]
            if raw_no is None or raw_name is None:
                continue
            no_text = str(raw_no).strip()
            if no_text.endswith(".0"):
                no_text = no_text[:-2]
            if not re.fullmatch(r"\d+", no_text):
                continue  # 머리글/빈 줄
            name = re.sub(r"\s+", " ", str(raw_name)).strip()
            if len(name) < 2 or not ROSTER_NAME_PATTERN.fullmatch(name):
                parsed["skipped"] += 1
                continue
            no = int(no_text)
            parsed["rows"].append(
                {
                    "idx": len(parsed["rows"]),
                    "grade": grade,
                    "class_no": class_no,
                    "no": no,
                    "name": name,
                    "teacher": teacher or "",
                    "student_no": f"{grade}{int(class_no):02d}{no:02d}",
                }
            )
    return parsed


def import_students_from_excel(file_stream) -> dict[str, Any]:
    """같은 학년도 안에서 학생 추가/정보 갱신(진급 아님). 학번이 같아도 이름이 다르면 덮어쓰지 않습니다."""
    parsed = parse_roster(file_stream)
    result: dict[str, Any] = {
        "inserted": 0, "updated": 0, "skipped": parsed["skipped"], "conflicts": [], "bad_sheets": parsed["bad_sheets"],
    }
    sy = str(current_school_year())
    for r in parsed["rows"]:
        existing = query_db("SELECT id, name FROM students WHERE student_no = ?", (r["student_no"],), one=True)
        if existing and existing["name"] != r["name"]:
            result["conflicts"].append(f"{r['student_no']}({existing['name']}→{r['name']})")
            result["skipped"] += 1
            continue
        class_name = f"{r['grade']}-{r['class_no']}"
        if existing:
            execute_db(
                """
                UPDATE students SET grade = ?, class_no = ?, class_name = ?,
                    homeroom_teacher = COALESCE(?, homeroom_teacher), school_year = COALESCE(school_year, ?)
                WHERE id = ?
                """,
                (r["grade"], r["class_no"], class_name, r["teacher"] or None, sy, existing["id"]),
            )
            result["updated"] += 1
        else:
            execute_db(
                """
                INSERT INTO students(student_no, name, grade, class_no, class_name, homeroom_teacher, school_year, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, '재학')
                """,
                (r["student_no"], r["name"], r["grade"], r["class_no"], class_name, r["teacher"] or None, sy),
            )
            result["inserted"] += 1
    return result


def plan_promotion(
    rows: list[dict[str, Any]], new_year: int, max_grade: int = 3, overrides: dict[int, str] | None = None
) -> dict[str, Any]:
    """새 학년도 명렬표와 기존 재학생을 이름+학년으로 짝지어 진급 계획을 만듭니다(DB는 바꾸지 않음)."""
    placeholders = ",".join("?" for _ in PLACEHOLDER_STUDENT_NOS)
    active = [
        dict(r)
        for r in query_db(
            f"SELECT s.id, s.student_no, s.name, s.grade, s.class_no, s.school_year FROM students s "
            f"WHERE {ACTIVE_SQL} AND s.student_no NOT IN ({placeholders})",
            PLACEHOLDER_STUDENT_NOS,
        )
    ]
    by_name: dict[str, list[dict[str, Any]]] = {}
    for st in active:
        by_name.setdefault(st["name"], []).append(st)

    used: set[int] = set()
    plan: dict[str, Any] = {
        "matches": [], "new": [], "ambiguous": [], "graduating": [], "missing": [],
        "already_in_year": sum(1 for st in active if st["school_year"] == str(new_year)),
    }
    by_id = {st["id"]: st for st in active}
    pending = []
    for r in rows:
        choice = (overrides or {}).get(r["idx"], "")
        if choice == "new":
            plan["new"].append(r)
        elif choice.isdigit() and int(choice) in by_id and int(choice) not in used:
            used.add(int(choice))
            plan["matches"].append({"row": r, "student": by_id[int(choice)], "kind": "직접 선택"})
        else:
            pending.append(r)
    for tier in ("promote", "same"):
        next_pending = []
        for r in pending:
            g_int = int(r["grade"])
            want_grade = str(g_int - 1) if tier == "promote" else r["grade"]
            cands = [
                c for c in by_name.get(r["name"], [])
                if c["id"] not in used
                and str(c["grade"] or "") == want_grade
                and not (tier == "promote" and c["school_year"] == str(new_year))
            ]
            if len(cands) == 1:
                used.add(cands[0]["id"])
                plan["matches"].append({"row": r, "student": cands[0], "kind": "진급" if tier == "promote" else "유지"})
            elif len(cands) > 1:
                plan["ambiguous"].append({"row": r, "candidates": cands})
            else:
                next_pending.append(r)
        pending = next_pending
    plan["new"].extend(pending)
    ambiguous_ids = {c["id"] for a in plan["ambiguous"] for c in a["candidates"]} - used
    for st in active:
        if st["id"] in used or st["id"] in ambiguous_ids or st["school_year"] == str(new_year):
            continue
        if str(st["grade"] or "") == str(max_grade):
            plan["graduating"].append(st)
        else:
            plan["missing"].append(st)
    return plan


def archived_student_no(student_no: str, year: str) -> str:
    base = f"{year}-{student_no}"
    candidate = base
    n = 2
    while query_db("SELECT 1 FROM students WHERE student_no = ?", (candidate,), one=True):
        candidate = f"{base}-{n}"
        n += 1
    return candidate


def apply_promotion(rows: list[dict[str, Any]], new_year: int, overrides: dict[int, str] | None = None) -> dict[str, Any]:
    plan = plan_promotion(rows, new_year, overrides=overrides)
    prev_year = str(new_year - 1)
    new_numbers = {m["row"]["student_no"] for m in plan["matches"]} | {r["student_no"] for r in plan["new"]}

    # 1) 짝지어진 학생의 학번을 잠시 비켜 둡니다(학번 맞바꾸기 중 UNIQUE 충돌 방지)
    for m in plan["matches"]:
        execute_db("UPDATE students SET student_no = ? WHERE id = ?", (f"__tmp_{m['student']['id']}", m["student"]["id"]))
    # 2) 졸업 처리: 학번 앞에 학년도를 붙여 보관(예: 2025-30105)
    for st in plan["graduating"]:
        execute_db(
            "UPDATE students SET status = '졸업', student_no = ? WHERE id = ?",
            (archived_student_no(st["student_no"], st["school_year"] or prev_year), st["id"]),
        )
    # 3) 새 학번을 이미 쓰고 있는 다른 학생은 학번을 보관용으로 바꿉니다
    for no in new_numbers:
        holder = query_db("SELECT id, student_no, school_year FROM students WHERE student_no = ?", (no,), one=True)
        if holder:
            execute_db(
                "UPDATE students SET student_no = ? WHERE id = ?",
                (archived_student_no(holder["student_no"], holder["school_year"] or prev_year), holder["id"]),
            )
    # 4) 진급/유지 학생 갱신
    for m in plan["matches"]:
        r = m["row"]
        execute_db(
            """
            UPDATE students SET student_no = ?, grade = ?, class_no = ?, class_name = ?,
                homeroom_teacher = ?, school_year = ?, status = '재학'
            WHERE id = ?
            """,
            (r["student_no"], r["grade"], r["class_no"], f"{r['grade']}-{r['class_no']}", r["teacher"] or None,
             str(new_year), m["student"]["id"]),
        )
    # 5) 신입/전입생 등록
    for r in plan["new"]:
        execute_db(
            """
            INSERT INTO students(student_no, name, grade, class_no, class_name, homeroom_teacher, school_year, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, '재학')
            """,
            (r["student_no"], r["name"], r["grade"], r["class_no"], f"{r['grade']}-{r['class_no']}", r["teacher"] or None,
             str(new_year)),
        )
    return plan


def get_grade_class_filters(student_rows) -> tuple[list[str], dict[str, list[str]]]:
    grades = sorted({(row["grade"] or "").strip() for row in student_rows if row["grade"]})
    mapping: dict[str, set[str]] = {g: set() for g in grades}
    for row in student_rows:
        grade = (row["grade"] or "").strip()
        class_no = (row["class_no"] or "").strip()
        if grade and class_no:
            mapping.setdefault(grade, set()).add(class_no)
    class_map = {k: sorted(v, key=lambda x: int(x) if x.isdigit() else x) for k, v in mapping.items()}
    return grades, class_map



def seed_default_counsel_types(conn: sqlite3.Connection) -> None:
    defaults = [
        "학업",
        "진로",
        "성격",
        "성",
        "대인관계",
        "가정 및 가족관계",
        "일탈 및 비행",
        "학교폭력 가해",
        "학교폭력 피해",
        "자해 및 자살",
        "정신건강",
        "컴퓨터 및 스마트폰 과사용",
        "정보제공",
        "기타",
    ]
    legacy_only = {"진로", "학업", "정서", "생활지도", "기타"}

    existing_rows = conn.execute("SELECT id, name FROM counsel_types ORDER BY sort_order, id").fetchall()
    existing_names = [row[1] for row in existing_rows]

    if not existing_rows:
        for idx, name in enumerate(defaults, start=1):
            conn.execute("INSERT INTO counsel_types(name, sort_order) VALUES(?, ?)", (name, idx))
        return

    # 테이블이 사실상 예전 기본유형만 있다면 전체를 새 기본유형으로 교체
    if set(existing_names).issubset(legacy_only):
        conn.execute("DELETE FROM counsel_types")
        for idx, name in enumerate(defaults, start=1):
            conn.execute("INSERT INTO counsel_types(name, sort_order) VALUES(?, ?)", (name, idx))
        return

    # 새 기본유형은 항상 존재/정렬되도록 보장(사용자 정의 유형은 유지)
    for idx, name in enumerate(defaults, start=1):
        row = conn.execute("SELECT id FROM counsel_types WHERE name = ?", (name,)).fetchone()
        if row:
            conn.execute("UPDATE counsel_types SET sort_order = ? WHERE id = ?", (idx, row[0]))
        else:
            conn.execute("INSERT INTO counsel_types(name, sort_order) VALUES(?, ?)", (name, idx))

    # 예전 기본유형 중 현재 기본목록에 없는 값은 미사용일 때만 정리
    for legacy_name in ["정서", "생활지도"]:
        used = conn.execute("SELECT COUNT(*) FROM counsel_logs WHERE type = ?", (legacy_name,)).fetchone()[0]
        if used == 0:
            conn.execute("DELETE FROM counsel_types WHERE name = ?", (legacy_name,))


def get_counsel_types() -> list[sqlite3.Row]:
    return query_db("SELECT id, name, sort_order FROM counsel_types ORDER BY sort_order, id")


def get_next_counsel_type_order() -> int:
    row = query_db("SELECT COALESCE(MAX(sort_order), 0) + 1 AS next_order FROM counsel_types", one=True)
    return row["next_order"] if row else 1


BACKUP_ENCRYPTION_MAGIC = b"CLOGENC1"


def list_backup_files() -> list[Path]:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    return sorted(BACKUP_DIR.glob("counsel_backup_*"), reverse=True)


def prune_old_backups() -> None:
    # 복원 직전 백업은 되돌리기용이라 일반 백업 개수와 따로 셉니다(최근 5개 보관).
    backups = [p for p in list_backup_files() if not p.name.endswith(".part")]
    regular = [p for p in backups if "_pre_restore" not in p.name]
    pre_restore = [p for p in backups if "_pre_restore" in p.name]
    for old_file in regular[MAX_BACKUP_FILES:] + pre_restore[5:]:
        old_file.unlink(missing_ok=True)


def get_backup_passphrase() -> str:
    env_passphrase = os.environ.get("COUNSELOG_BACKUP_PASSPHRASE", "").strip()
    if env_passphrase:
        return env_passphrase
    if has_app_context():
        return get_app_setting("backup_passphrase", "").strip()

    if DB_PATH.exists():
        try:
            conn = sqlite3.connect(DB_PATH)
            row = conn.execute("SELECT value FROM app_settings WHERE key = 'backup_passphrase'").fetchone()
            conn.close()
            if row and row[0]:
                return str(row[0]).strip()
        except sqlite3.Error:
            return ""
    return ""


def derive_backup_keys(passphrase: str, salt: bytes) -> tuple[bytes, bytes]:
    key_material = hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, 200_000, dklen=64)
    return key_material[:32], key_material[32:]


def xor_stream(data: bytes, key: bytes, nonce: bytes) -> bytes:
    out = bytearray(len(data))
    offset = 0
    counter = 0
    while offset < len(data):
        counter_bytes = struct.pack(">I", counter)
        block = hashlib.sha256(key + nonce + counter_bytes).digest()
        for b in block:
            if offset >= len(data):
                break
            out[offset] = data[offset] ^ b
            offset += 1
        counter += 1
    return bytes(out)


def encrypt_backup_bytes(raw_zip: bytes, passphrase: str) -> bytes:
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(16)
    enc_key, mac_key = derive_backup_keys(passphrase, salt)
    ciphertext = xor_stream(raw_zip, enc_key, nonce)
    mac = hmac.new(mac_key, BACKUP_ENCRYPTION_MAGIC + salt + nonce + ciphertext, hashlib.sha256).digest()
    return BACKUP_ENCRYPTION_MAGIC + salt + nonce + ciphertext + mac


def decrypt_backup_bytes(enc_blob: bytes, passphrase: str) -> bytes:
    if not enc_blob.startswith(BACKUP_ENCRYPTION_MAGIC):
        return enc_blob

    min_len = len(BACKUP_ENCRYPTION_MAGIC) + 16 + 16 + 32
    if len(enc_blob) < min_len:
        raise ValueError("암호화된 백업 파일 형식이 올바르지 않습니다.")

    base = len(BACKUP_ENCRYPTION_MAGIC)
    salt = enc_blob[base : base + 16]
    nonce = enc_blob[base + 16 : base + 32]
    mac = enc_blob[-32:]
    ciphertext = enc_blob[base + 32 : -32]

    enc_key, mac_key = derive_backup_keys(passphrase, salt)
    expected_mac = hmac.new(mac_key, BACKUP_ENCRYPTION_MAGIC + salt + nonce + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(mac, expected_mac):
        raise ValueError("백업 암호가 다르거나 파일이 손상되었습니다.")

    return xor_stream(ciphertext, enc_key, nonce)


def snapshot_database(target_path: Path) -> None:
    """실행 중인 DB를 SQLite 백업 API로 일관되게 복사합니다(파일 복사는 쓰는 도중이면 깨질 수 있음)."""
    source = sqlite3.connect(DB_PATH)
    try:
        dest = sqlite3.connect(target_path)
        try:
            source.backup(dest)
        finally:
            dest.close()
    finally:
        source.close()


def verify_database_file(db_file: Path) -> None:
    try:
        conn = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
        try:
            result = conn.execute("PRAGMA integrity_check").fetchone()
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            conn.close()
    except sqlite3.DatabaseError as exc:
        raise ValueError("백업 안의 DB 파일을 열 수 없습니다. 손상되었거나 카운슬로그 백업이 아닙니다.") from exc
    if not result or result[0] != "ok":
        raise ValueError("백업 안의 DB 파일이 손상되어 복원하지 않았습니다.")
    if not {"students", "counsel_logs"} <= tables:
        raise ValueError("카운슬로그 백업 파일이 아닙니다(학생·상담 기록 표가 없음).")


def create_backup_archive(trigger: str = "auto") -> str:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_name = f"counsel_backup_{timestamp}_{trigger}.zip"

    buffer = BytesIO()
    with tempfile.TemporaryDirectory(prefix="counsel_backup_") as tmp_dir_text:
        snapshot_path = Path(tmp_dir_text) / "counsel.db"
        if DB_PATH.exists():
            snapshot_database(snapshot_path)
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as zip_file:
            if snapshot_path.exists():
                zip_file.write(snapshot_path, arcname="counsel.db")
            if UPLOAD_DIR.exists():
                for file_path in UPLOAD_DIR.rglob("*"):
                    if file_path.is_file():
                        arcname = Path("uploads") / file_path.relative_to(UPLOAD_DIR)
                        zip_file.write(file_path, arcname=arcname.as_posix())

    payload = buffer.getvalue()
    passphrase = get_backup_passphrase()
    if passphrase:
        # 평문 zip을 디스크에 한 번도 쓰지 않고 바로 암호화본만 저장합니다.
        payload = encrypt_backup_bytes(payload, passphrase)
        backup_name += ".enc"

    backup_path = BACKUP_DIR / backup_name
    tmp_path = backup_path.with_name(backup_path.name + ".part")
    tmp_path.write_bytes(payload)
    os.replace(tmp_path, backup_path)

    prune_old_backups()
    return backup_name


def restore_backup_archive(uploaded_file, backup_passphrase: str = "") -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="counsel_restore_") as tmp_dir_text:
        tmp_dir = Path(tmp_dir_text)
        raw_path = tmp_dir / "backup_input"
        uploaded_file.save(raw_path)

        raw_bytes = raw_path.read_bytes()
        if raw_bytes.startswith(BACKUP_ENCRYPTION_MAGIC):
            passphrase = (backup_passphrase or "").strip() or get_backup_passphrase()
            if not passphrase:
                raise ValueError("암호화 백업을 복원하려면 백업 암호를 입력해 주세요.")
            zip_bytes = decrypt_backup_bytes(raw_bytes, passphrase)
        else:
            zip_bytes = raw_bytes

        zip_path = tmp_dir / "backup.zip"
        zip_path.write_bytes(zip_bytes)
        extract_dir = tmp_dir / "extracted"

        try:
            zip_file = zipfile.ZipFile(zip_path, "r")
        except zipfile.BadZipFile as exc:
            raise ValueError("백업 파일이 zip 형식이 아니거나 손상되었습니다.") from exc
        with zip_file:
            names = [name for name in zip_file.namelist() if not name.endswith("/")]
            for name in names:
                path = Path(name)
                if path.is_absolute() or ".." in path.parts or ":" in name:
                    raise ValueError("백업 파일 경로가 올바르지 않습니다.")

            db_candidates = [name for name in names if Path(name).name == "counsel.db"]
            if not db_candidates:
                raise ValueError("백업 파일에 counsel.db가 없습니다.")

            zip_file.extractall(extract_dir)

        restored_db = next((extract_dir / rel for rel in db_candidates if (extract_dir / rel).exists()), None)
        if restored_db is None:
            raise ValueError("백업 파일에서 DB를 찾지 못했습니다.")
        verify_database_file(restored_db)

        # 파일을 덮어쓰지 않고 백업 API로 현재 DB에 그대로 옮겨 씁니다(열린 연결·WAL과 충돌하지 않음).
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        source = sqlite3.connect(restored_db)
        try:
            dest = sqlite3.connect(DB_PATH)
            try:
                source.backup(dest)
            finally:
                dest.close()
        finally:
            source.close()

        upload_candidates = [
            extract_dir / "uploads",
            extract_dir / "data" / "uploads",
        ]
        restored_uploads = next((cand for cand in upload_candidates if cand.exists() and cand.is_dir()), None)
        if restored_uploads is not None:
            staged = UPLOAD_DIR.with_name(UPLOAD_DIR.name + ".restoring")
            old = UPLOAD_DIR.with_name(UPLOAD_DIR.name + ".old")
            shutil.rmtree(staged, ignore_errors=True)
            shutil.rmtree(old, ignore_errors=True)
            shutil.copytree(restored_uploads, staged)
            if UPLOAD_DIR.exists():
                os.replace(UPLOAD_DIR, old)
            os.replace(staged, UPLOAD_DIR)
            shutil.rmtree(old, ignore_errors=True)


def ensure_daily_auto_backup() -> str | None:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )
    today = datetime.now().date().isoformat()
    row = conn.execute("SELECT value FROM app_settings WHERE key = 'last_auto_backup_date'").fetchone()
    if row and row["value"] == today:
        conn.close()
        return None

    backup_name = create_backup_archive(trigger="auto")
    conn.execute(
        """
        INSERT INTO app_settings(key, value)
        VALUES ('last_auto_backup_date', ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """,
        (today,),
    )
    conn.commit()
    conn.close()
    return backup_name


def anonymize_text_for_ai(
    text: str,
    target_names: list[str] | None = None,
    other_names: list[str] | None = None,
    teacher_names: list[str] | None = None,
) -> str:
    """AI로 보내기 전에 이름·연락처·번호를 가립니다. 이름은 DB에 등록된 실제 학생/교사 이름으로 찾습니다."""
    masked = text or ""
    masked = re.sub(r"\b\d{6}\s*-\s*[1-4]\d{6}\b", "[주민번호]", masked)
    masked = re.sub(r"\d{2,3}[-.\s]?\d{3,4}[-.\s]?\d{4}", "[연락처]", masked)
    masked = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "[이메일]", masked)
    masked = re.sub(r"\b\d{4,}\b", "[숫자정보]", masked)
    for names, label in ((target_names, "[학생]"), (other_names, "[다른학생]"), (teacher_names, "[교사]")):
        for name in sorted({n for n in (names or []) if n and len(n) >= 2}, key=len, reverse=True):
            masked = masked.replace(name, label)
    # 등록되지 않은 이름이라도 '○○ 학생/군/양/어머니' 같은 호칭 앞은 가립니다.
    masked = re.sub(r"[가-힣]{2,4}(?=\s?(학생|군|양|님|어머니|아버지|선생님|부모))", "[이름]", masked)
    return masked


def name_variants(full_name: str) -> list[str]:
    name = (full_name or "").strip()
    variants = [name] if name else []
    # 한국식 이름이면 성을 뺀 이름도 가립니다(예: 홍길동 → 길동)
    if re.fullmatch(r"[가-힣]{3,4}", name):
        variants.append(name[1:])
    return variants


def collect_ai_mask_names(student_id: int, student_name: str) -> tuple[list[str], list[str], list[str]]:
    targets = name_variants(student_name)
    others = [
        variant
        for r in query_db("SELECT name FROM students WHERE id != ?", (student_id,))
        if r["name"]
        for variant in name_variants(r["name"])
        if variant not in targets
    ]
    teachers = [
        r["homeroom_teacher"]
        for r in query_db("SELECT DISTINCT homeroom_teacher FROM students WHERE homeroom_teacher IS NOT NULL AND homeroom_teacher != ''")
    ]
    return targets, others, teachers


def build_case_context_from_logs(
    student_label: str,
    log_rows: list[sqlite3.Row],
    target_names: list[str] | None = None,
    other_names: list[str] | None = None,
    teacher_names: list[str] | None = None,
) -> str:
    def m(value: str | None) -> str:
        return anonymize_text_for_ai(value or "", target_names, other_names, teacher_names)

    lines = [f"[학생정보] {m(student_label)}", "[누적 상담일지]"]
    for idx, row in enumerate(log_rows, start=1):
        lines.append(
            '\n'.join(
                [
                    f"- 기록 {idx}",
                    f"  일자: {row['date']}",
                    f"  유형: {row['type']}",
                    f"  요약: {m(row['summary'])}",
                    f"  상세: {m(row['detail'])}",
                    f"  조치/계획: {m(row['action_plan'])}",
                    f"  다음상담일: {row['next_date'] or '-'}",
                ]
            )
        )
    return '\n'.join(lines)


def request_openai_api_health(api_key: str) -> None:
    req = url_request.Request(
        "https://api.openai.com/v1/models",
        method="GET",
        headers={"Authorization": f"Bearer {api_key}"},
    )
    try:
        with url_request.urlopen(req, timeout=20):
            return
    except url_error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"OpenAI API 키 검증 실패: {detail}") from exc
    except url_error.URLError as exc:
        raise RuntimeError("OpenAI API 연결 실패: 네트워크를 확인하세요.") from exc



def sort_types_by_use(types: list[Any], days: int = 365) -> list[Any]:
    """자주 쓴 상담 유형이 앞에 오도록 정렬한다(같으면 원래 순서)."""
    since = (datetime.now().date() - timedelta(days=days)).isoformat()
    counts = {
        row["type"]: row["cnt"]
        for row in query_db("SELECT type, COUNT(*) AS cnt FROM counsel_logs WHERE date >= ? GROUP BY type", (since,))
    }
    order = {t["name"]: i for i, t in enumerate(types)}
    return sorted(types, key=lambda t: (-counts.get(t["name"], 0), order[t["name"]]))


def slot_order(value: str | None, slots: list[str]) -> int:
    value = (value or "").strip()
    return slots.index(value) if value in slots else len(slots)


def get_unscheduled_logs(start: str, end: str) -> list[dict[str, Any]]:
    """일정 없이 바로 쓴 상담일지를 일정과 같은 모양(status='logged')으로 돌려준다.
    일정에서 쓴 기록(schedule_id 있음)은 그 일정이 이미 '기록함'으로 보이므로 뺀다.
    schedule_id가 생기기 전의 옛 기록은, 같은 날 그 학생의 완료 일정 하나당 기록 하나를 그 일정의 기록으로 본다."""
    logs = query_db(
        """
        SELECT l.id AS log_id, l.date AS schedule_date, l.counsel_period AS schedule_time, l.summary AS title,
               l.type, l.schedule_id, s.id AS student_id, s.name AS student_name, s.grade, s.class_no,
               COALESCE(l.class_name_at, s.class_name) AS class_name
        FROM counsel_logs l
        JOIN students s ON s.id = l.student_id
        WHERE l.date BETWEEN ? AND ?
        ORDER BY l.date, l.created_at, l.id
        """,
        (start, end),
    )
    claimed = {row["schedule_id"] for row in logs if row["schedule_id"]}
    unclaimed_done: dict[tuple[int, str], int] = {}
    for row in query_db(
        "SELECT id, student_id, schedule_date FROM counsel_schedules WHERE status = 'done' AND schedule_date BETWEEN ? AND ?",
        (start, end),
    ):
        if row["id"] not in claimed and row["student_id"]:
            key = (row["student_id"], row["schedule_date"])
            unclaimed_done[key] = unclaimed_done.get(key, 0) + 1
    result: list[dict[str, Any]] = []
    for row in logs:
        if row["schedule_id"]:
            continue
        key = (row["student_id"], row["schedule_date"])
        if unclaimed_done.get(key):
            unclaimed_done[key] -= 1
            continue
        result.append({**dict(row), "id": None, "status": "logged", "note": ""})
    result.sort(key=lambda r: (r["schedule_date"], r["schedule_time"] or ""))
    return result


DEFAULT_SCHEDULE_SLOTS = [
    "1교시",
    "2교시",
    "3교시",
    "4교시",
    "5교시",
    "6교시",
    "7교시",
]


def normalize_schedule_slots(raw_text: str) -> list[str]:
    slots: list[str] = []
    for line in (raw_text or "").splitlines():
        value = line.strip()
        if value and value not in slots:
            slots.append(value)
    return slots or DEFAULT_SCHEDULE_SLOTS.copy()


def get_schedule_slots() -> list[str]:
    stored = get_app_setting("schedule_slots", "")
    return normalize_schedule_slots(stored)


def get_lock_timeout_seconds() -> int:
    raw = get_app_setting("screen_lock_timeout_minutes", "30").strip()
    if raw.isdigit():
        minutes = max(1, min(240, int(raw)))
    else:
        minutes = 30
    return minutes * 60


def get_pull_interval_minutes() -> int:
    raw = get_app_setting("google_form_pull_interval_minutes", "10").strip()
    if raw.isdigit():
        return max(1, min(1440, int(raw)))
    return 10


def maybe_run_google_form_pull_auto() -> None:
    if get_app_setting("google_form_pull_auto_sync_enabled", "0") != "1":
        return
    if not get_app_setting("google_form_pull_csv_url", "").strip():
        return

    now = datetime.now()
    interval_minutes = get_pull_interval_minutes()
    last_attempt_raw = get_app_setting("google_form_pull_last_auto_attempt_at", "").strip()
    if last_attempt_raw:
        try:
            last_attempt = datetime.fromisoformat(last_attempt_raw)
            if (now - last_attempt) < timedelta(minutes=interval_minutes):
                return
        except ValueError:
            pass

    set_app_setting("google_form_pull_last_auto_attempt_at", now.isoformat(timespec="seconds"))
    pull_google_form_csv()


def build_external_response_id(payload: dict[str, Any]) -> str:
    ext_id = str(payload.get("response_id") or payload.get("submission_id") or payload.get("id") or "").strip()
    if ext_id:
        return ext_id
    seed_parts = [
        pick_first(payload, ["submitted_at", "timestamp", "created_at", "타임스탬프"]),
        pick_first(payload, ["student_name", "name", "이름", "학생", "학생명"]),
        pick_first(payload, ["student_no", "학번"]),
        pick_first(payload, ["phone", "연락처", "전화번호"]),
        pick_first(payload, ["request_content", "content", "message", "상담내용", "신청내용"]),
    ]
    joined = "|".join((part or "").strip() for part in seed_parts)
    if joined.strip("|"):
        return hashlib.sha256(joined.encode("utf-8")).hexdigest()
    return uuid.uuid4().hex


def upsert_incoming_counsel_request(payload: dict[str, Any], source: str, source_ip: str = "") -> tuple[int, bool]:
    ext_id = build_external_response_id(payload)
    student_name = pick_first(payload, ["student_name", "name", "이름", "학생", "학생명"])
    student_no = pick_first(payload, ["student_no", "학번"])
    grade = pick_first(payload, ["grade", "학년"])
    class_no = pick_first(payload, ["class_no", "반"])
    phone = normalize_phone(pick_first(payload, ["phone", "연락처", "전화번호"]))
    request_title = pick_first(payload, ["request_title", "title", "subject", "상담제목", "신청제목"]) or "상담신청"
    request_content = pick_first(payload, ["request_content", "content", "message", "상담내용", "신청내용", "detail"])
    requested_date = normalize_iso_date(pick_first(payload, ["requested_date", "date", "희망일", "상담희망일"]))
    requested_time = pick_first(payload, ["requested_time", "time", "희망시간", "상담희망시간"])
    submitted_at = normalize_iso_datetime(pick_first(payload, ["submitted_at", "timestamp", "created_at", "타임스탬프"])) or datetime.now().isoformat(timespec="seconds")

    existing = query_db(
        "SELECT id FROM incoming_counsel_requests WHERE external_response_id = ?",
        (ext_id,),
        one=True,
    )

    if existing is not None:
        request_id = int(existing["id"])
        created = False
        execute_db(
            """
            UPDATE incoming_counsel_requests
            SET student_name = ?, student_no = ?, grade = ?, class_no = ?, phone = ?,
                request_title = ?, request_content = ?, requested_date = ?, requested_time = ?,
                payload_json = ?, source_ip = ?, updated_at = ?, status = CASE WHEN status = 'scheduled' THEN status ELSE 'new' END
            WHERE id = ?
            """,
            (
                student_name,
                student_no,
                grade,
                class_no,
                phone,
                request_title,
                request_content,
                requested_date,
                requested_time,
                json.dumps(payload, ensure_ascii=False),
                source_ip,
                datetime.now().isoformat(timespec="seconds"),
                request_id,
            ),
        )
    else:
        created = True
        request_id = execute_db(
            """
            INSERT INTO incoming_counsel_requests(
                external_response_id, source, student_name, student_no, grade, class_no, phone,
                request_title, request_content, requested_date, requested_time,
                payload_json, source_ip, status, submitted_at, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'new', ?, ?, ?)
            """,
            (
                ext_id,
                source,
                student_name,
                student_no,
                grade,
                class_no,
                phone,
                request_title,
                request_content,
                requested_date,
                requested_time,
                json.dumps(payload, ensure_ascii=False),
                source_ip,
                submitted_at,
                datetime.now().isoformat(timespec="seconds"),
                datetime.now().isoformat(timespec="seconds"),
            ),
        )

    existing_notification = query_db(
        """
        SELECT id FROM notifications
        WHERE related_request_id = ? AND type = 'incoming_counsel_request'
        LIMIT 1
        """,
        (request_id,),
        one=True,
    )
    if existing_notification is None:
        message = f"상담신청이 도착했습니다: {(student_name or '신청자 미상')}"
        link_url = url_for("schedule", request_id=request_id)
        execute_db(
            """
            INSERT INTO notifications(type, message, link_url, related_request_id, is_read, created_at)
            VALUES ('incoming_counsel_request', ?, ?, ?, 0, ?)
            """,
            (message, link_url, request_id, datetime.now().isoformat(timespec="seconds")),
        )

    return request_id, created


def pull_google_form_csv() -> dict[str, Any]:
    csv_url = get_app_setting("google_form_pull_csv_url", "").strip()
    if not csv_url:
        return {"ok": False, "error": "CSV URL이 설정되지 않았습니다."}

    if not csv_url.startswith(("http://", "https://")):
        return {"ok": False, "error": "CSV URL은 http:// 또는 https:// 로 시작해야 합니다."}

    try:
        req = url_request.Request(csv_url, headers={"User-Agent": "counselog-google-form-pull"})
        with url_request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8-sig", errors="replace")
    except (url_error.URLError, TimeoutError) as exc:
        return {"ok": False, "error": f"CSV 다운로드 실패: {exc}"}

    rows = list(csv.DictReader(raw.splitlines()))
    if not rows:
        set_app_setting("google_form_pull_last_at", datetime.now().isoformat(timespec="seconds"))
        return {"ok": True, "processed": 0, "inserted": 0}

    processed = 0
    inserted = 0
    for row in rows:
        payload = {k: (v or "").strip() for k, v in row.items() if k}
        _, created = upsert_incoming_counsel_request(payload, source="google_form_pull", source_ip="google-sheets-csv")
        processed += 1
        if created:
            inserted += 1

    set_app_setting("google_form_pull_last_at", datetime.now().isoformat(timespec="seconds"))
    return {"ok": True, "processed": processed, "inserted": inserted}


def pick_first(payload: dict[str, Any], keys: list[str]) -> str:
    normalized_payload: dict[str, Any] = {}
    for raw_key, raw_value in payload.items():
        normalized_key = re.sub(r"\s+", "", str(raw_key or "").strip()).lower()
        if normalized_key:
            normalized_payload[normalized_key] = raw_value

    for key in keys:
        value = payload.get(key)
        if value is None:
            normalized_key = re.sub(r"\s+", "", str(key or "").strip()).lower()
            value = normalized_payload.get(normalized_key)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return ""


def normalize_iso_date(raw: str) -> str:
    text = (raw or "").strip()
    if not text:
        return ""
    for fmt in ["%Y-%m-%d", "%Y/%m/%d", "%Y. %m. %d.", "%Y. %m. %d", "%Y.%m.%d.", "%Y.%m.%d", "%Y-%m-%d %H:%M:%S"]:
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        return ""


def normalize_iso_datetime(raw: str) -> str:
    text = (raw or "").strip()
    if not text:
        return ""
    for fmt in ["%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S.%fZ"]:
        try:
            return datetime.strptime(text, fmt).isoformat(timespec="seconds")
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).isoformat(timespec="seconds")
    except ValueError:
        return ""


def find_student_for_incoming_request(req: sqlite3.Row):
    student_no = (req["student_no"] or "").strip()
    if student_no:
        row = query_db("SELECT id FROM students WHERE student_no = ?", (student_no,), one=True)
        if row is not None:
            return row

    name = (req["student_name"] or "").strip()
    grade = (req["grade"] or "").strip()
    class_no = (req["class_no"] or "").strip()
    if name and grade and class_no:
        row = query_db(
            "SELECT id FROM students WHERE name = ? AND grade = ? AND class_no = ? ORDER BY id LIMIT 1",
            (name, grade, class_no),
            one=True,
        )
        if row is not None:
            return row
    if name:
        row = query_db("SELECT id FROM students WHERE name = ? ORDER BY id LIMIT 1", (name,), one=True)
        if row is not None:
            return row
    return None


def get_unread_notification_count() -> int:
    row = query_db("SELECT COUNT(*) AS count FROM notifications WHERE is_read = 0", one=True)
    return int(row["count"] or 0)


def get_recent_notifications(limit: int = 5):
    return query_db(
        """
        SELECT id, message, link_url, is_read, created_at
        FROM notifications
        WHERE is_read = 0
        ORDER BY id DESC
        LIMIT ?
        """,
        (max(1, int(limit)),),
    )


def get_app_setting(key: str, default: str = "") -> str:
    row = query_db("SELECT value FROM app_settings WHERE key = ?", (key,), one=True)
    if row and row["value"] is not None:
        return str(row["value"])
    return default


def set_app_setting(key: str, value: str) -> None:
    execute_db(
        """
        INSERT INTO app_settings(key, value)
        VALUES (?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """,
        (key, value),
    )


def normalize_phone(raw: str) -> str:
    return re.sub(r"\D", "", raw or "")


def is_security_configured() -> bool:
    return bool(get_app_setting("screen_lock_password_hash", "").strip())


def get_case_concept_theory_guide(theory_value: str) -> str:
    for theory in CASE_CONCEPT_THEORIES:
        if theory["value"] == theory_value:
            return theory["guide"]
    return CASE_CONCEPT_THEORIES[0]["guide"]


AI_PROVIDER_LABELS = {"openai": "OpenAI", "gemini": "Gemini", "claude": "Claude"}

# 설정 화면에서 고를 수 있는 Claude 모델. 첫 항목이 기본값이다.
CLAUDE_MODELS = [
    {"id": "claude-opus-5-5", "label": "Claude Opus 5.5 (기본 · 가장 꼼꼼함)"},
    {"id": "claude-sonnet-5-5", "label": "Claude Sonnet 5.5 (빠르고 저렴함)"},
    {"id": "claude-haiku-5-5", "label": "Claude Haiku 5.5 (가장 빠르고 저렴함)"},
]
CLAUDE_MODEL_IDS = {m["id"] for m in CLAUDE_MODELS}
# 안전 분류기가 요청을 거절하면 서버가 다른 모델로 다시 시도하게 한다(Haiku는 지원하지 않음).
CLAUDE_FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5"}


def get_ai_provider() -> str:
    provider = get_app_setting("ai_provider", "openai").strip().lower()
    return provider if provider in AI_PROVIDER_LABELS else "openai"


def get_configured_ai_api_key(provider: str) -> str:
    if provider == "claude":
        return get_configured_claude_api_key()
    if provider == "gemini":
        return get_configured_gemini_api_key()
    return get_configured_openai_api_key()


def get_configured_claude_api_key() -> str:
    row = query_db("SELECT value FROM app_settings WHERE key = ?", ("claude_api_key",), one=True)
    if row and row["value"].strip():
        return row["value"].strip()
    return os.environ.get("ANTHROPIC_API_KEY", "").strip()


def get_claude_model() -> str:
    stored = get_app_setting("claude_model", "").strip()
    if stored in CLAUDE_MODEL_IDS:
        return stored
    env_model = os.environ.get("CLAUDE_MODEL", "").strip()
    return env_model or CLAUDE_MODELS[0]["id"]


def claude_sdk_available() -> bool:
    import importlib.util
    return importlib.util.find_spec("anthropic") is not None


def _claude_client(api_key: str):
    try:
        import anthropic
    except ImportError as exc:
        raise RuntimeError(
            "Claude를 쓰려면 anthropic 패키지가 필요합니다. 프로그램을 다시 실행하면 자동 설치되고, "
            "직접 설치하려면 'pip install -r requirements.txt'를 실행하세요."
        ) from exc
    return anthropic, anthropic.Anthropic(api_key=api_key, timeout=180.0, max_retries=2)


def _claude_error_message(anthropic: Any, exc: Exception) -> str:
    if isinstance(exc, anthropic.AuthenticationError):
        return "Claude API 키가 올바르지 않습니다. 키를 다시 확인하세요."
    if isinstance(exc, anthropic.PermissionDeniedError):
        return "이 API 키로는 선택한 Claude 모델을 쓸 권한이 없습니다."
    if isinstance(exc, anthropic.NotFoundError):
        return "선택한 Claude 모델을 찾을 수 없습니다. AI 설정에서 다른 모델을 골라 보세요."
    if isinstance(exc, anthropic.RateLimitError):
        return "Claude 사용량 한도에 걸렸습니다. 잠시 뒤 다시 시도하세요."
    if isinstance(exc, anthropic.APIStatusError):
        return f"Claude API 오류({exc.status_code}): {exc.message}"
    if isinstance(exc, anthropic.APIConnectionError):
        return "Claude API 연결에 실패했습니다. 네트워크를 확인하세요."
    return f"Claude API 오류: {exc}"


def request_claude_api_health(api_key: str) -> str:
    anthropic, client = _claude_client(api_key)
    model = get_claude_model()
    try:
        info = client.models.retrieve(model)
    except anthropic.APIError as exc:
        raise RuntimeError(_claude_error_message(anthropic, exc)) from exc
    return getattr(info, "display_name", None) or model


def request_claude_case_conceptualization(api_key: str, system_prompt: str, user_prompt: str) -> str:
    anthropic, client = _claude_client(api_key)
    model = get_claude_model()
    params: dict[str, Any] = {
        "model": model,
        "max_tokens": 16000,
        "system": system_prompt,
        "messages": [{"role": "user", "content": user_prompt}],
        "output_config": {"effort": "medium"},
    }
    try:
        if model in CLAUDE_FALLBACK_MODELS:
            response = client.beta.messages.create(
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                **params,
            )
        else:
            response = client.messages.create(**params)
    except anthropic.APIError as exc:
        raise RuntimeError(_claude_error_message(anthropic, exc)) from exc

    if response.stop_reason == "refusal":
        raise RuntimeError("Claude가 이 요청에 대한 답변을 거절했습니다. 기록 내용을 조정해 다시 시도하세요.")
    text = "".join(block.text for block in response.content if block.type == "text").strip()
    if not text:
        raise RuntimeError("Claude 응답에서 텍스트를 찾지 못했습니다.")
    if response.stop_reason == "max_tokens":
        text += "\n\n(응답이 길어 중간에 끊겼습니다.)"
    return text


def get_configured_gemini_api_key() -> str:
    row = query_db("SELECT value FROM app_settings WHERE key = ?", ("gemini_api_key",), one=True)
    if row and row["value"].strip():
        return row["value"].strip()
    return os.environ.get("GEMINI_API_KEY", "").strip()


def get_configured_openai_api_key() -> str:
    row = query_db("SELECT value FROM app_settings WHERE key = ?", ("openai_api_key",), one=True)
    if row and row["value"].strip():
        return row["value"].strip()
    return os.environ.get("OPENAI_API_KEY", "").strip()

def request_openai_case_conceptualization(api_key: str, system_prompt: str, user_prompt: str) -> str:
    model = os.environ.get("OPENAI_MODEL", "gpt-4.1-mini")
    body = {
        "model": model,
        "temperature": 0.4,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    data = json.dumps(body).encode("utf-8")
    req = url_request.Request(
        "https://api.openai.com/v1/chat/completions",
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
    )
    try:
        with url_request.urlopen(req, timeout=30) as response:
            raw = response.read().decode("utf-8")
            parsed = json.loads(raw)
            return parsed["choices"][0]["message"]["content"].strip()
    except url_error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"OpenAI API 오류: {detail}") from exc
    except url_error.URLError as exc:
        raise RuntimeError("OpenAI API 연결에 실패했습니다. 네트워크를 확인하세요.") from exc


def request_gemini_api_health(api_key: str) -> None:
    req = url_request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}",
        method="GET",
    )
    try:
        with url_request.urlopen(req, timeout=20):
            return
    except url_error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"Gemini API 키 검증 실패: {detail}") from exc
    except url_error.URLError as exc:
        raise RuntimeError("Gemini API 연결 실패: 네트워크를 확인하세요.") from exc


def request_gemini_case_conceptualization(api_key: str, system_prompt: str, user_prompt: str) -> str:
    configured_model = os.environ.get("GEMINI_MODEL", "").strip()
    candidate_models: list[str] = []
    if configured_model:
        candidate_models.append(configured_model)
    candidate_models.extend([
        "gemini-2.0-flash",
        "gemini-1.5-flash-latest",
        "gemini-1.5-pro-latest",
    ])

    seen: set[str] = set()
    deduped_models: list[str] = []
    for model in candidate_models:
        if model and model not in seen:
            seen.add(model)
            deduped_models.append(model)

    body = {
        "contents": [
            {"role": "user", "parts": [{"text": system_prompt + "\n\n" + user_prompt}]}
        ],
        "generationConfig": {
            "temperature": 0.4,
        },
    }
    data = json.dumps(body).encode("utf-8")

    last_error_detail = ""
    for model in deduped_models:
        req = url_request.Request(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}",
            data=data,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with url_request.urlopen(req, timeout=30) as response:
                raw = response.read().decode("utf-8")
                parsed = json.loads(raw)
                candidates = parsed.get("candidates") or []
                if not candidates:
                    raise RuntimeError("Gemini 응답에 생성 결과가 없습니다.")
                parts = (candidates[0].get("content") or {}).get("parts") or []
                text = "".join(str(p.get("text", "")) for p in parts).strip()
                if not text:
                    raise RuntimeError("Gemini 응답 텍스트를 파싱하지 못했습니다.")
                return text
        except url_error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="ignore")
            last_error_detail = detail
            lowered = detail.lower()
            if exc.code == 404 or "not_found" in lowered or "not found for api version" in lowered:
                continue
            raise RuntimeError(f"Gemini API 오류: {detail}") from exc
        except url_error.URLError as exc:
            raise RuntimeError("Gemini API 연결에 실패했습니다. 네트워크를 확인하세요.") from exc

    hint = "GEMINI_MODEL 환경변수에 사용 가능한 모델명을 지정해 보세요. (예: gemini-2.0-flash)"
    raise RuntimeError(f"Gemini API 오류: 사용 가능한 모델을 찾지 못했습니다. {hint} 상세: {last_error_detail}")


def query_db(query: str, params: tuple[Any, ...] = (), one: bool = False):
    cur = g.db.execute(query, params)
    rows = cur.fetchall()
    cur.close()
    return (rows[0] if rows else None) if one else rows


def execute_db(query: str, params: tuple[Any, ...] = ()) -> int:
    cur = g.db.execute(query, params)
    g.db.commit()
    row_id = cur.lastrowid
    cur.close()
    return row_id


def log_form_errors(student_id: str, log_date: str, log_type: str, summary: str, duration_raw: str) -> dict[str, str]:
    """상담일지 폼에서 빠지거나 잘못된 칸을 {칸 이름: 문장}으로 돌려줍니다(칸 옆 오류 표시용)."""
    errors: dict[str, str] = {}
    if not student_id:
        errors["student_id"] = "학생을 골라 주세요."
    if not log_date:
        errors["date"] = "상담일을 입력해 주세요."
    if not log_type:
        errors["type"] = "상담구분을 골라 주세요."
    if not summary:
        errors["summary"] = "상담제목을 입력해 주세요."
    if duration_raw:
        try:
            if int(duration_raw) <= 0:
                raise ValueError
        except ValueError:
            errors["duration_minutes"] = "소요시간은 1 이상의 숫자(분)로 입력해 주세요."
    return errors


def clean_display_filename(filename: str) -> str:
    """한글 파일명은 살리고 경로 구분자·제어문자만 없앱니다(저장은 무작위 이름으로 따로 함)."""
    name = (filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r"[\x00-\x1f\x7f<>:\"|?*]", "", name).strip().strip(".")
    return name[:150] or "첨부파일"


def allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


app = create_app()

if __name__ == "__main__":
    init_db()
    auto_backup = ensure_daily_auto_backup()
    if auto_backup:
        print(f"[INFO] 자동 백업 생성: {auto_backup}")

    open_browser_enabled = os.environ.get("COUNSELOG_OPEN_BROWSER", "1").strip().lower() not in {"0", "false", "no"}
    start_url = get_launch_url()
    if open_browser_enabled:
        threading.Timer(1.2, lambda: webbrowser.open(start_url)).start()

    is_frozen = bool(getattr(sys, "frozen", False))
    # 디버거가 켜진 채 0.0.0.0으로 열리면 같은 망의 누구나 서버에서 코드를 실행할 수 있어 기본값은 꺼둡니다.
    debug_mode = os.environ.get("FLASK_DEBUG", "0").strip() == "1"
    app.run(host=get_server_host(), port=get_server_port(), debug=debug_mode, use_reloader=(debug_mode and not is_frozen))
