

def test_secret_key_is_random_and_persisted(app_module, tmp_path):
    assert app_module.app.secret_key != "dev-secret-key"
    assert len(app_module.app.secret_key) >= 32
    assert (tmp_path / "data" / ".secret_key").read_text().strip() == app_module.app.secret_key


def test_post_without_csrf_is_rejected(unlocked):
    resp = unlocked.post("/students", data={"student_no": "10101", "name": "홍길동"})
    assert resp.status_code == 302
    html = unlocked.get("/students").get_data(as_text=True)
    assert "홍길동" not in html


def test_forms_get_csrf_field(unlocked):
    html = unlocked.get("/students").get_data(as_text=True)
    assert 'name="_csrf"' in html


def test_fetch_post_needs_header(unlocked):
    resp = unlocked.post("/lock/now", headers={"X-CSRF-Token": "wrong"})
    assert resp.status_code == 400
    resp = unlocked.post("/lock/now", headers={"X-CSRF-Token": unlocked.csrf})
    assert resp.status_code == 302


def test_forwarded_for_header_cannot_fake_local(client):
    resp = client.get("/setup/security", environ_base={"REMOTE_ADDR": "10.0.0.5"}, headers={"X-Forwarded-For": "127.0.0.1"})
    assert resp.status_code == 403


def test_remote_client_must_unlock_even_when_local_unlocked(unlocked):
    resp = unlocked.get("/students", environ_base={"REMOTE_ADDR": "10.0.0.5"})
    assert resp.status_code == 302 and "/lock" in resp.headers["Location"]


def test_unlock_rate_limited(unlocked):
    unlocked.post("/lock/now", data={"_csrf": unlocked.csrf})
    for _ in range(5):
        unlocked.post("/lock", data={"password": "nope", "_csrf": unlocked.csrf})
    resp = unlocked.post("/lock", data={"password": "pass1234", "_csrf": unlocked.csrf}, follow_redirects=True)
    assert "다시 시도" in resp.get_data(as_text=True)


def test_debug_off_by_default():
    import pathlib
    src = (pathlib.Path(__file__).resolve().parents[1] / "app.py").read_text(encoding="utf-8")
    assert 'os.environ.get("FLASK_DEBUG", "0")' in src


def test_pages_have_one_h1_and_skip_link(unlocked):
    for url in ["/", "/students", "/logs", "/logs/new", "/schedule", "/stats", "/absence", "/settings/school", "/notifications"]:
        html = unlocked.get(url).get_data(as_text=True)
        assert html.count("<h1") == 1, url
        assert 'class="skip-link"' in html, url


def test_quick_log_from_home(unlocked, app_module):
    import sqlite3
    conn = sqlite3.connect(app_module.DB_PATH)
    conn.execute("INSERT INTO students(student_no, name, grade, class_no, class_name) VALUES ('10101','홍길동','1','1','1-1')")
    conn.commit()
    sid = conn.execute("SELECT id FROM students").fetchone()[0]
    html = unlocked.get("/").get_data(as_text=True)
    assert "빠른 상담 기록" in html and "홍길동" in html
    resp = unlocked.post("/logs/new", data={
        "student_id": str(sid), "date": "2026-03-05", "type": "진로", "summary": "진로 고민",
        "main_category": "상담", "sub_category": "개인상담", "media_type": "면담", "_csrf": unlocked.csrf,
    })
    assert resp.status_code == 302
    row = sqlite3.connect(app_module.DB_PATH).execute("SELECT summary, class_name_at FROM counsel_logs").fetchone()
    assert row == ("진로 고민", "1-1")


def test_log_form_server_errors_keep_input(unlocked):
    resp = unlocked.post("/logs/new", data={"date": "2026-03-05", "summary": "", "detail": "적어 둔 내용", "duration_minutes": "abc", "_csrf": unlocked.csrf})
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert "data-server-errors" in html and "student_id" in html and "duration_minutes" in html
    import html as html_lib
    import json
    import re
    posted = json.loads(html_lib.unescape(re.search(r'data-posted="([^"]*)"', html).group(1)))
    assert posted["detail"] == "적어 둔 내용"  # 입력한 내용이 사라지지 않음
