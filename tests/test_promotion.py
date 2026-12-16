import io
import sqlite3

from openpyxl import Workbook

from conftest import csrf_from


def roster(sheets):
    wb = Workbook()
    wb.remove(wb.active)
    for title, rows in sheets.items():
        ws = wb.create_sheet(title)
        ws.append(["번호", "이름"])
        for no, name in rows:
            ws.append([no, name])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def db(mod):
    conn = sqlite3.connect(mod.DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def upload(client, url, sheets, **extra):
    data = {"student_excel": (roster(sheets), "r.xlsx"), "_csrf": client.csrf, **extra}
    return client.post(url, data=data, content_type="multipart/form-data")


def test_import_does_not_overwrite_different_name(unlocked, app_module):
    upload(unlocked, "/students", {"1-1": [(1, "홍길동")]}, form_action="import_excel")
    resp = upload(unlocked, "/students", {"1-1": [(1, "김철수")]}, form_action="import_excel")
    assert resp.status_code == 302
    names = [r["name"] for r in db(app_module).execute("SELECT name FROM students")]
    assert names == ["홍길동"]


def test_promotion_moves_students_and_keeps_log_class(unlocked, app_module):
    mod = app_module
    upload(unlocked, "/students", {"1-1": [(1, "홍길동")], "3-2": [(5, "이졸업")]}, form_action="import_excel")
    conn = db(mod)
    sid = conn.execute("SELECT id FROM students WHERE name='홍길동'").fetchone()["id"]
    conn.execute(
        "INSERT INTO counsel_logs(student_id, date, type, summary, created_at) VALUES (?, '2025-05-01', '진로', '첫 상담', '2025-05-01')",
        (sid,),
    )
    conn.commit()

    resp = upload(unlocked, "/students/promotion", {"2-3": [(7, "홍길동")], "1-1": [(1, "새학생")]}, new_year="2099")
    html = resp.get_data(as_text=True)
    assert "진급 미리보기" in html
    token = csrf_from(html)
    import re
    promo_token = re.search(r'name="token" value="([0-9a-f]+)"', html).group(1)
    resp = unlocked.post("/students/promotion/apply", data={"token": promo_token, "new_year": "2099", "_csrf": token})
    assert resp.status_code == 302

    conn = db(mod)
    hong = conn.execute("SELECT * FROM students WHERE id = ?", (sid,)).fetchone()
    assert (hong["student_no"], hong["grade"], hong["class_no"], hong["school_year"]) == ("20307", "2", "3", "2099")
    grad = conn.execute("SELECT * FROM students WHERE name='이졸업'").fetchone()
    assert grad["status"] == "졸업" and grad["student_no"].endswith("-30205")
    new = conn.execute("SELECT * FROM students WHERE name='새학생'").fetchone()
    assert new["student_no"] == "10101"
    log = conn.execute("SELECT grade_at, class_no_at, class_name_at FROM counsel_logs").fetchone()
    assert (log["grade_at"], log["class_no_at"]) == ("1", "1")
    # 졸업생은 기본 학생 목록에서 빠진다
    assert "이졸업" not in unlocked.get("/students").get_data(as_text=True)
    assert "이졸업" in unlocked.get("/students?status=졸업").get_data(as_text=True)


def test_ai_masking_uses_registered_names(app_module):
    mod = app_module
    out = mod.anonymize_text_for_ai(
        "홍길동이 김철수와 다툼. 길동 어머니 010-1234-5678 연락. 담임 박선생 상담.",
        mod.name_variants("홍길동"), mod.name_variants("김철수"), ["박선생"],
    )
    assert "홍길동" not in out and "길동" not in out and "김철수" not in out and "박선생" not in out
    assert "010" not in out and "[연락처]" in out
