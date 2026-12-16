from __future__ import annotations

import json
import os
import re
from collections import Counter
import secrets
import shutil
import socket
import sqlite3
import sys
import threading
import uuid
import webbrowser
import zipfile
from calendar import Calendar, monthrange
from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib import error as url_error
from urllib import request as url_request

from flask import (
    Flask,
    abort,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    send_from_directory,
    session,
    url_for,
)
from openpyxl import Workbook, load_workbook
from werkzeug.security import check_password_hash, generate_password_hash

try:  # 백업 암호화(AES zip). 설치되지 않았으면 암호 없이 백업한다.
    import pyzipper
except ImportError:  # pragma: no cover - 설치 환경에 따라 다름
    pyzipper = None

BASE_DIR = Path(__file__).resolve().parent
ALLOWED_EXTENSIONS = {"pdf", "png", "jpg", "jpeg", "doc", "docx", "hwp", "hwpx", "txt", "xlsx", "xls"}

PROJECT_ROOT = BASE_DIR
TEMPLATE_DIR = PROJECT_ROOT / "templates"
STATIC_DIR = PROJECT_ROOT / "static"
# COUNSEL_DATA_DIR 환경변수로 데이터 폴더를 바꿀 수 있습니다(테스트, 다른 드라이브 보관 등).
DATA_DIR = Path(os.environ.get("COUNSEL_DATA_DIR", str(PROJECT_ROOT / "data"))).resolve()
DB_PATH = DATA_DIR / "counsel.db"
UPLOAD_DIR = DATA_DIR / "uploads"
BACKUP_DIR = DATA_DIR / "backups"
SECRET_KEY_PATH = DATA_DIR / ".secret_key"
PROMO_DIR = DATA_DIR / "tmp"
BACKUP_PASSWORD_PATH = DATA_DIR / ".backup_password"
MAX_BACKUP_FILES = 20

DEFAULT_HOST = os.environ.get("COUNSEL_HOST", "127.0.0.1")
DEFAULT_PORT = int(os.environ.get("COUNSEL_PORT", "5000"))

SCHEDULE_STATUS_LABELS = {"planned": "예정", "done": "완료", "canceled": "취소"}
MAIN_CATEGORIES = ["상담", "검사", "자문"]
SUB_CATEGORIES = ["개인상담", "학부모상담", "집단상담"]
MEDIA_TYPES = ["면담", "전화", "사이버"]
PERIOD_SUGGESTIONS = ["1교시", "2교시", "3교시", "4교시", "5교시", "6교시", "7교시", "아침시간", "점심시간", "방과후"]
DEFAULT_LOG_DEFAULTS = {
    "main_category": "상담",
    "sub_category": "개인상담",
    "media_type": "면담",
    "duration_minutes": "",
}
WEEKDAYS_KO = ["월", "화", "수", "목", "금", "토", "일"]

# 로그인 없이 접근 가능한 엔드포인트
PUBLIC_ENDPOINTS = {"login", "static"}


def validate_project_layout() -> None:
    required_files = [
        PROJECT_ROOT / "app.py",
        TEMPLATE_DIR / "index.html",
        TEMPLATE_DIR / "base.html",
        STATIC_DIR / "style.css",
    ]
    missing = [str(path) for path in required_files if not path.exists()]
    if missing:
        raise FileNotFoundError(
            "프로젝트 폴더 구조를 찾을 수 없습니다. app.py와 templates/static 파일이 같은 프로젝트 루트에 있어야 합니다. "
            f"누락 파일: {missing}"
        )


def load_or_create_secret_key() -> str:
    env_key = os.environ.get("SECRET_KEY", "").strip()
    if env_key:
        return env_key
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if SECRET_KEY_PATH.exists():
        key = SECRET_KEY_PATH.read_text(encoding="utf-8").strip()
        if key:
            return key
    key = secrets.token_hex(32)
    SECRET_KEY_PATH.write_text(key, encoding="utf-8")
    return key


def today() -> date:
    return datetime.now().date()


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def korean_date(value: str | date | None, with_weekday: bool = True) -> str:
    if not value:
        return ""
    try:
        d = value if isinstance(value, date) else date.fromisoformat(str(value)[:10])
    except ValueError:
        return str(value)
    text = f"{d.month}월 {d.day}일"
    if d.year != today().year:
        text = f"{d.year}년 {text}"
    if with_weekday:
        text += f" ({WEEKDAYS_KO[d.weekday()]})"
    return text


def relative_day(value: str | None) -> str:
    if not value:
        return ""
    try:
        d = date.fromisoformat(str(value)[:10])
    except ValueError:
        return ""
    diff = (d - today()).days
    if diff == 0:
        return "오늘"
    if diff == 1:
        return "내일"
    if diff == -1:
        return "어제"
    if diff > 0:
        return f"{diff}일 후"
    return f"{-diff}일 전"


def school_year_of(date_text: str) -> int:
    """한국 학교 학년도: 3월~다음해 2월."""
    d = date.fromisoformat(date_text[:10])
    return d.year if d.month >= 3 else d.year - 1


def current_school_year() -> int:
    return school_year_of(today().isoformat())


ACTIVE_STATUS = "재학"
STUDENT_STATUSES = ["재학", "졸업", "전학", "기타"]
ACTIVE_SQL = "(s.status IS NULL OR s.status = '재학')"


def safe_next_url(default: str) -> str:
    target = request.values.get("next", "").strip()
    if target.startswith("/") and not target.startswith("//"):
        return target
    return default


def parse_iso_date(value: str) -> str | None:
    value = (value or "").strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return None


