import importlib
import os
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture()
def app_module(tmp_path, monkeypatch):
    monkeypatch.setenv("COUNSELOG_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("SECRET_KEY", raising=False)
    sys.modules.pop("app", None)
    module = importlib.import_module("app")
    module.app.config["TESTING"] = True
    module.LOGIN_FAILURES.clear()
    yield module
    sys.modules.pop("app", None)


def csrf_from(html: str) -> str:
    match = re.search(r'name="_csrf" value="([^"]+)"', html) or re.search(r'name="csrf-token" content="([^"]+)"', html)
    assert match, "CSRF 토큰을 찾지 못했습니다"
    return match.group(1)


@pytest.fixture()
def client(app_module):
    return app_module.app.test_client()


@pytest.fixture()
def unlocked(client):
    """보안 설정을 마치고 잠금이 풀린 상태의 클라이언트."""
    html = client.get("/setup/security").get_data(as_text=True)
    token = csrf_from(html)
    resp = client.post(
        "/setup/security",
        data={"password": "pass1234", "password_confirm": "pass1234", "reset_phone": "01012345678", "_csrf": token},
    )
    assert resp.status_code == 302
    client.csrf = csrf_from(client.get("/").get_data(as_text=True))
    return client
