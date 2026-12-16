"""기본 동작 테스트. 실행: python -m pytest -q"""
from __future__ import annotations

import os
import re
import sys
import tempfile
from io import BytesIO
from pathlib import Path

import pytest

# 실제 data/ 폴더를 건드리지 않도록 임시 폴더를 쓴다(app import 전에 설정해야 함)
_TMP = tempfile.mkdtemp(prefix="counsel-test-")
os.environ["COUNSEL_DATA_DIR"] = _TMP
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app as counsel  # noqa: E402
from openpyxl import Workbook  # noqa: E402


@pytest.fixture()
def client():
    counsel.app.config["TESTING"] = True
    counsel.app.config["CSRF_DISABLED"] = True
    with counsel.app.test_client() as c:
        yield c


def db_rows(sql, params=()):
    with counsel.app.test_request_context():
        from flask import g

        g.db = counsel.get_db()
        return [dict(r) for r in counsel.query_db(sql, params)]


def make_student(client, no, name, grade="1", class_no="1"):
    client.post("/students", data={"form_action": "manual", "student_no": no, "name": name, "grade": grade, "class_no": class_no})
    return db_rows("SELECT id FROM students WHERE student_no = ?", (no,))[0]["id"]


def log_payload(student_id, **extra):
    data = {
        "student_id": str(student_id),
        "date": "2026-05-04",
        "type": "진로",
        "summary": "진로 고민",
        "detail": "",
        "action_plan": "",
        "main_category": "상담",
        "sub_category": "개인상담",
        "media_type": "면담",
        "counsel_period": "",
        "duration_minutes": "",
        "next_date": "",
    }
    data.update(extra)
    return data


def test_all_pages_render(client):
    sid = make_student(client, "90001", "화면테스트")
    for path in ["/", "/students", "/schedule", "/stats", "/settings", "/settings/ai",
                 "/settings/counsel-types", "/logs/new", f"/students/{sid}", "/api/students"]:
        assert client.get(path).status_code == 200, path


def test_csrf_blocks_post_without_token():
    counsel.app.config["CSRF_DISABLED"] = False
    try:
        c = counsel.app.test_client()
        c.get("/")
        r = c.post("/students", data={"form_action": "manual", "student_no": "90002", "name": "공격"})
        assert r.status_code == 302
        assert not db_rows("SELECT id FROM students WHERE student_no = '90002'")
    finally:
        counsel.app.config["CSRF_DISABLED"] = True


def test_quick_log_uses_today_and_defaults(client):
    sid = make_student(client, "90003", "빠른기록")
    client.post("/logs/new", data=log_payload(sid, media_type="전화", duration_minutes="30"))
    client.post("/logs/quick", data={"student_id": sid, "type": "학업", "summary": "한 줄"})
    row = db_rows("SELECT * FROM counsel_logs WHERE student_id = ? AND summary = '한 줄'", (sid,))[0]
    assert row["date"] == counsel.today().isoformat()
    assert row["media_type"] == "전화"  # 지난번 값 기억
    assert row["duration_minutes"] == 30


def test_followup_schedule_follows_log_edits(client):
    sid = make_student(client, "90004", "후속일정")
    client.post("/logs/new", data=log_payload(sid, next_date="2026-05-11"))
    log_id = db_rows("SELECT id FROM counsel_logs WHERE student_id = ?", (sid,))[0]["id"]
    sched = db_rows("SELECT * FROM counsel_schedules WHERE source_log_id = ?", (log_id,))
    assert [s["schedule_date"] for s in sched] == ["2026-05-11"]

    client.post(f"/logs/{log_id}/edit", data=log_payload(sid, next_date="2026-05-18"))
    sched = db_rows("SELECT * FROM counsel_schedules WHERE source_log_id = ?", (log_id,))
    assert [s["schedule_date"] for s in sched] == ["2026-05-18"]

    client.post(f"/logs/{log_id}/edit", data=log_payload(sid, next_date=""))
    assert not db_rows("SELECT * FROM counsel_schedules WHERE source_log_id = ?", (log_id,))


