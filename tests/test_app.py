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
    m = re.search(r"/attachments/(\d+)\">(?:<svg.*?</svg>)?([^<]+)</a>", r.get_data(as_text=True), re.S)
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


# ---------------------------------------------------------------- 새 학년도 진급


def roster(sheets):
    wb = Workbook()
    wb.remove(wb.active)
    for title, names in sheets.items():
        ws = wb.create_sheet(title)
        for i, n in enumerate(names, 1):
            ws.append([i, n])
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def promote(client, sheets, year, assign=None):
    r = client.post("/students/promotion", data={"student_excel": (roster(sheets), "r.xlsx"), "new_year": str(year)},
                    content_type="multipart/form-data")
    token = re.search(r'name="token" value="([0-9a-f]+)"', r.get_data(as_text=True)).group(1)
    data = {"token": token, "new_year": str(year)}
    data.update(assign or {})
    return client.post("/students/promotion/apply", data=data, follow_redirects=True)


def test_promotion_keeps_history_and_graduates(client):
    # 다른 테스트와 섞이지 않도록 학년 7~9를 '1~3학년'처럼 쓰지 않고, 고유 이름 사용
    client.post("/students", data={"form_action": "import_excel", "student_excel": (roster({
        "1-5": ["진급가람"], "2-5": ["진급나래"], "3-5": ["졸업다온"],
    }), "a.xlsx")}, content_type="multipart/form-data")
    ids = {r["name"]: r["id"] for r in db_rows("SELECT id, name FROM students WHERE name IN ('진급가람','진급나래','졸업다온')")}
    client.post("/logs/new", data=log_payload(ids["진급나래"], date="2026-10-01"))

    promote(client, {"1-5": ["신입라온"], "2-5": ["진급가람"], "3-5": ["진급나래"]}, 2099)

    s = {r["name"]: r for r in db_rows("SELECT * FROM students WHERE name IN ('진급가람','진급나래','졸업다온','신입라온')")}
    assert (s["진급가람"]["grade"], s["진급가람"]["student_no"], s["진급가람"]["school_year"]) == ("2", "20501", "2099")
    assert (s["진급나래"]["grade"], s["진급나래"]["student_no"]) == ("3", "30501")
    assert s["졸업다온"]["status"] == "졸업" and s["졸업다온"]["student_no"].endswith("-30501")
    assert s["신입라온"]["student_no"] == "10501"
    # 기록은 같은 학생에게 남고, 상담 당시 학년(2학년)이 유지됨
    log = db_rows("SELECT student_id, grade_at FROM counsel_logs WHERE student_id = ?", (ids["진급나래"],))[0]
    assert log["grade_at"] == "2"
    assert any("before_promotion" in p.name for p in counsel.list_backup_files())


def test_promotion_same_name_choice(client):
    client.post("/students", data={"form_action": "import_excel", "student_excel": (roster({"1-6": ["동명이인", "동명이인"]}), "a.xlsx")},
                content_type="multipart/form-data")
    first, second = [r["id"] for r in db_rows("SELECT id FROM students WHERE name = '동명이인' ORDER BY student_no")]
    # 두 번째 학생(10602)이 2-7반, 첫 번째 학생(10601)이 2-6반이 되도록 교사가 직접 고름
    promote(client, {"2-6": ["동명이인"], "2-7": ["동명이인"]}, 2098, assign={"assign_1": str(second)})
    got = {r["id"]: r["student_no"] for r in db_rows("SELECT id, student_no FROM students WHERE name = '동명이인'")}
    assert got == {first: "20601", second: "20701"}


# ---------------------------------------------------------------- 백업 암호화 / 복원


def test_encrypted_backup_and_restore(client):
    sid = make_student(client, "90100", "복원대상")
    client.post("/logs/new", data=log_payload(sid, summary="복원될 기록"))
    client.post("/settings", data={"action": "set_backup_password", "backup_password": "secret12", "backup_password_confirm": "secret12"})
    try:
        backup = sorted(counsel.BACKUP_DIR.glob("*_enc.zip"))[-1]
        client.post(f"/students/{sid}/delete", data={"confirm_name": "복원대상"})
        assert not db_rows("SELECT id FROM students WHERE student_no = '90100'")

        r = client.post("/backup/restore", data={"filename": backup.name, "password": "wrong!"}, follow_redirects=True)
        assert "비밀번호가 맞지 않습니다" in r.get_data(as_text=True)
        assert not db_rows("SELECT id FROM students WHERE student_no = '90100'")

        client.post("/backup/restore", data={"filename": backup.name, "password": "secret12"})
        assert db_rows("SELECT summary FROM counsel_logs l JOIN students s ON s.id = l.student_id WHERE s.student_no = '90100'")[0]["summary"] == "복원될 기록"
    finally:
        client.post("/settings", data={"action": "clear_backup_password"})


def test_restore_rejects_path_traversal(client):
    import zipfile

    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.write(counsel.DB_PATH, "counsel.db")
        z.writestr("uploads/../../evil.txt", "x")
    buf.seek(0)
    r = client.post("/backup/restore", data={"backup_file": (buf, "evil.zip")}, content_type="multipart/form-data", follow_redirects=True)
    assert "허용되지 않는 항목" in r.get_data(as_text=True)
    assert not (Path(_TMP) / "evil.txt").exists()


def test_log_form_shows_inline_error(client):
    sid = make_student(client, "90020", "오류표시")
    data = log_payload(sid)
    data["summary"] = ""
    r = client.post("/logs/new", data=data)
    html = r.get_data(as_text=True)
    assert 'class="error-summary"' in html
    assert 'href="#f-summary"' in html
    assert re.search(r'id="f-summary"[^>]*aria-invalid="true"', html)
    assert 'id="err-summary"' in html
    # 학생이 없으면 학생 칸에 오류가 붙는다
    data = log_payload(sid)
    data["student_id"] = ""
    html = client.post("/logs/new", data=data).get_data(as_text=True)
    assert 'data-invalid="1"' in html and 'href="#student-input"' in html


def test_pages_have_one_h1_and_skip_link(client):
    sid = make_student(client, "90021", "제목확인")
    for url in ["/", "/students", "/schedule", "/stats", "/settings", f"/students/{sid}", "/logs/new", "/settings/counsel-types"]:
        html = client.get(url).get_data(as_text=True)
        assert html.count("<h1") == 1, url
        assert 'href="#main"' in html and 'id="main"' in html, url
