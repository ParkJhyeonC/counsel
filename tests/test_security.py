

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
    assert "방금 누구와 상담했나요" in html and "홍길동" in html and "오늘 흐름" in html
    # 칩에 없는 학생은 '다른 학생'(student_id_other)으로 고른다
    resp = unlocked.post("/logs/new", data={
        "student_id": "", "student_id_other": str(sid), "date": "2026-03-05", "type": "진로", "summary": "진로 고민",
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


def test_new_frame_screens(unlocked, app_module):
    import sqlite3
    conn = sqlite3.connect(app_module.DB_PATH)
    conn.execute("INSERT INTO students(student_no, name, grade, class_no, class_name) VALUES ('10101','홍길동','1','1','1-1')")
    conn.execute("INSERT INTO students(student_no, name, grade, class_no, class_name) VALUES ('10102','김영희','1','1','1-1')")
    conn.commit()
    sid = conn.execute("SELECT id FROM students WHERE name = '홍길동'").fetchone()[0]
    conn.execute(
        "INSERT INTO counsel_logs(student_id, date, type, summary, action_plan, created_at) VALUES (?, '2026-03-05', '진로', '진로 고민', '계획표 쓰기', '2026-03-05T10:00:00')",
        (sid,),
    )
    conn.execute(
        "INSERT INTO counsel_schedules(student_id, schedule_date, schedule_time, title, status, created_at) VALUES (?, '2026-03-04', '3교시', '첫 상담', 'planned', '2026-03-01T00:00:00')",
        (sid,),
    )
    conn.commit()

    # 어디서든 학생 찾기: 재학생만, 가짜 NEIS 학생은 빼고
    data = unlocked.get("/students/lookup.json").get_json()
    assert {s["name"] for s in data} == {"홍길동", "김영희"}

    # 기록 쓰기 오른쪽: 지난 기록과 실천 계획
    recent = unlocked.get(f"/students/{sid}/recent-logs.json").get_json()
    assert recent["total"] == 1 and recent["logs"][0]["plan"] == "계획표 쓰기"
    log_id = recent["logs"][0]["id"]
    assert unlocked.get(f"/students/{sid}/recent-logs.json?exclude={log_id}").get_json()["logs"] == []

    # 학생 화면: 같은 반 명단과 월별 기록
    html = unlocked.get(f"/students/{sid}").get_data(as_text=True)
    assert "김영희" in html and "2026년 3월" in html and "계획표 쓰기" in html

    # 학생 목록: 첫 반을 기본으로
    html = unlocked.get("/students").get_data(as_text=True)
    assert 'aria-current="page"' in html and "1-1" in html

    # 일정: 주간 교시표에 지난 일정이 '기록 안 됨'으로
    html = unlocked.get("/schedule?date=2026-03-04").get_data(as_text=True)
    assert "day-cards" in html and "기록 전" in html and "첫 상담" in html
    html = unlocked.get("/schedule?date=2026-03-05&slot=2교시").get_data(as_text=True)
    assert 'value="2교시" selected' in html
    month_html = unlocked.get("/schedule?view=month").get_data(as_text=True)
    assert "mc-grid" in month_html and "학년도" in month_html

    # 백업은 설정으로 옮김
    assert "지금 백업 만들기" in unlocked.get("/settings/backup").get_data(as_text=True)


def test_logs_without_schedule_show_in_schedule(unlocked, app_module):
    import sqlite3
    conn = sqlite3.connect(app_module.DB_PATH)
    conn.execute("INSERT INTO students(student_no, name, grade, class_no, class_name) VALUES ('10101','홍길동','1','1','1-1')")
    conn.execute("INSERT INTO students(student_no, name, grade, class_no, class_name) VALUES ('10102','김영희','1','1','1-1')")
    conn.commit()
    hong, kim = [r[0] for r in conn.execute("SELECT id FROM students ORDER BY id")]
    conn.execute(
        "INSERT INTO counsel_schedules(student_id, schedule_date, schedule_time, title, status, created_at) VALUES (?, '2026-03-04', '3교시', '예약 상담', 'planned', '2026-03-01T00:00:00')",
        (kim,),
    )
    conn.commit()
    base = {"type": "진로", "main_category": "상담", "sub_category": "개인상담", "media_type": "면담", "_csrf": unlocked.csrf}
    # 일정 없이 바로 쓴 기록
    unlocked.post("/logs/new", data={**base, "student_id": str(hong), "date": "2026-03-04", "summary": "복도에서 만난 상담", "counsel_period": "점심시간"})
    # 같은 날 예정 일정이 있는 학생: 일정에서 들어오지 않아도 그 일정이 완료 처리됨
    unlocked.post("/logs/new", data={**base, "student_id": str(kim), "date": "2026-03-04", "summary": "예약대로 만남"})
    assert conn.execute("SELECT status FROM counsel_schedules").fetchone()[0] == "done"

    week = unlocked.get("/schedule?date=2026-03-04").get_data(as_text=True)
    assert "복도에서 만난 상담" in week and "예약 상담" in week
    assert "예약대로 만남" not in week  # 일정으로 이미 보이므로 두 번 나오지 않음
    day = unlocked.get("/schedule?date=2026-03-04").get_data(as_text=True)
    assert "기록함 · 일정 없이" in day
    month = unlocked.get("/schedule?view=month&month=2026-03&date=2026-03-04").get_data(as_text=True)
    assert "홍길동 · 복도에서 만난 상담" in month
    # 같은 학생이 같은 날 일정 기록 뒤에 한 번 더 상담해도 두 번째 기록은 따로 보임
    unlocked.post("/logs/new", data={**base, "student_id": str(kim), "date": "2026-03-04", "summary": "방과후 다시 찾아옴"})
    week = unlocked.get("/schedule?date=2026-03-04").get_data(as_text=True)
    assert "방과후 다시 찾아옴" in week and "예약대로 만남" not in week


def test_student_timeline_order_toggle(unlocked, app_module):
    import sqlite3
    conn = sqlite3.connect(app_module.DB_PATH)
    conn.execute("INSERT INTO students(student_no, name, grade, class_no, class_name) VALUES ('10101','홍길동','1','1','1-1')")
    conn.commit()
    sid = conn.execute("SELECT id FROM students").fetchone()[0]
    base = {"student_id": str(sid), "type": "진로", "main_category": "상담", "sub_category": "개인상담", "media_type": "면담", "_csrf": unlocked.csrf}
    for d, summary in [("2026-04-10", "둘째 만남"), ("2026-03-05", "첫 만남"), ("2026-05-01", "셋째 만남")]:
        unlocked.post("/logs/new", data={**base, "date": d, "summary": summary})
    html = unlocked.get(f"/students/{sid}").get_data(as_text=True)
    assert html.index("첫 만남") < html.index("둘째 만남") < html.index("셋째 만남")
    html = unlocked.get(f"/students/{sid}?order=desc").get_data(as_text=True)
    assert html.index("셋째 만남") < html.index("둘째 만남") < html.index("첫 만남")
    # 고른 순서는 기억됨
    html = unlocked.get(f"/students/{sid}").get_data(as_text=True)
    assert html.index("셋째 만남") < html.index("첫 만남")


def test_claude_provider_settings_and_request(unlocked, app_module, monkeypatch):
    resp = unlocked.post("/settings/ai", data={"action": "save_claude", "claude_api_key": "sk-ant-test-1234", "claude_model": "claude-sonnet-5-5", "_csrf": unlocked.csrf})
    assert resp.status_code == 302
    unlocked.post("/settings/ai", data={"action": "set_provider", "provider": "claude", "_csrf": unlocked.csrf})
    html = unlocked.get("/settings/ai").get_data(as_text=True)
    assert "Claude API 키 등록" in html and "1234" in html and "sk-ant-test" not in html
    assert 'value="claude-sonnet-5-5" selected' in html

    calls = {}

    class FakeBlock:
        type = "text"
        text = "1) 핵심문제 ..."

    class FakeResponse:
        stop_reason = "end_turn"
        content = [FakeBlock()]

    class FakeMessages:
        def create(self, **kwargs):
            calls.update(kwargs)
            return FakeResponse()

    class FakeBeta:
        messages = FakeMessages()

    class FakeClient:
        beta = FakeBeta()
        messages = FakeMessages()

    import anthropic
    monkeypatch.setattr(app_module, "_claude_client", lambda key: (anthropic, FakeClient()))

    import sqlite3
    conn = sqlite3.connect(app_module.DB_PATH)
    conn.execute("INSERT INTO students(student_no, name, grade, class_no, class_name) VALUES ('10101','홍길동','1','1','1-1')")
    conn.commit()
    sid = conn.execute("SELECT id FROM students").fetchone()[0]
    unlocked.post("/logs/new", data={"student_id": str(sid), "date": "2026-03-05", "type": "진로", "summary": "홍길동과 진로 고민",
                                     "main_category": "상담", "sub_category": "개인상담", "media_type": "면담", "_csrf": unlocked.csrf})
    resp = unlocked.post(f"/students/{sid}/ai/case-conceptualization", json={"theory": "integrative"}, headers={"X-CSRF-Token": unlocked.csrf})
    data = resp.get_json()
    assert data["ok"] and data["result"].startswith("1) 핵심문제")
    assert calls["model"] == "claude-sonnet-5-5"
    assert calls["fallbacks"] == "default"
    sent = calls["messages"][0]["content"]
    assert "홍길동" not in sent and "길동" not in sent