def create_app() -> Flask:
    validate_project_layout()

    app = Flask(
        __name__,
        template_folder=str(TEMPLATE_DIR),
        static_folder=str(STATIC_DIR),
    )
    app.secret_key = load_or_create_secret_key()
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=10)
    app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024
    app.jinja_env.filters["kdate"] = korean_date
    app.jinja_env.filters["relday"] = relative_day

    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    init_db()

    @app.context_processor
    def inject_globals() -> dict[str, Any]:
        return {
            "csrf_token": get_csrf_token,
            "password_enabled": bool(get_setting("app_password_hash")),
            "status_labels": SCHEDULE_STATUS_LABELS,
            "today_iso": today().isoformat(),
        }

    @app.before_request
    def before_request():
        g.db = get_db()

        if request.endpoint not in PUBLIC_ENDPOINTS and get_setting("app_password_hash") and not session.get("authed"):
            if request.path.startswith("/api/") or request.is_json:
                return jsonify({"ok": False, "error": "로그인이 필요합니다."}), 401
            return redirect(url_for("login", next=request.full_path if request.query_string else request.path))

        if request.method == "POST" and not app.config.get("CSRF_DISABLED"):
            token = request.form.get("_csrf") or request.headers.get("X-CSRF-Token", "")
            expected = session.get("_csrf", "")
            if not token or not expected or not secrets.compare_digest(token, expected):
                if request.is_json or request.path.startswith("/api/"):
                    return jsonify({"ok": False, "error": "보안 토큰이 만료되었습니다. 페이지를 새로고침해 주세요."}), 400
                flash("보안 토큰이 만료되었습니다. 다시 시도해 주세요.", "error")
                return redirect(request.referrer or url_for("index"))

        if request.method == "GET" and request.endpoint not in PUBLIC_ENDPOINTS:
            maybe_daily_backup()
        return None

    @app.teardown_request
    def teardown_request(exception: Exception | None) -> None:
        db = g.pop("db", None)
        if db is not None:
            db.close()

    # ------------------------------------------------------------------ 로그인
    @app.route("/login", methods=["GET", "POST"])
    def login():
        pw_hash = get_setting("app_password_hash")
        if not pw_hash:
            return redirect(url_for("index"))
        if request.method == "POST":
            if check_password_hash(pw_hash, request.form.get("password", "")):
                session.clear()
                session.permanent = True
                session["authed"] = True
                return redirect(safe_next_url(url_for("index")))
            flash("비밀번호가 맞지 않습니다.", "error")
        return render_template("login.html")

    @app.route("/logout", methods=["POST"])
    def logout():
        session.clear()
        flash("잠금 처리했습니다.")
        return redirect(url_for("login"))

    # ------------------------------------------------------------------ 홈(오늘)
    @app.route("/")
    def index() -> str:
        t = today()
        today_iso = t.isoformat()
        week_start = (t - timedelta(days=t.weekday())).isoformat()
        month_start = t.replace(day=1).isoformat()

        students_count = query_db("SELECT COUNT(*) AS count FROM students", one=True)["count"]
        logs_count = query_db("SELECT COUNT(*) AS count FROM counsel_logs", one=True)["count"]
        week_count = query_db("SELECT COUNT(*) AS c FROM counsel_logs WHERE date >= ? AND date <= ?", (week_start, today_iso), one=True)["c"]
        month_count = query_db("SELECT COUNT(*) AS c FROM counsel_logs WHERE date >= ? AND date <= ?", (month_start, today_iso), one=True)["c"]

        schedule_select = """
            SELECT c.id, c.schedule_date, c.schedule_time, c.title, c.note, c.status,
                   s.id AS student_id, s.name AS student_name, s.grade, s.class_no
            FROM counsel_schedules c
            LEFT JOIN students s ON s.id = c.student_id
        """
        today_schedules = query_db(
            schedule_select + " WHERE c.schedule_date = ? AND c.status != 'canceled' ORDER BY c.status DESC, c.schedule_time, c.id",
            (today_iso,),
        )
        overdue_schedules = query_db(
            schedule_select + " WHERE c.status = 'planned' AND c.schedule_date < ? ORDER BY c.schedule_date DESC, c.id DESC LIMIT 30",
            (today_iso,),
        )
        upcoming_schedules = query_db(
            schedule_select + " WHERE c.status = 'planned' AND c.schedule_date > ? AND c.schedule_date <= ? ORDER BY c.schedule_date, c.schedule_time, c.id",
            (today_iso, (t + timedelta(days=7)).isoformat()),
        )
        latest_logs = query_db(
            """
            SELECT l.id, l.date, l.type, l.summary, s.id AS student_id, s.name AS student_name, s.grade, s.class_no
            FROM counsel_logs l
            JOIN students s ON s.id = l.student_id
            ORDER BY l.date DESC, l.created_at DESC
            LIMIT 8
            """
        )
        backups = list_backup_files()
        return render_template(
            "index.html",
            today_label=korean_date(t),
            students_count=students_count,
            logs_count=logs_count,
            week_count=week_count,
            month_count=month_count,
            today_schedules=today_schedules,
            overdue_schedules=overdue_schedules,
            upcoming_schedules=upcoming_schedules,
            latest_logs=latest_logs,
            counsel_types=get_counsel_types(),
            last_backup=backups[0].name if backups else None,
        )

    # ------------------------------------------------------------------ 학생 검색 API
    @app.route("/api/students")
    def api_students():
        rows = query_db(
            """
            SELECT s.id, s.student_no, s.name, s.grade, s.class_no, s.class_name, s.status,
                   MAX(l.date) AS last_date, COUNT(l.id) AS log_count
            FROM students s
            LEFT JOIN counsel_logs l ON l.student_id = s.id
            GROUP BY s.id
            ORDER BY s.grade, CAST(s.class_no AS INTEGER), s.student_no
            """
        )
        return jsonify(
            [
                {
                    "id": r["id"],
                    "no": r["student_no"],
                    "name": r["name"],
                    "grade": r["grade"] or "",
                    "class_no": r["class_no"] or "",
                    "label": student_label(r),
                    "last_date": r["last_date"] or "",
                    "log_count": r["log_count"],
                    "active": r["status"] in (None, "", ACTIVE_STATUS),
                }
                for r in rows
            ]
        )

    # ------------------------------------------------------------------ 설정/백업
    @app.route("/settings", methods=["GET", "POST"])
    def settings() -> str:
        if request.method == "POST":
            action = request.form.get("action", "")
            current_hash = get_setting("app_password_hash")
            if action in {"set_password", "clear_password"}:
                if current_hash and not check_password_hash(current_hash, request.form.get("current_password", "")):
                    flash("현재 비밀번호가 맞지 않습니다.", "error")
                    return redirect(url_for("settings"))
                if action == "set_password":
                    new_pw = request.form.get("new_password", "")
                    if len(new_pw) < 4:
                        flash("비밀번호는 4자 이상으로 정해 주세요.", "error")
                        return redirect(url_for("settings"))
                    if new_pw != request.form.get("new_password_confirm", ""):
                        flash("새 비밀번호 확인이 일치하지 않습니다.", "error")
                        return redirect(url_for("settings"))
                    set_setting("app_password_hash", generate_password_hash(new_pw))
                    session["authed"] = True
                    session.permanent = True
                    flash("접속 비밀번호를 설정했습니다. 10시간 동안 사용이 없으면 다시 물어봅니다.")
                else:
                    delete_setting("app_password_hash")
                    flash("접속 비밀번호를 해제했습니다.")
            elif action in {"set_backup_password", "clear_backup_password"}:
                if action == "set_backup_password":
                    new_pw = request.form.get("backup_password", "")
                    if len(new_pw) < 6:
                        flash("백업 비밀번호는 6자 이상으로 정해 주세요.", "error")
                        return redirect(url_for("settings") + "#backup")
                    if new_pw != request.form.get("backup_password_confirm", ""):
                        flash("백업 비밀번호 확인이 일치하지 않습니다.", "error")
                        return redirect(url_for("settings") + "#backup")
                    set_backup_password(new_pw)
                    name = create_backup_archive(trigger="manual")
                    flash(f"백업 비밀번호를 설정했습니다. 앞으로 백업은 암호화됩니다. 첫 암호화 백업: {name}")
                    flash("백업 비밀번호를 꼭 따로 적어 두세요. 잊으면 암호화된 백업은 아무도 열 수 없습니다.", "error")
                else:
                    set_backup_password("")
                    flash("백업 암호화를 껐습니다. 이후 백업은 암호 없이 저장됩니다.")
                return redirect(url_for("settings") + "#backup")
            elif action == "backup_dir":
                extra = request.form.get("backup_extra_dir", "").strip()
                if extra and not Path(extra).is_dir():
                    flash("해당 폴더를 찾을 수 없습니다. 경로를 확인해 주세요.", "error")
                else:
                    if extra:
                        set_setting("backup_extra_dir", extra)
                        flash("백업 복사 폴더를 저장했습니다. 다음 백업부터 이 폴더에도 복사됩니다.")
                    else:
                        delete_setting("backup_extra_dir")
                        flash("백업 복사 폴더 설정을 지웠습니다.")
            return redirect(url_for("settings"))

        return render_template(
            "settings.html",
            backup_files=list_backup_files(),
            backup_extra_dir=get_setting("backup_extra_dir") or "",
            data_dir=str(DATA_DIR),
            backup_password_set=bool(get_backup_password()),
            encryption_available=pyzipper is not None,
        )

    @app.route("/backup/create", methods=["POST"])
    def create_backup():
        backup_name = create_backup_archive(trigger="manual")
        flash(f"백업 파일을 생성했습니다: {backup_name}")
        return redirect(safe_next_url(url_for("settings")))

    @app.route("/backup/restore", methods=["POST"])
    def restore_backup():
        password = request.form.get("password", "")
        filename = request.form.get("filename", "").strip()
        upload = request.files.get("backup_file")
        tmp_upload = None
        if upload and upload.filename:
            tmp_upload = BACKUP_DIR / f".upload_{uuid.uuid4().hex}.zip"
            upload.save(tmp_upload)
            path = tmp_upload
            label = upload.filename
        elif filename and re.fullmatch(r"counsel_backup_[\w\-]+\.zip", filename) and (BACKUP_DIR / filename).is_file():
            path = BACKUP_DIR / filename
            label = filename
        else:
            flash("복원할 백업 파일을 선택해 주세요.", "error")
            return redirect(url_for("settings") + "#restore")
        g.db.close()
        try:
            result = restore_backup_archive(path, password)
            flash(f"{label} 으로 복원했습니다(첨부파일 {result['files']}개). 복원 직전 상태도 백업해 두었습니다.")
        except RestoreError as exc:
            flash(str(exc), "error")
        finally:
            g.db = get_db()
            if tmp_upload:
                tmp_upload.unlink(missing_ok=True)
        return redirect(url_for("settings") + "#restore")

    @app.route("/backup/download/<path:filename>")
    def download_backup(filename: str):
        return send_from_directory(BACKUP_DIR, filename, as_attachment=True)

    # ------------------------------------------------------------------ AI
    @app.route("/students/<int:student_id>/ai/preview")
    def ai_case_preview(student_id: int):
        student = get_student(student_id)
        if student is None:
            return jsonify({"ok": False, "error": "학생을 찾을 수 없습니다."}), 404
        context = build_ai_context_for_student(student)
        if context is None:
            return jsonify({"ok": False, "error": "이 학생의 상담일지가 없습니다."}), 400
        return jsonify({"ok": True, "result": context})

    @app.route("/students/<int:student_id>/ai/case-conceptualization", methods=["POST"])
    def ai_case_conceptualization(student_id: int):
        student = get_student(student_id)
        if student is None:
            return jsonify({"ok": False, "error": "학생을 찾을 수 없습니다."}), 404

        api_key = get_configured_openai_api_key()
        if not api_key:
            return jsonify({"ok": False, "error": "활성화된 OpenAI API 키가 없습니다. 설정 > AI 설정에서 키를 등록하세요."}), 503

        case_context = build_ai_context_for_student(student)
        if case_context is None:
            return jsonify({"ok": False, "error": "이 학생의 상담일지가 없어 사례개념화를 생성할 수 없습니다."}), 400

        system_prompt = (
            "당신은 한국 고등학교 상담교사를 돕는 상담 수퍼바이저다. "
            "제공된 학생의 누적 상담기록을 종합하여 사례개념화 초안을 한국어로 작성하라. "
            "개인정보 보호를 위해 이름은 [학생], [다른학생], [교사]처럼 가려져 있으니 추측하지 마라. "
            "출력은 반드시 다음 항목 순서를 지켜라: "
            "1) 핵심문제 2) 경과요약(시간흐름) 3) 유지요인(개인/가정/학교/또래) "
            "4) 보호요인 5) 개입가설 6) 다음회기 질문(3개) 7) 단기개입계획(1~2주)."
        )

        try:
            result_text = request_openai_case_conceptualization(
                api_key=api_key,
                system_prompt=system_prompt,
                user_prompt=case_context,
            )
            return jsonify({"ok": True, "result": result_text})
        except RuntimeError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 502

    @app.route("/settings/ai", methods=["GET", "POST"])
    def ai_settings() -> str:
        if request.method == "POST":
            action = request.form.get("action", "save").strip()
            if action == "clear":
                delete_setting("openai_api_key")
                flash("OpenAI API 키를 삭제했습니다.")
            else:
                api_key = request.form.get("api_key", "").strip()
                if not api_key:
                    flash("API 키를 입력해주세요.", "error")
                    return redirect(url_for("ai_settings"))
                set_setting("openai_api_key", api_key)
                flash("OpenAI API 키를 저장했습니다.")
            return redirect(url_for("ai_settings"))

        stored_key = (get_setting("openai_api_key") or "").strip()
        key_masked = f"{'*' * max(len(stored_key) - 4, 0)}{stored_key[-4:]}" if stored_key else ""
        has_env_key = bool(os.environ.get("OPENAI_API_KEY", "").strip())
        active_source = "웹앱 저장값" if stored_key else ("환경변수" if has_env_key else "없음")
        return render_template(
            "settings_ai.html",
            has_stored_key=bool(stored_key),
            key_masked=key_masked,
            has_env_key=has_env_key,
            active_source=active_source,
        )

    @app.route("/settings/ai/validate", methods=["POST"])
    def ai_settings_validate():
        api_key = get_configured_openai_api_key()
        if not api_key:
            return jsonify({"ok": False, "message": "활성화된 API 키가 없습니다."}), 200
        try:
            request_openai_api_health(api_key)
            return jsonify({"ok": True, "message": "정상: API 키로 OpenAI 연결에 성공했습니다."}), 200
        except RuntimeError as exc:
            return jsonify({"ok": False, "message": str(exc)}), 200

    # ------------------------------------------------------------------ 상담유형
    @app.route("/settings/counsel-types", methods=["GET", "POST"])
    def counsel_types_settings() -> str:
        if request.method == "POST":
            action = request.form.get("action", "").strip()
            if action == "add":
                name = request.form.get("name", "").strip()
                if not name:
                    flash("추가할 상담유형 이름을 입력해 주세요.", "error")
                else:
                    try:
                        execute_db("INSERT INTO counsel_types(name, sort_order) VALUES(?, ?)", (name, get_next_counsel_type_order()))
                        flash("상담유형을 추가했습니다.")
                    except sqlite3.IntegrityError:
                        flash("이미 존재하는 상담유형입니다.", "error")
            elif action == "update":
                type_id = request.form.get("type_id", "").strip()
                name = request.form.get("name", "").strip()
                row = query_db("SELECT name FROM counsel_types WHERE id = ?", (int(type_id),), one=True) if type_id.isdigit() else None
                if row and name:
                    try:
                        execute_db("UPDATE counsel_types SET name = ? WHERE id = ?", (name, int(type_id)))
                        # 기존 상담일지의 유형명도 함께 변경
                        execute_db("UPDATE counsel_logs SET type = ? WHERE type = ?", (name, row["name"]))
                        flash("상담유형을 수정했습니다. 기존 상담일지의 유형명도 함께 바뀌었습니다.")
                    except sqlite3.IntegrityError:
                        flash("이미 존재하는 상담유형입니다.", "error")
                else:
                    flash("수정할 상담유형 정보를 확인해 주세요.", "error")
            elif action == "move":
                type_id = request.form.get("type_id", "").strip()
                direction = request.form.get("direction", "")
                types = list(get_counsel_types())
                ids = [t["id"] for t in types]
                if type_id.isdigit() and int(type_id) in ids:
                    idx = ids.index(int(type_id))
                    swap = idx - 1 if direction == "up" else idx + 1
                    if 0 <= swap < len(ids):
                        ids[idx], ids[swap] = ids[swap], ids[idx]
                        for order, tid in enumerate(ids, start=1):
                            execute_db("UPDATE counsel_types SET sort_order = ? WHERE id = ?", (order, tid))
            elif action == "delete":
                type_id = request.form.get("type_id", "").strip()
                if type_id.isdigit():
                    row = query_db("SELECT name FROM counsel_types WHERE id = ?", (int(type_id),), one=True)
                    if row is not None:
                        used = query_db("SELECT COUNT(*) AS cnt FROM counsel_logs WHERE type = ?", (row["name"],), one=True)
                        if used and used["cnt"] > 0:
                            flash(f"이미 {used['cnt']}건의 상담일지에서 사용 중이라 삭제할 수 없습니다. 이름을 바꾸는 것은 가능합니다.", "error")
                        else:
                            execute_db("DELETE FROM counsel_types WHERE id = ?", (int(type_id),))
                            flash("상담유형을 삭제했습니다.")
                else:
                    flash("삭제할 상담유형을 찾을 수 없습니다.", "error")
            return redirect(url_for("counsel_types_settings"))

        counsel_types = query_db(
            """
            SELECT t.id, t.name, t.sort_order, COUNT(l.id) AS used
            FROM counsel_types t LEFT JOIN counsel_logs l ON l.type = t.name
            GROUP BY t.id ORDER BY t.sort_order, t.id
            """
        )
        return render_template("counsel_types.html", counsel_types=counsel_types)

    # ------------------------------------------------------------------ 통계
    @app.route("/stats")
    def stats() -> str:
        selected_year = request.args.get("year", str(today().year)).strip()
        if not selected_year.isdigit():
            selected_year = str(today().year)
        selected_month = request.args.get("month", f"{today().month:02d}").strip()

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
            monthly_stats.append({"month": key, "label": f"{month}월", "count": monthly_map.get(key, 0)})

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
            SELECT type, COUNT(*) AS count FROM counsel_logs
            WHERE substr(date, 1, 4) = ?
            GROUP BY type ORDER BY count DESC
            """,
            (selected_year,),
        )

        total_count = query_db("SELECT COUNT(*) AS count FROM counsel_logs", one=True)["count"]
        selected_year_count = sum(row["count"] for row in monthly_stats)

        return render_template(
            "stats.html",
            selected_year=selected_year,
            selected_month=selected_month,
            monthly_stats=monthly_stats,
            yearly_stats=yearly_stats,
            type_stats=type_stats,
            total_count=total_count,
            selected_year_count=selected_year_count,
            school_year=current_school_year() if selected_year == str(today().year) else selected_year,
        )

    @app.route("/stats/neis-monthly-export")
    def stats_neis_monthly_export():
        selected_year = request.args.get("year", str(today().year)).strip()
        selected_month = request.args.get("month", "").strip()

        if not selected_year.isdigit():
            selected_year = str(today().year)
        if not selected_month.isdigit() or not (1 <= int(selected_month) <= 12):
            flash("월을 선택해 주세요.", "error")
            return redirect(url_for("stats", year=selected_year))

        month_int = int(selected_month)
        month_key = f"{selected_year}-{month_int:02d}"

        rows = query_db(
            """
            SELECT l.id, l.date, l.type, l.summary, l.detail, l.duration_minutes,
                   l.main_category, l.sub_category, l.media_type,
                   s.student_no, COALESCE(l.grade_at, s.grade) AS grade, s.gender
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
            ws.append([
                "전문상담",          # 고정
                "Wee클래스",         # 고정
                row["main_category"] or "상담",
                row["sub_category"] or "개인상담",
                row["type"] or "",
                1,
                str(school_year_of(row["date"])),
                (row["date"] or "").replace("-", ""),
                row["grade"] or "",
                row["gender"] or "",
                row["summary"] or "",
                row["detail"] or row["summary"] or "",
                hour,
                minute,
                "전문상담교사",
                row["media_type"] or "면담",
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

    @app.route("/stats/annual-ledger")
    def stats_annual_ledger() -> str:
        selected_year = request.args.get("year", "").strip()
        basis = request.args.get("basis", "school")
        if not selected_year.isdigit():
            selected_year = str(current_school_year() if basis == "school" else today().year)
        year = int(selected_year)
        if basis == "school":
            start, end = f"{year}-03-01", f"{year + 1}-03-01"
            title = f"{year}학년도"
            period = f"{year}.3.1. ~ {year + 1}.2.말"
        else:
            start, end = f"{year}-01-01", f"{year + 1}-01-01"
            title = f"{year}년"
            period = f"{year}.1.1. ~ {year}.12.31."

        rows = query_db(
            """
            SELECT l.id, l.date, l.type, l.summary, l.detail, l.action_plan,
                   l.counsel_period, l.duration_minutes, l.sub_category,
                   s.name AS student_name,
                   COALESCE(l.grade_at, s.grade) AS grade, COALESCE(l.class_no_at, s.class_no) AS class_no
            FROM counsel_logs l
            JOIN students s ON s.id = l.student_id
            WHERE l.date >= ? AND l.date < ?
            ORDER BY l.date ASC, l.created_at ASC
            """,
            (start, end),
        )

        return render_template(
            "stats_annual_ledger_print.html",
            selected_year=selected_year,
            title=title,
            period=period,
            rows=rows,
            printed_at=datetime.now().strftime("%Y-%m-%d %H:%M"),
        )

    # ------------------------------------------------------------------ 일정
    @app.route("/schedule", methods=["GET", "POST"])
    def schedule() -> str:
        requested_date = request.args.get("date", "").strip()
        try:
            selected_date_obj = date.fromisoformat(requested_date) if requested_date else today()
        except ValueError:
            selected_date_obj = today()
        selected_date = selected_date_obj.isoformat()

        month_param = request.args.get("month", "").strip()
        try:
            if month_param:
                year, month = month_param.split("-")
                calendar_year = int(year)
                calendar_month = int(month)
                date(calendar_year, calendar_month, 1)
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

        edit_schedule_id = request.values.get("edit_id", "").strip()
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
            student_id = request.form.get("student_id", "").strip()
            schedule_date = parse_iso_date(request.form.get("schedule_date", ""))
            schedule_time = request.form.get("schedule_time", "").strip()
            title = request.form.get("title", "").strip()
            note = request.form.get("note", "").strip()

            student_row = get_student(int(student_id)) if student_id.isdigit() else None
            if not title and student_row:
                title = "상담"

            if not schedule_date or not title:
                flash("날짜와 일정 제목(또는 학생)은 필수입니다.", "error")
            else:
                if edit_schedule:
                    execute_db(
                        """
                        UPDATE counsel_schedules
                        SET student_id = ?, schedule_date = ?, schedule_time = ?, title = ?, note = ?
                        WHERE id = ?
                        """,
                        (student_row["id"] if student_row else None, schedule_date, schedule_time or None, title, note, edit_schedule["id"]),
                    )
                    flash("상담 일정이 수정되었습니다.")
                else:
                    execute_db(
                        """
                        INSERT INTO counsel_schedules(student_id, schedule_date, schedule_time, title, note, status, created_at)
                        VALUES (?, ?, ?, ?, ?, 'planned', ?)
                        """,
                        (student_row["id"] if student_row else None, schedule_date, schedule_time or None, title, note, now_iso()),
                    )
                    flash(f"{korean_date(schedule_date)} 일정이 등록되었습니다.")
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

        month_rows = query_db(
            """
            SELECT c.id, c.schedule_date, c.schedule_time, c.title, c.status,
                   s.name AS student_name
            FROM counsel_schedules c
            LEFT JOIN students s ON s.id = c.student_id
            WHERE c.schedule_date BETWEEN ? AND ? AND c.status != 'canceled'
            ORDER BY c.schedule_date ASC, c.schedule_time ASC, c.id ASC
            """,
            (first_day_of_month.isoformat(), last_day_of_month.isoformat()),
        )

        schedules_by_date: dict[str, list[dict[str, Any]]] = {}
        for row in month_rows:
            schedules_by_date.setdefault(row["schedule_date"], []).append(dict(row))

        today_iso = today().isoformat()
        cal = Calendar(firstweekday=0)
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
                        "is_today": day_key == today_iso,
                        "is_weekend": day_obj.weekday() >= 5,
                        "schedules": day_schedules[:3],
                        "extra_count": max(0, len(day_schedules) - 3),
                    }
                )
            calendar_weeks.append(week_items)

        prefill_student = None
        if not edit_schedule and request.args.get("student_id", "").isdigit():
            prefill_student = get_student(int(request.args["student_id"]))

        return render_template(
            "schedule.html",
            selected_date=selected_date,
            selected_date_label=korean_date(selected_date),
            selected_month=first_day_of_month.strftime("%Y-%m"),
            month_title=first_day_of_month.strftime("%Y년 %m월"),
            prev_month=prev_month.strftime("%Y-%m"),
            next_month=next_month.strftime("%Y-%m"),
            this_month=today().strftime("%Y-%m"),
            calendar_weeks=calendar_weeks,
            schedules_for_date=schedules_for_date,
            edit_schedule=edit_schedule,
            prefill_student=prefill_student,
            period_suggestions=PERIOD_SUGGESTIONS,
        )

    @app.route("/schedule/<int:schedule_id>/status", methods=["POST"])
    def schedule_set_status(schedule_id: int):
        new_status = request.form.get("status", "")
        if new_status not in SCHEDULE_STATUS_LABELS:
            abort(400)
        execute_db("UPDATE counsel_schedules SET status = ? WHERE id = ?", (new_status, schedule_id))
        flash(f"일정을 '{SCHEDULE_STATUS_LABELS[new_status]}'(으)로 바꿨습니다.")
        return redirect(safe_next_url(url_for("schedule")))

    @app.route("/schedule/<int:schedule_id>/delete", methods=["POST"])
    def schedule_delete(schedule_id: int):
        execute_db("UPDATE counsel_logs SET schedule_id = NULL WHERE schedule_id = ?", (schedule_id,))
        execute_db("DELETE FROM counsel_schedules WHERE id = ?", (schedule_id,))
        flash("일정을 삭제했습니다.")
        return redirect(safe_next_url(url_for("schedule")))

    # ------------------------------------------------------------------ 학생
    @app.route("/students", methods=["GET", "POST"])
    def students() -> str:
        if request.method == "POST":
            form_action = request.form.get("form_action", "manual").strip()
            if form_action == "import_excel":
                excel_file = request.files.get("student_excel")
                if not excel_file or excel_file.filename == "":
                    flash("엑셀 파일을 선택해 주세요.", "error")
                else:
                    try:
                        result = import_students_from_excel(excel_file.stream)
                        flash(
                            f"명렬표 가져오기 완료: 새 학생 {result['inserted']}명, 정보 갱신 {result['updated']}명, "
                            f"건너뜀 {result['skipped']}건"
                        )
                        if result["conflicts"]:
                            shown = ", ".join(result["conflicts"][:5])
                            more = f" 외 {len(result['conflicts']) - 5}건" if len(result["conflicts"]) > 5 else ""
                            flash(
                                f"같은 학번에 다른 이름이 이미 등록되어 있어 덮어쓰지 않았습니다: {shown}{more}. "
                                "기존 학생의 상담기록을 보호하기 위한 조치입니다. 학생 페이지에서 학번을 정리한 뒤 다시 가져오세요.",
                                "error",
                            )
                        if result["bad_sheets"]:
                            flash(
                                "시트 이름에서 학년-반을 읽지 못해 건너뛴 시트: " + ", ".join(result["bad_sheets"])
                                + " (시트 이름을 '1-3' 형식으로 바꿔 주세요)",
                                "error",
                            )
                        return redirect(url_for("students"))
                    except Exception as exc:  # noqa: BLE001 - 사용자에게 원인을 보여주기 위함
                        flash(f"엑셀 처리 중 오류가 발생했습니다: {exc}", "error")
            else:
                student_no = request.form.get("student_no", "").strip()
                name = request.form.get("name", "").strip()
                grade = request.form.get("grade", "").strip()
                class_no = request.form.get("class_no", "").strip()
                class_name = f"{grade}-{class_no}" if grade and class_no else ""
                homeroom_teacher = request.form.get("homeroom_teacher", "").strip()
                gender = request.form.get("gender", "").strip()
                phone = request.form.get("phone", "").strip()
                guardian_phone = request.form.get("guardian_phone", "").strip()
                note = request.form.get("note", "").strip()

                if not student_no or not name:
                    flash("학번과 이름은 필수입니다.", "error")
                else:
                    try:
                        new_id = execute_db(
                            """
                            INSERT INTO students(student_no, name, grade, class_no, class_name, homeroom_teacher, gender, phone, guardian_phone, note,
                                                 school_year, status)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '재학')
                            """,
                            (student_no, name, grade or None, class_no or None, class_name or None, homeroom_teacher or None, gender or None, phone, guardian_phone, note,
                             str(current_school_year())),
                        )
                        flash(f"{name} 학생을 등록했습니다.")
                        if request.form.get("after") == "log":
                            return redirect(url_for("new_log", student_id=new_id))
                        return redirect(url_for("students"))
                    except sqlite3.IntegrityError:
                        flash("이미 등록된 학번입니다.", "error")

        q = request.args.get("q", "").strip()
        grade_f = request.args.get("grade", "").strip()
        class_f = request.args.get("class_no", "").strip()
        sort = request.args.get("sort", "class")
        status_f = request.args.get("status", "active")
        sy = str(current_school_year())

        where = []
        params: list[Any] = []
        if status_f == "active":
            where.append(ACTIVE_SQL)
        elif status_f == "stale":
            where.append(f"{ACTIVE_SQL} AND (s.school_year IS NULL OR s.school_year != ?)")
            params.append(sy)
        elif status_f in STUDENT_STATUSES:
            where.append("s.status = ?")
            params.append(status_f)
        if q:
            where.append("(s.student_no LIKE ? OR s.name LIKE ? OR s.class_name LIKE ? OR s.homeroom_teacher LIKE ?)")
            params += [f"%{q}%"] * 4
        if grade_f:
            where.append("s.grade = ?")
            params.append(grade_f)
        if class_f:
            where.append("s.class_no = ?")
            params.append(class_f)
        order = {
            "recent": "last_date IS NULL, last_date DESC, s.name",
            "count": "log_count DESC, s.name",
        }.get(sort, "s.grade, CAST(s.class_no AS INTEGER), s.student_no")
        student_rows = query_db(
            f"""
            SELECT s.id, s.student_no, s.name, s.grade, s.class_no, s.class_name, s.homeroom_teacher,
                   s.status, s.school_year,
                   MAX(l.date) AS last_date, COUNT(l.id) AS log_count
            FROM students s
            LEFT JOIN counsel_logs l ON l.student_id = s.id
            {"WHERE " + " AND ".join(where) if where else ""}
            GROUP BY s.id
            ORDER BY {order}
            """,
            tuple(params),
        )
        all_rows = query_db(f"SELECT grade, class_no FROM students s WHERE {ACTIVE_SQL}")
        grades, grade_class_map = get_grade_class_filters(all_rows)
        total_students = len(all_rows)
        status_counts = {
            "stale": query_db(
                f"SELECT COUNT(*) AS c FROM students s WHERE {ACTIVE_SQL} AND (s.school_year IS NULL OR s.school_year != ?)",
                (sy,), one=True,
            )["c"],
            "inactive": query_db(f"SELECT COUNT(*) AS c FROM students s WHERE NOT {ACTIVE_SQL}", one=True)["c"],
        }
        return render_template(
            "students.html",
            students=student_rows,
            q=q,
            grade_f=grade_f,
            class_f=class_f,
            sort=sort,
            status_f=status_f,
            status_counts=status_counts,
            student_statuses=STUDENT_STATUSES,
            current_sy=sy,
            # 1~4월: 올해 학년도(3월 전후 진급 작업), 5~12월: 다음 학년도
            promo_year=today().year if today().month <= 4 else today().year + 1,
            grades=grades,
            grade_class_map=grade_class_map,
            total_students=total_students,
        )

    @app.route("/students/promotion", methods=["POST"])
    def promotion_preview():
        excel_file = request.files.get("student_excel")
        if not excel_file or not excel_file.filename:
            flash("새 학년도 명렬표 엑셀 파일을 선택해 주세요.", "error")
            return redirect(url_for("students") + "#promotion")
        try:
            parsed = parse_roster(excel_file.stream)
        except Exception as exc:  # noqa: BLE001
            flash(f"엑셀을 읽지 못했습니다: {exc}", "error")
            return redirect(url_for("students") + "#promotion")
        if not parsed["rows"]:
            flash("명렬표에서 학생을 찾지 못했습니다. 시트 이름(1-3)과 A열 번호·B열 이름을 확인해 주세요.", "error")
            return redirect(url_for("students") + "#promotion")
        year_text = request.form.get("new_year", "").strip()
        new_year = int(year_text) if year_text.isdigit() else today().year
        token = secrets.token_hex(12)
        PROMO_DIR.mkdir(parents=True, exist_ok=True)
        for old in PROMO_DIR.glob("promo_*.json"):
            old.unlink(missing_ok=True)  # 이전 미리보기 정리
        (PROMO_DIR / f"promo_{token}.json").write_text(json.dumps(parsed, ensure_ascii=False), encoding="utf-8")
        plan = plan_promotion(parsed["rows"], new_year)
        return render_template("promotion_preview.html", plan=plan, parsed=parsed, token=token, new_year=new_year)

    @app.route("/students/promotion/apply", methods=["POST"])
    def promotion_apply():
        token = request.form.get("token", "")
        year_text = request.form.get("new_year", "")
        path = PROMO_DIR / f"promo_{token}.json"
        if not re.fullmatch(r"[0-9a-f]{24}", token) or not path.exists() or not year_text.isdigit():
            flash("미리보기가 만료되었습니다. 명렬표를 다시 올려 주세요.", "error")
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
                + ". 학생 페이지 > 정보 수정에서 학번·학년·반을 직접 바꿔 주세요.",
                "error",
            )
        if plan["missing"]:
            flash(
                f"새 명렬표에 없는 재학생 {len(plan['missing'])}명은 그대로 두었습니다(전학·유예 등). "
                "'지난 학년도' 필터로 확인해 상태를 바꿔 주세요."
            )
            return redirect(url_for("students", status="stale"))
        return redirect(url_for("students"))

    # ------------------------------------------------------------------ 상담일지
    @app.route("/logs/quick", methods=["POST"])
    def quick_log():
        student_id = request.form.get("student_id", "").strip()
        summary = request.form.get("summary", "").strip()
        log_type = request.form.get("type", "").strip()
        detail = request.form.get("detail", "").strip()
        student = get_student(int(student_id)) if student_id.isdigit() else None
        if student is None or not summary or not log_type:
            flash("학생, 상담유형, 한 줄 요약을 입력해 주세요.", "error")
            return redirect(url_for("index"))
        defaults = get_log_defaults()
        duration = defaults.get("duration_minutes")
        execute_db(
            """
            INSERT INTO counsel_logs(student_id, date, type, summary, detail, action_plan,
                main_category, sub_category, media_type, counsel_period, duration_minutes, next_date, created_at,
                grade_at, class_no_at)
            VALUES (?, ?, ?, ?, ?, '', ?, ?, ?, NULL, ?, NULL, ?, ?, ?)
            """,
            (
                student["id"], today().isoformat(), log_type, summary, detail,
                defaults["main_category"], defaults["sub_category"], defaults["media_type"],
                int(duration) if str(duration).isdigit() else None, now_iso(),
                student["grade"], student["class_no"],
            ),
        )
        flash(f"{student['name']} 학생 상담을 기록했습니다.")
        return redirect(url_for("index"))

    @app.route("/logs/new", methods=["GET", "POST"])
    def new_log() -> str:
        schedule_id = request.values.get("schedule_id", "").strip()
        prefill_schedule = None
        if schedule_id.isdigit():
            prefill_schedule = query_db(
                """
                SELECT c.id, c.schedule_date, c.schedule_time, c.title, c.note, c.status, c.student_id
                FROM counsel_schedules c
                WHERE c.id = ?
                """,
                (int(schedule_id),),
                one=True,
            )

        defaults = get_log_defaults()
        values: dict[str, Any] = {
            "student_id": "",
            "date": today().isoformat(),
            "type": "",
            "summary": "",
            "detail": "",
            "action_plan": "",
            "main_category": defaults["main_category"],
            "sub_category": defaults["sub_category"],
            "media_type": defaults["media_type"],
            "counsel_period": "",
            "duration_minutes": defaults.get("duration_minutes") or "",
            "next_date": "",
        }
        if prefill_schedule:
            values.update(
                {
                    "student_id": prefill_schedule["student_id"] or "",
                    "date": prefill_schedule["schedule_date"] if prefill_schedule["schedule_date"] <= today().isoformat() else today().isoformat(),
                    "counsel_period": prefill_schedule["schedule_time"] or "",
                    "detail": prefill_schedule["note"] or "",
                }
            )
        for key in ("student_id", "type", "summary", "detail", "date"):
            if request.args.get(key):
                values[key] = request.args[key]
        is_prefilled = bool(prefill_schedule) or any(request.args.get(k) for k in ("student_id", "summary", "detail"))
        field_errors: dict[str, str] = {}

        if request.method == "POST":
            values.update({k: request.form.get(k, "").strip() for k in values})
            error = validate_log_form(values)
            if error:
                field_errors = {error[0]: error[1]}
                is_prefilled = True
            else:
                log_id = execute_db(
                    """
                    INSERT INTO counsel_logs(
                        student_id, date, type, summary, detail, action_plan,
                        main_category, sub_category, media_type,
                        counsel_period, duration_minutes, next_date, schedule_id, created_at,
                        grade_at, class_no_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        int(values["student_id"]),
                        values["date"],
                        values["type"],
                        values["summary"],
                        values["detail"],
                        values["action_plan"],
                        values["main_category"],
                        values["sub_category"],
                        values["media_type"],
                        values["counsel_period"] or None,
                        int(values["duration_minutes"]) if values["duration_minutes"] else None,
                        values["next_date"] or None,
                        prefill_schedule["id"] if prefill_schedule else None,
                        now_iso(),
                        *student_snapshot(int(values["student_id"])),
                    ),
                )
                save_attachments(log_id, request.files.getlist("attachments"))
                set_log_defaults(values)

                if prefill_schedule:
                    execute_db("UPDATE counsel_schedules SET status = 'done' WHERE id = ?", (prefill_schedule["id"],))

                sync_followup_schedule(log_id, int(values["student_id"]), None, values["next_date"] or None, values["summary"], values["action_plan"])

                student = get_student(int(values["student_id"]))
                msg = f"{student['name']} 학생 상담일지를 저장했습니다."
                if prefill_schedule:
                    msg += " 연결된 일정은 완료 처리했습니다."
                if values["next_date"]:
                    msg += f" 다음 상담({korean_date(values['next_date'])})을 일정에 넣었습니다."
                flash(msg)
                if request.form.get("after") == "new":
                    return redirect(url_for("new_log"))
                return redirect(url_for("student_detail", student_id=values["student_id"]))

        return render_template(
            "new_log.html",
            values=values,
            field_errors=field_errors,
            prefill_schedule=prefill_schedule,
            is_prefilled=is_prefilled,
            counsel_types=get_counsel_types(),
            main_categories=MAIN_CATEGORIES,
            sub_categories=SUB_CATEGORIES,
            media_types=MEDIA_TYPES,
            period_suggestions=PERIOD_SUGGESTIONS,
        )

    @app.route("/logs/<int:log_id>/edit", methods=["GET", "POST"])
    def edit_log(log_id: int) -> str:
        log_row = query_db(
            """
            SELECT id, student_id, date, type, summary, detail, action_plan, main_category, sub_category,
                   media_type, counsel_period, duration_minutes, next_date
            FROM counsel_logs
            WHERE id = ?
            """,
            (log_id,),
            one=True,
        )
        if log_row is None:
            flash("상담일지를 찾을 수 없습니다.", "error")
            return redirect(url_for("students"))

        values = {k: ("" if log_row[k] is None else log_row[k]) for k in log_row.keys() if k != "id"}
        field_errors: dict[str, str] = {}

        if request.method == "POST":
            values.update({k: request.form.get(k, "").strip() for k in values})
            error = validate_log_form(values)
            if error:
                field_errors = {error[0]: error[1]}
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
                        int(values["student_id"]),
                        values["date"],
                        values["type"],
                        values["summary"],
                        values["detail"],
                        values["action_plan"],
                        values["main_category"],
                        values["sub_category"],
                        values["media_type"],
                        values["counsel_period"] or None,
                        int(values["duration_minutes"]) if values["duration_minutes"] else None,
                        values["next_date"] or None,
                        log_id,
                    ),
                )
                if int(values["student_id"]) != log_row["student_id"]:
                    execute_db(
                        "UPDATE counsel_logs SET grade_at = ?, class_no_at = ? WHERE id = ?",
                        (*student_snapshot(int(values["student_id"])), log_id),
                    )
                remove_ids = [int(x) for x in request.form.getlist("delete_attachment") if x.isdigit()]
                for att_id in remove_ids:
                    row = query_db("SELECT file_path FROM attachments WHERE id = ? AND log_id = ?", (att_id, log_id), one=True)
                    if row:
                        (UPLOAD_DIR / row["file_path"]).unlink(missing_ok=True)
                        execute_db("DELETE FROM attachments WHERE id = ?", (att_id,))
                save_attachments(log_id, request.files.getlist("attachments"))
                sync_followup_schedule(
                    log_id, int(values["student_id"]), log_row["next_date"], values["next_date"] or None,
                    values["summary"], values["action_plan"],
                )
                flash("상담일지를 수정했습니다.")
                return redirect(url_for("student_detail", student_id=values["student_id"]))

        attachments = query_db(
            "SELECT id, file_path, original_name FROM attachments WHERE log_id = ? ORDER BY id",
            (log_id,),
        )
        return render_template(
            "edit_log.html",
            log=log_row,
            values=values,
            field_errors=field_errors,
            attachments=attachments,
            counsel_types=get_counsel_types(),
            main_categories=MAIN_CATEGORIES,
            sub_categories=SUB_CATEGORIES,
            media_types=MEDIA_TYPES,
            period_suggestions=PERIOD_SUGGESTIONS,
        )

    @app.route("/logs/<int:log_id>/delete", methods=["POST"])
    def delete_log(log_id: int):
        log_row = query_db("SELECT id, student_id, schedule_id FROM counsel_logs WHERE id = ?", (log_id,), one=True)
        if log_row is None:
            flash("상담일지를 찾을 수 없습니다.", "error")
            return redirect(url_for("students"))

        files = query_db("SELECT file_path FROM attachments WHERE log_id = ?", (log_id,))
        for file_row in files:
            (UPLOAD_DIR / file_row["file_path"]).unlink(missing_ok=True)

        execute_db("DELETE FROM attachments WHERE log_id = ?", (log_id,))
        # 이 일지가 만든 '예정' 후속 일정은 지우고, 이 일지로 완료 처리된 일정은 다시 '예정'으로 돌린다.
        execute_db("DELETE FROM counsel_schedules WHERE source_log_id = ? AND status = 'planned'", (log_id,))
        execute_db("UPDATE counsel_schedules SET source_log_id = NULL WHERE source_log_id = ?", (log_id,))
        if log_row["schedule_id"]:
            execute_db("UPDATE counsel_schedules SET status = 'planned' WHERE id = ? AND status = 'done'", (log_row["schedule_id"],))
        execute_db("DELETE FROM counsel_logs WHERE id = ?", (log_id,))
        flash("상담일지를 삭제했습니다.")
        return redirect(url_for("student_detail", student_id=log_row["student_id"]))

    @app.route("/students/<int:student_id>/update", methods=["POST"])
    def update_student(student_id: int):
        student = get_student(student_id)
        if student is None:
            flash("학생을 찾을 수 없습니다.", "error")
            return redirect(url_for("students"))

        fields = {
            k: request.form.get(k, "").strip()
            for k in ("student_no", "name", "grade", "class_no", "homeroom_teacher", "gender", "phone", "guardian_phone", "note", "status")
        }
        if fields["status"] not in STUDENT_STATUSES:
            fields["status"] = ACTIVE_STATUS
        if not fields["student_no"] or not fields["name"]:
            flash("학번과 이름은 비워둘 수 없습니다.", "error")
            return redirect(url_for("student_detail", student_id=student_id))
        class_name = f"{fields['grade']}-{fields['class_no']}" if fields["grade"] and fields["class_no"] else (student["class_name"] or None)

        try:
            execute_db(
                """
                UPDATE students
                SET student_no = ?, name = ?, grade = ?, class_no = ?, class_name = ?, homeroom_teacher = ?,
                    gender = ?, phone = ?, guardian_phone = ?, note = ?, status = ?,
                    school_year = CASE WHEN ? = '재학' AND (grade IS NOT ? OR class_no IS NOT ?) THEN ? ELSE school_year END
                WHERE id = ?
                """,
                (
                    fields["student_no"], fields["name"], fields["grade"] or None, fields["class_no"] or None, class_name,
                    fields["homeroom_teacher"] or None, fields["gender"] or None, fields["phone"], fields["guardian_phone"],
                    fields["note"], fields["status"],
                    fields["status"], fields["grade"] or None, fields["class_no"] or None, str(current_school_year()),
                    student_id,
                ),
            )
            flash("학생 정보를 수정했습니다.")
        except sqlite3.IntegrityError:
            flash("이미 등록된 학번입니다.", "error")

        return redirect(url_for("student_detail", student_id=student_id))

    @app.route("/students/<int:student_id>/delete", methods=["POST"])
    def delete_student(student_id: int):
        student = get_student(student_id)
        if student is None:
            flash("학생을 찾을 수 없습니다.", "error")
            return redirect(url_for("students"))
        if request.form.get("confirm_name", "").strip() != student["name"]:
            flash("확인용 이름이 일치하지 않아 삭제하지 않았습니다.", "error")
            return redirect(url_for("student_detail", student_id=student_id))
        create_backup_archive(trigger="before_delete")
        for row in query_db(
            "SELECT a.file_path FROM attachments a JOIN counsel_logs l ON l.id = a.log_id WHERE l.student_id = ?",
            (student_id,),
        ):
            (UPLOAD_DIR / row["file_path"]).unlink(missing_ok=True)
        execute_db("DELETE FROM attachments WHERE log_id IN (SELECT id FROM counsel_logs WHERE student_id = ?)", (student_id,))
        execute_db("DELETE FROM counsel_logs WHERE student_id = ?", (student_id,))
        execute_db("DELETE FROM counsel_schedules WHERE student_id = ?", (student_id,))
        execute_db("DELETE FROM student_case_concepts WHERE student_id = ?", (student_id,))
        execute_db("DELETE FROM students WHERE id = ?", (student_id,))
        flash(f"{student['name']} 학생과 상담기록을 삭제했습니다. (삭제 직전 자동 백업을 만들어 두었습니다)")
        return redirect(url_for("students"))

    @app.route("/students/<int:student_id>/record-form")
    def student_record_form(student_id: int) -> str:
        student = get_student(student_id)
        if student is None:
            flash("학생을 찾을 수 없습니다.", "error")
            return redirect(url_for("students"))

        logs = query_db(
            """
            SELECT id, date, type, summary
            FROM counsel_logs
            WHERE student_id = ?
            ORDER BY date ASC, created_at ASC
            """,
            (student_id,),
        )

        return render_template(
            "student_record_form_print.html",
            student=student,
            logs=logs,
            printed_at=datetime.now().strftime("%Y-%m-%d %H:%M"),
        )

    @app.route("/students/<int:student_id>/print")
    def student_print(student_id: int) -> str:
        student = get_student(student_id)
        if student is None:
            flash("학생을 찾을 수 없습니다.", "error")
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

    @app.route("/students/<int:student_id>/case-concept", methods=["POST"])
    def save_case_concept(student_id: int):
        if get_student(student_id) is None:
            flash("학생을 찾을 수 없습니다.", "error")
            return redirect(url_for("students"))

        content = request.form.get("case_concept", "").strip()
        if not content:
            flash("사례개념화 내용을 입력해 주세요.", "error")
            return redirect(url_for("student_detail", student_id=student_id))

        execute_db(
            """
            INSERT INTO student_case_concepts(student_id, content, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(student_id) DO UPDATE SET
                content = excluded.content,
                updated_at = excluded.updated_at
            """,
            (student_id, content, now_iso()),
        )
        flash("사례개념화를 저장했습니다.")
        return redirect(url_for("student_detail", student_id=student_id) + "#case-concept")

    @app.route("/students/<int:student_id>")
    def student_detail(student_id: int) -> str:
        student = get_student(student_id)
        if student is None:
            flash("학생을 찾을 수 없습니다.", "error")
            return redirect(url_for("students"))

        log_rows = query_db(
            """
            SELECT id, date, type, summary, detail, action_plan, main_category, sub_category, media_type, counsel_period, duration_minutes, next_date, created_at
            FROM counsel_logs
            WHERE student_id = ?
            ORDER BY date DESC, created_at DESC
            """,
            (student_id,),
        )
        concept_row = query_db(
            "SELECT content, updated_at FROM student_case_concepts WHERE student_id = ?",
            (student_id,),
            one=True,
        )
        files_by_log: dict[int, list[sqlite3.Row]] = {}
        for f in query_db(
            """
            SELECT a.id, a.log_id, a.original_name FROM attachments a
            JOIN counsel_logs l ON l.id = a.log_id WHERE l.student_id = ? ORDER BY a.id
            """,
            (student_id,),
        ):
            files_by_log.setdefault(f["log_id"], []).append(f)
        logs_with_files = [{"log": row, "files": files_by_log.get(row["id"], [])} for row in log_rows]

        next_schedules = query_db(
            """
            SELECT id, schedule_date, schedule_time, title FROM counsel_schedules
            WHERE student_id = ? AND status = 'planned' ORDER BY schedule_date, schedule_time LIMIT 5
            """,
            (student_id,),
        )

        return render_template(
            "student_detail.html",
            student=student,
            logs=logs_with_files,
            type_counts=Counter(row["type"] for row in log_rows).most_common(),
            total_minutes=sum(row["duration_minutes"] or 0 for row in log_rows),
            case_concept=concept_row,
            next_schedules=next_schedules,
            has_ai_key=bool(get_configured_openai_api_key()),
        )

    @app.route("/attachments/<int:attachment_id>")
    def download_attachment(attachment_id: int):
        row = query_db("SELECT file_path, original_name FROM attachments WHERE id = ?", (attachment_id,), one=True)
        if row is None:
            abort(404)
        return send_from_directory(UPLOAD_DIR, row["file_path"], as_attachment=True, download_name=row["original_name"])

    @app.route("/uploads/<path:filename>")
    def uploaded_file(filename: str):
        row = query_db("SELECT original_name FROM attachments WHERE file_path = ?", (filename,), one=True)
        return send_from_directory(UPLOAD_DIR, filename, as_attachment=True, download_name=row["original_name"] if row else None)

    @app.errorhandler(413)
    def too_large(_exc):
        flash("첨부파일이 너무 큽니다(최대 50MB).", "error")
        return redirect(request.referrer or url_for("index"))

    return app


# ---------------------------------------------------------------------- DB


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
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
        add_column_if_missing(conn, "students", "gender", "TEXT")
        add_column_if_missing(conn, "counsel_logs", "main_category", "TEXT")
        add_column_if_missing(conn, "counsel_logs", "sub_category", "TEXT")
        add_column_if_missing(conn, "counsel_logs", "media_type", "TEXT")
        add_column_if_missing(conn, "counsel_logs", "counsel_period", "TEXT")
        add_column_if_missing(conn, "counsel_logs", "duration_minutes", "INTEGER")
        add_column_if_missing(conn, "counsel_logs", "schedule_id", "INTEGER")
        add_column_if_missing(conn, "counsel_schedules", "source_log_id", "INTEGER")
        add_column_if_missing(conn, "students", "status", "TEXT")
        if add_column_if_missing(conn, "students", "school_year", "TEXT"):
            conn.execute("UPDATE students SET school_year = ?", (str(current_school_year()),))
        added_grade = add_column_if_missing(conn, "counsel_logs", "grade_at", "TEXT")
        add_column_if_missing(conn, "counsel_logs", "class_no_at", "TEXT")
        if added_grade:
            # 상담 당시 학년/반 기록(진급 후에도 통계·대장에 당시 학년이 나오도록). 기존 기록은 현재 값으로 채움.
            conn.execute(
                """
                UPDATE counsel_logs SET
                    grade_at = (SELECT grade FROM students s WHERE s.id = counsel_logs.student_id),
                    class_no_at = (SELECT class_no FROM students s WHERE s.id = counsel_logs.student_id)
                """
            )
        conn.executescript(
            """
            CREATE INDEX IF NOT EXISTS idx_logs_student_date ON counsel_logs(student_id, date);
            CREATE INDEX IF NOT EXISTS idx_logs_date ON counsel_logs(date);
            CREATE INDEX IF NOT EXISTS idx_schedules_date ON counsel_schedules(schedule_date, status);
            CREATE INDEX IF NOT EXISTS idx_attachments_log ON attachments(log_id);
            """
        )
        seed_default_counsel_types(conn)
    conn.close()


def add_column_if_missing(conn: sqlite3.Connection, table: str, column: str, col_type: str) -> bool:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    existing = {row[1] for row in rows}
    if column not in existing:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_type}")
        return True
    return False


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


def get_setting(key: str) -> str | None:
    row = query_db("SELECT value FROM app_settings WHERE key = ?", (key,), one=True)
    return row["value"] if row else None


def set_setting(key: str, value: str) -> None:
    execute_db(
        "INSERT INTO app_settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def delete_setting(key: str) -> None:
    execute_db("DELETE FROM app_settings WHERE key = ?", (key,))


def get_csrf_token() -> str:
    token = session.get("_csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf"] = token
    return token


# ---------------------------------------------------------------------- 학생/일지 헬퍼


def get_student(student_id: int) -> sqlite3.Row | None:
    return query_db(
        """
        SELECT id, student_no, name, grade, class_no, class_name, homeroom_teacher, gender, phone, guardian_phone, note,
               status, school_year
        FROM students WHERE id = ?
        """,
        (student_id,),
        one=True,
    )


def student_label(row) -> str:
    grade = row["grade"] or ""
    class_no = row["class_no"] or ""
    if grade and class_no:
        prefix = f"{grade}-{class_no}"
    else:
        prefix = row["class_name"] or ""
    label = f"{prefix} {row['name']}".strip()
    status = row["status"] if "status" in row.keys() else None
    if status and status != ACTIVE_STATUS:
        label += f" ({status})"
    return label


def student_snapshot(student_id: int) -> tuple[str | None, str | None]:
    row = query_db("SELECT grade, class_no FROM students WHERE id = ?", (student_id,), one=True)
    return (row["grade"], row["class_no"]) if row else (None, None)


def get_log_defaults() -> dict[str, str]:
    raw = get_setting("log_defaults")
    defaults = dict(DEFAULT_LOG_DEFAULTS)
    if raw:
        try:
            defaults.update({k: v for k, v in json.loads(raw).items() if k in defaults})
        except (ValueError, AttributeError):
            pass
    return defaults


def set_log_defaults(values: dict[str, Any]) -> None:
    set_setting("log_defaults", json.dumps({k: str(values.get(k) or "") for k in DEFAULT_LOG_DEFAULTS}, ensure_ascii=False))


def validate_log_form(values: dict[str, Any]) -> tuple[str, str] | None:
    """잘못된 칸이 있으면 (칸 이름, 안내 문장)을 돌려준다."""
    if not str(values.get("student_id", "")).isdigit() or get_student(int(values["student_id"])) is None:
        return "student_id", "학생을 골라 주세요. 이름이나 초성으로 찾을 수 있습니다."
    parsed = parse_iso_date(str(values.get("date", "")))
    if not parsed:
        return "date", "상담일을 날짜 형식으로 골라 주세요."
    values["date"] = parsed
    if not values.get("type"):
        return "type", "상담유형을 하나 골라 주세요."
    if not values.get("summary"):
        return "summary", "한 줄 요약을 적어 주세요. 목록과 출력물에 이 문장이 보입니다."
    if values.get("next_date"):
        nd = parse_iso_date(str(values["next_date"]))
        if not nd:
            return "next_date", "다음 상담일을 날짜 형식으로 골라 주세요."
        values["next_date"] = nd
    duration = str(values.get("duration_minutes") or "").strip()
    if duration and (not duration.isdigit() or int(duration) <= 0):
        return "duration_minutes", "소요시간은 1 이상의 숫자(분)로 적어 주세요."
    values["duration_minutes"] = duration
    return None


def clean_original_filename(filename: str) -> str:
    name = filename.replace("\\", "/").split("/")[-1]
    name = re.sub(r"[\x00-\x1f<>:\"|?*]", "_", name).strip(" .")
    return name[:150] or "첨부파일"


def save_attachments(log_id: int, files) -> int:
    saved = 0
    rejected: list[str] = []
    for file in files:
        if not file or not file.filename:
            continue
        if not allowed_file(file.filename):
            rejected.append(file.filename)
            continue
        ext = file.filename.rsplit(".", 1)[1].lower()
        new_name = f"{uuid.uuid4().hex}.{ext}"
        file.save(UPLOAD_DIR / new_name)
        execute_db(
            "INSERT INTO attachments(log_id, file_path, original_name, created_at) VALUES (?, ?, ?, ?)",
            (log_id, new_name, clean_original_filename(file.filename), now_iso()),
        )
        saved += 1
    if rejected:
        flash(
            f"허용되지 않는 형식이라 첨부하지 않은 파일: {', '.join(rejected)} "
            f"(가능: {', '.join(sorted(ALLOWED_EXTENSIONS))})",
            "error",
        )
    return saved


def sync_followup_schedule(
    log_id: int, student_id: int, old_next_date: str | None, new_next_date: str | None, summary: str, action_plan: str
) -> None:
    """상담일지의 '다음 상담일'과 일정 달력을 맞춘다."""
    linked = query_db("SELECT id, status FROM counsel_schedules WHERE source_log_id = ?", (log_id,), one=True)
    if linked is None and old_next_date:
        # 예전 버전에서 만들어져 연결 정보가 없는 후속 일정 찾기
        linked = query_db(
            """
            SELECT id, status FROM counsel_schedules
            WHERE source_log_id IS NULL AND student_id = ? AND schedule_date = ? AND title LIKE '후속상담 - %'
            ORDER BY id LIMIT 1
            """,
            (student_id, old_next_date),
            one=True,
        )
        if linked:
            execute_db("UPDATE counsel_schedules SET source_log_id = ? WHERE id = ?", (log_id, linked["id"]))
    elif linked is None and not old_next_date and new_next_date is None:
        return

    title = f"후속상담 - {summary}"
    if new_next_date:
        if linked is None:
            if old_next_date == new_next_date:
                return  # 변경 없음(예전 일정이 이미 처리/삭제된 경우 다시 만들지 않음)
            execute_db(
                """
                INSERT INTO counsel_schedules(student_id, schedule_date, schedule_time, title, note, status, created_at, source_log_id)
                VALUES (?, ?, NULL, ?, ?, 'planned', ?, ?)
                """,
                (student_id, new_next_date, title, action_plan, now_iso(), log_id),
            )
        elif linked["status"] == "planned":
            execute_db(
                "UPDATE counsel_schedules SET student_id = ?, schedule_date = ?, title = ?, note = ? WHERE id = ?",
                (student_id, new_next_date, title, action_plan, linked["id"]),
            )
    elif linked is not None and linked["status"] == "planned":
        execute_db("DELETE FROM counsel_schedules WHERE id = ?", (linked["id"],))


# ---------------------------------------------------------------------- 명렬표


def parse_grade_class_from_text(text: str) -> tuple[str, str]:
    match = re.search(r"(\d+)\s*(?:-|학년|반)\s*(\d+)", text)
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


NAME_PATTERN = re.compile(r"[가-힣A-Za-z][가-힣A-Za-z\s·.\-]{0,29}")


def parse_roster(file_stream) -> dict[str, Any]:
    """명렬표 엑셀을 읽어 학생 행 목록으로 만든다. 시트 이름 '1-3', A열 번호, B열 이름."""
    wb = load_workbook(file_stream, data_only=True)
    parsed: dict[str, Any] = {"rows": [], "skipped": 0, "bad_sheets": []}
    for ws in wb.worksheets:
        grade, class_no = parse_grade_class_from_text(ws.title)
        if not grade or not class_no:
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
            if not NAME_PATTERN.fullmatch(name) or len(name) < 2:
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
                    "teacher": teacher,
                    "student_no": f"{grade}{int(class_no):02d}{no:02d}",
                }
            )
    return parsed


def import_students_from_excel(file_stream) -> dict[str, Any]:
    """같은 학년도 안에서 학생 추가/정보 갱신(진급 아님)."""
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
    """새 학년도 명렬표와 기존 재학생을 이름+학년으로 짝지어 진급 계획을 만든다(DB는 바꾸지 않음)."""
    active = [
        dict(r)
        for r in query_db(
            f"SELECT s.id, s.student_no, s.name, s.grade, s.class_no, s.school_year FROM students s WHERE {ACTIVE_SQL}"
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
    # 미리보기에서 교사가 직접 고른 짝(동명이인) 먼저 반영. 값: 학생 id 또는 "new"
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
                and (c["grade"] or "") == want_grade
                # 이미 새 학년도로 옮겨진 학생은 한 번 더 진급시키지 않는다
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
    # 남은 행: 1학년(신입생) 또는 전입생 → 새 학생
    plan["new"].extend(pending)
    ambiguous_ids = {c["id"] for a in plan["ambiguous"] for c in a["candidates"]} - used
    for st in active:
        if st["id"] in used or st["id"] in ambiguous_ids:
            continue
        if st["school_year"] == str(new_year):
            continue  # 이미 새 학년도 학생(같은 학년도에 다시 올린 경우)
        if str(st["grade"] or "") == str(max_grade):
            plan["graduating"].append(st)
        else:
            plan["missing"].append(st)
    return plan


def _archived_no(student_no: str, year: str) -> str:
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

    # 1) 짝지어진 학생의 학번을 잠시 비켜 둔다(학번 맞바꾸기 중 UNIQUE 충돌 방지)
    for m in plan["matches"]:
        execute_db("UPDATE students SET student_no = ? WHERE id = ?", (f"__tmp_{m['student']['id']}", m["student"]["id"]))

    # 2) 졸업 처리: 학번 앞에 학년도를 붙여 보관(예: 2025-30105)
    for st in plan["graduating"]:
        execute_db(
            "UPDATE students SET status = '졸업', student_no = ? WHERE id = ?",
            (_archived_no(st["student_no"], st["school_year"] or prev_year), st["id"]),
        )

    # 3) 새 학번을 이미 쓰고 있는 다른 학생(명렬표에 없는 학생, 졸업/전학생 등)은 학번을 보관용으로 바꾼다
    for no in new_numbers:
        holder = query_db("SELECT id, student_no, school_year FROM students WHERE student_no = ?", (no,), one=True)
        if holder:
            execute_db(
                "UPDATE students SET student_no = ? WHERE id = ?",
                (_archived_no(holder["student_no"], holder["school_year"] or prev_year), holder["id"]),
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
    mapping: dict[str, set[str]] = {g_: set() for g_ in grades}
    for row in student_rows:
        grade = (row["grade"] or "").strip()
        class_no = (row["class_no"] or "").strip()
        if grade and class_no:
            mapping.setdefault(grade, set()).add(class_no)
    class_map = {k: sorted(v, key=lambda x: int(x) if x.isdigit() else x) for k, v in mapping.items()}
    return grades, class_map


def seed_default_counsel_types(conn: sqlite3.Connection) -> None:
    count_row = conn.execute("SELECT COUNT(*) FROM counsel_types").fetchone()
    if count_row and count_row[0] > 0:
        return
    defaults = ["진로", "학업", "정서", "생활지도", "기타"]
    for idx, name in enumerate(defaults, start=1):
        conn.execute("INSERT INTO counsel_types(name, sort_order) VALUES(?, ?)", (name, idx))


def get_counsel_types() -> list[sqlite3.Row]:
    return query_db("SELECT id, name, sort_order FROM counsel_types ORDER BY sort_order, id")


def get_next_counsel_type_order() -> int:
    row = query_db("SELECT COALESCE(MAX(sort_order), 0) + 1 AS next_order FROM counsel_types", one=True)
    return row["next_order"] if row else 1


# ---------------------------------------------------------------------- 백업


def list_backup_files() -> list[Path]:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    return sorted(BACKUP_DIR.glob("counsel_backup_*.zip"), key=lambda p: p.name[15:30], reverse=True)


def prune_old_backups() -> None:
    backups = list_backup_files()
    for old_file in backups[MAX_BACKUP_FILES:]:
        old_file.unlink(missing_ok=True)


def get_backup_password() -> str:
    try:
        return BACKUP_PASSWORD_PATH.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def set_backup_password(password: str) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if password:
        BACKUP_PASSWORD_PATH.write_text(password, encoding="utf-8")
    else:
        BACKUP_PASSWORD_PATH.unlink(missing_ok=True)


def backup_encryption_active() -> bool:
    return bool(pyzipper and get_backup_password())


def create_backup_archive(trigger: str = "auto") -> str:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    password = get_backup_password() if pyzipper else ""
    backup_name = f"counsel_backup_{timestamp}_{trigger}{'_enc' if password else ''}.zip"
    backup_path = BACKUP_DIR / backup_name
    snapshot_path = BACKUP_DIR / f".snapshot_{uuid.uuid4().hex}.db"

    try:
        if DB_PATH.exists():
            # 사용 중인 DB도 안전하게 복사하기 위해 SQLite backup API 사용
            src = sqlite3.connect(DB_PATH)
            dst = sqlite3.connect(snapshot_path)
            with dst:
                src.backup(dst)
            src.close()
            dst.close()
        if password:
            # AES-256 zip: 반디집, 7-Zip, 알집 등에서 비밀번호로 열 수 있음
            zip_file = pyzipper.AESZipFile(backup_path, "w", compression=pyzipper.ZIP_DEFLATED, encryption=pyzipper.WZ_AES)
            zip_file.setpassword(password.encode("utf-8"))
        else:
            zip_file = zipfile.ZipFile(backup_path, "w", compression=zipfile.ZIP_DEFLATED)
        with zip_file:
            if snapshot_path.exists():
                zip_file.write(snapshot_path, arcname="counsel.db")
            if UPLOAD_DIR.exists():
                for file_path in UPLOAD_DIR.rglob("*"):
                    if file_path.is_file():
                        zip_file.write(file_path, arcname=f"uploads/{file_path.relative_to(UPLOAD_DIR).as_posix()}")
    finally:
        snapshot_path.unlink(missing_ok=True)

    prune_old_backups()
    copy_backup_to_extra_dir(backup_path)
    return backup_name


class RestoreError(Exception):
    pass


def _open_backup_zip(path: Path, password: str):
    if pyzipper:
        zf = pyzipper.AESZipFile(path)
    else:
        zf = zipfile.ZipFile(path)
    if password:
        zf.setpassword(password.encode("utf-8"))
    return zf


def restore_backup_archive(path: Path, password: str = "") -> dict[str, int]:
    """백업 zip으로 DB와 첨부파일을 되돌린다. 실패하면 현재 데이터는 바뀌지 않는다."""
    try:
        zf = _open_backup_zip(path, password)
    except (zipfile.BadZipFile, OSError) as exc:
        raise RestoreError("백업 파일(zip)을 열 수 없습니다.") from exc

    with zf:
        names = zf.namelist()
        if "counsel.db" not in names:
            raise RestoreError("상담일지 백업 파일이 아닙니다(counsel.db 없음).")
        uploads = []
        for name in names:
            if name == "counsel.db" or name.endswith("/"):
                continue
            rel = name[len("uploads/"):] if name.startswith("uploads/") else ""
            # 경로 조작 방지: uploads/파일이름 형태만 허용
            if not rel or "/" in rel or "\\" in rel or rel in {".", ".."} or rel.startswith("."):
                raise RestoreError(f"백업 파일에 허용되지 않는 항목이 있습니다: {name}")
            uploads.append((name, rel))

        encrypted = any(info.flag_bits & 0x1 for info in zf.infolist())
        if encrypted and not pyzipper:
            raise RestoreError("암호화된 백업을 열려면 pyzipper 패키지가 필요합니다. scripts/run.bat을 다시 실행해 설치하세요.")
        if encrypted and not password:
            raise RestoreError("암호화된 백업입니다. 백업 비밀번호를 입력해 주세요.")

        tmp_db = BACKUP_DIR / f".restore_{uuid.uuid4().hex}.db"
        tmp_dir = BACKUP_DIR / f".restore_{uuid.uuid4().hex}"
        try:
            try:
                tmp_db.write_bytes(zf.read("counsel.db"))
                tmp_dir.mkdir()
                for name, rel in uploads:
                    (tmp_dir / rel).write_bytes(zf.read(name))
            except RuntimeError as exc:  # 잘못된 비밀번호
                raise RestoreError("백업 비밀번호가 맞지 않습니다.") from exc
            except (zipfile.BadZipFile, OSError) as exc:
                raise RestoreError(f"백업 파일이 손상되었습니다: {exc}") from exc

            try:
                check = sqlite3.connect(tmp_db)
                ok = check.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                has_students = check.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='students'"
                ).fetchone() is not None
                check.close()
            except sqlite3.DatabaseError as exc:
                raise RestoreError("백업 안의 데이터베이스가 손상되었습니다.") from exc
            if not ok or not has_students:
                raise RestoreError("백업 안의 데이터베이스가 손상되었거나 상담일지 DB가 아닙니다.")

            # 여기부터 실제 교체. 직전 상태를 먼저 백업해 둔다.
            create_backup_archive(trigger="before_restore")
            src = sqlite3.connect(tmp_db)
            dst = sqlite3.connect(DB_PATH)
            with dst:
                src.backup(dst)
            src.close()
            dst.close()

            UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
            for old in UPLOAD_DIR.iterdir():
                if old.is_file():
                    old.unlink()
            for f in tmp_dir.iterdir():
                shutil.move(str(f), UPLOAD_DIR / f.name)
        finally:
            tmp_db.unlink(missing_ok=True)
            shutil.rmtree(tmp_dir, ignore_errors=True)

    init_db()  # 예전 버전 백업이면 새 컬럼 추가
    _last_backup_check.clear()
    return {"files": len(uploads)}


def copy_backup_to_extra_dir(backup_path: Path) -> None:
    try:
        conn = sqlite3.connect(DB_PATH)
        row = conn.execute("SELECT value FROM app_settings WHERE key = 'backup_extra_dir'").fetchone()
        conn.close()
    except sqlite3.Error:
        return
    if not row or not row[0]:
        return
    target = Path(row[0])
    if target.is_dir():
        try:
            shutil.copy2(backup_path, target / backup_path.name)
            extras = sorted(target.glob("counsel_backup_*.zip"), key=lambda p: p.name[15:30], reverse=True)
            for old in extras[MAX_BACKUP_FILES:]:
                old.unlink(missing_ok=True)
        except OSError:
            pass


_backup_lock = threading.Lock()
_last_backup_check: dict[str, str] = {}


def ensure_daily_auto_backup() -> str | None:
    today_iso = today().isoformat()
    with _backup_lock:
        if _last_backup_check.get("date") == today_iso:
            return None
        conn = sqlite3.connect(DB_PATH)
        conn.execute("CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        row = conn.execute("SELECT value FROM app_settings WHERE key = 'last_auto_backup_date'").fetchone()
        if row and row[0] == today_iso:
            conn.close()
            _last_backup_check["date"] = today_iso
            return None
        backup_name = create_backup_archive(trigger="auto")
        conn.execute(
            "INSERT INTO app_settings(key, value) VALUES ('last_auto_backup_date', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (today_iso,),
        )
        conn.commit()
        conn.close()
        _last_backup_check["date"] = today_iso
        return backup_name


def maybe_daily_backup() -> None:
    """앱을 며칠씩 켜 두어도 하루 한 번은 백업되도록 요청 시점에 확인한다."""
    if _last_backup_check.get("date") == today().isoformat():
        return
    try:
        ensure_daily_auto_backup()
    except (OSError, sqlite3.Error) as exc:
        print(f"[WARN] 자동 백업 실패: {exc}", file=sys.stderr)


# ---------------------------------------------------------------------- AI


def anonymize_text_for_ai(
    text: str,
    target_names: list[str] | None = None,
    other_names: list[str] | None = None,
    teacher_names: list[str] | None = None,
) -> str:
    masked = text or ""
    masked = re.sub(r"\d{2,3}[-.\s]?\d{3,4}[-.\s]?\d{4}", "[연락처]", masked)
    masked = re.sub(r"\b\d{6}\s*-\s*\d{7}\b", "[주민번호]", masked)
    masked = re.sub(r"\b\d{5,}\b", "[숫자정보]", masked)
    for name in sorted({n for n in (target_names or []) if len(n) >= 2}, key=len, reverse=True):
        masked = masked.replace(name, "[학생]")
    for name in sorted({n for n in (other_names or []) if len(n) >= 2}, key=len, reverse=True):
        masked = masked.replace(name, "[다른학생]")
    for name in sorted({n for n in (teacher_names or []) if len(n) >= 2}, key=len, reverse=True):
        masked = masked.replace(name, "[교사]")
    return masked


def name_variants(full_name: str) -> list[str]:
    name = (full_name or "").strip()
    variants = [name]
    # 한국식 이름이면 성을 뺀 이름도 가린다(예: 홍길동 → 길동)
    if re.fullmatch(r"[가-힣]{3,4}", name):
        variants.append(name[1:])
    return variants


def build_ai_context_for_student(student) -> str | None:
    log_rows = query_db(
        """
        SELECT date, type, summary, detail, action_plan, next_date
        FROM counsel_logs
        WHERE student_id = ?
        ORDER BY date ASC, created_at ASC
        """,
        (student["id"],),
    )
    if not log_rows:
        return None
    targets = name_variants(student["name"])
    others = [
        variant
        for r in query_db("SELECT name FROM students WHERE id != ?", (student["id"],))
        if r["name"]
        for variant in name_variants(r["name"])
        if variant not in targets
    ]
    teachers = [r["homeroom_teacher"] for r in query_db("SELECT DISTINCT homeroom_teacher FROM students WHERE homeroom_teacher IS NOT NULL")]
    label = f"{student['grade']}학년 학생" if student["grade"] else "고등학생"
    return build_case_context_from_logs(label, log_rows, targets, others, teachers)


def build_case_context_from_logs(
    student_label_text: str,
    log_rows,
    target_names: list[str] | None = None,
    other_names: list[str] | None = None,
    teacher_names: list[str] | None = None,
) -> str:
    def m(text: str) -> str:
        return anonymize_text_for_ai(text or "", target_names, other_names, teacher_names)

    lines = [f"[학생정보] {m(student_label_text)}", "[누적 상담일지]"]
    for idx, row in enumerate(log_rows, start=1):
        lines.append(
            "\n".join(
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
    return "\n".join(lines)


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
        raise RuntimeError(f"OpenAI API 키 검증 실패 (HTTP {exc.code}). 키가 올바른지, 결제/사용 한도를 확인하세요.") from exc
    except url_error.URLError as exc:
        raise RuntimeError("OpenAI API 연결 실패: 네트워크를 확인하세요.") from exc


def get_configured_openai_api_key() -> str:
    value = (get_setting("openai_api_key") or "").strip()
    if value:
        return value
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
        with url_request.urlopen(req, timeout=60) as response:
            raw = response.read().decode("utf-8")
            parsed = json.loads(raw)
            return parsed["choices"][0]["message"]["content"].strip()
    except url_error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")
        try:
            detail = json.loads(detail)["error"]["message"]
        except (ValueError, KeyError, TypeError):
            detail = detail[:300]
        raise RuntimeError(f"OpenAI API 오류 (HTTP {exc.code}): {detail}") from exc
    except url_error.URLError as exc:
        raise RuntimeError("OpenAI API 연결에 실패했습니다. 네트워크를 확인하세요.") from exc


def allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


# ---------------------------------------------------------------------- 실행


def is_port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((host if host != "0.0.0.0" else "127.0.0.1", port)) == 0


app = create_app()

if __name__ == "__main__":
    host, port = DEFAULT_HOST, DEFAULT_PORT
    url = f"http://localhost:{port}"
    open_browser = os.environ.get("COUNSEL_NO_BROWSER", "") == ""

    if is_port_in_use(host, port):
        # 이미 켜져 있으면 브라우저만 열고 끝낸다(두 번 실행해도 오류 없이 동작).
        print(f"[INFO] 이미 실행 중입니다: {url}")
        if open_browser:
            webbrowser.open(url)
        sys.exit(0)

    try:
        auto_backup = ensure_daily_auto_backup()
        if auto_backup:
            print(f"[INFO] 자동 백업 생성: {auto_backup}")
    except (OSError, sqlite3.Error) as exc:
        print(f"[WARN] 자동 백업 실패: {exc}")

    if host not in {"127.0.0.1", "localhost"}:
        print(f"[WARN] {host}로 열었습니다. 같은 네트워크의 다른 컴퓨터에서도 접속할 수 있으니 접속 비밀번호를 꼭 설정하세요.")
    print(f"[INFO] 상담일지 실행: {url}  (이 창을 닫으면 프로그램이 종료됩니다)")
    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    app.run(host=host, port=port, debug=os.environ.get("COUNSEL_DEBUG") == "1", use_reloader=False)