def test_logging_from_schedule_marks_done_and_delete_reverts(client):
    sid = make_student(client, "90005", "일정연결")
    client.post("/schedule", data={"student_id": sid, "schedule_date": "2026-05-04", "title": ""})
    sched_id = db_rows("SELECT id FROM counsel_schedules WHERE student_id = ?", (sid,))[0]["id"]
    client.post("/logs/new", data=log_payload(sid, schedule_id=str(sched_id)))
    assert db_rows("SELECT status FROM counsel_schedules WHERE id = ?", (sched_id,))[0]["status"] == "done"
    log_id = db_rows("SELECT id FROM counsel_logs WHERE student_id = ?", (sid,))[0]["id"]
    client.post(f"/logs/{log_id}/delete")
    assert db_rows("SELECT status FROM counsel_schedules WHERE id = ?", (sched_id,))[0]["status"] == "planned"


def test_excel_import_does_not_overwrite_other_student(client):
    sid = make_student(client, "30101", "기존학생", grade="3", class_no="1")
    client.post("/logs/new", data=log_payload(sid))

    wb = Workbook()
    ws = wb.active
    ws.title = "3-1"
    ws.append(["담임: 김선생"])
    ws.append(["번호", "이름"])
    ws.append([1, "새로운학생"])  # 같은 학번 30101, 다른 이름
    ws.append([2, "둘째학생"])
    wb.create_sheet("안내문")
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    r = client.post("/students", data={"form_action": "import_excel", "student_excel": (buf, "a.xlsx")},
                    content_type="multipart/form-data", follow_redirects=True)
    assert "덮어쓰지 않았습니다" in r.get_data(as_text=True)
    assert db_rows("SELECT name FROM students WHERE id = ?", (sid,))[0]["name"] == "기존학생"
    assert db_rows("SELECT name, homeroom_teacher FROM students WHERE student_no = '30102'")[0] == {"name": "둘째학생", "homeroom_teacher": "김선생"}


def test_attachment_keeps_korean_name(client):
    sid = make_student(client, "90006", "첨부")
    data = log_payload(sid)
    data["attachments"] = (BytesIO(b"x"), "상담자료.hwp")
    r = client.post("/logs/new", data=data, content_type="multipart/form-data", follow_redirects=True)
    m = re.search(r"/attachments/(\d+)\">📎 ([^<]+)", r.get_data(as_text=True))
    assert m and m.group(2) == "상담자료.hwp"
    d = client.get(f"/attachments/{m.group(1)}")
    assert "%EC%83%81%EB%8B%B4" in d.headers["Content-Disposition"]


def test_ai_context_masks_names_and_phones(client):
    sid = make_student(client, "90007", "홍길동")
    make_student(client, "90008", "김철수")
    client.post("/logs/new", data=log_payload(sid, detail="길동이는 철수와 다툼. 홍길동 어머니 010-1234-5678"))
    r = client.get(f"/students/{sid}/ai/preview").get_json()
    text = r["result"]
    assert "길동" not in text and "철수" not in text and "1234" not in text
    assert "[학생]" in text and "[다른학생]" in text and "[연락처]" in text


def test_password_lock():
    c = counsel.app.test_client()
    counsel.app.config["CSRF_DISABLED"] = True
    c.post("/settings", data={"action": "set_password", "new_password": "abcd", "new_password_confirm": "abcd"})
    try:
        anon = counsel.app.test_client()
        assert anon.get("/").status_code == 302
        assert anon.get("/api/students").status_code == 401
        assert anon.post("/login", data={"password": "wrong"}).status_code == 200
        assert anon.post("/login", data={"password": "abcd"}).status_code == 302
        assert anon.get("/").status_code == 200
    finally:
        c.post("/settings", data={"action": "clear_password", "current_password": "abcd"})


def test_school_year():
    assert counsel.school_year_of("2027-02-10") == 2026
    assert counsel.school_year_of("2026-03-02") == 2026
