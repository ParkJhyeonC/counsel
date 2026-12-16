import io
import sqlite3
import zipfile

import pytest


def add_student(mod, no="10101", name="홍길동"):
    conn = sqlite3.connect(mod.DB_PATH)
    conn.execute("INSERT INTO students(student_no, name) VALUES (?, ?)", (no, name))
    conn.commit()
    conn.close()


def student_names(mod):
    conn = sqlite3.connect(mod.DB_PATH)
    names = [r[0] for r in conn.execute("SELECT name FROM students ORDER BY id")]
    conn.close()
    return names


class Upload:
    def __init__(self, data):
        self.data = data

    def save(self, path):
        open(path, "wb").write(self.data)


def test_backup_roundtrip(app_module):
    mod = app_module
    add_student(mod)
    name = mod.create_backup_archive("manual")
    data = (mod.BACKUP_DIR / name).read_bytes()
    add_student(mod, "10102", "김철수")
    mod.restore_backup_archive(Upload(data))
    assert student_names(mod) == ["홍길동"]


def test_encrypted_backup_never_leaves_plain_zip(app_module, monkeypatch):
    mod = app_module
    monkeypatch.setenv("COUNSELOG_BACKUP_PASSPHRASE", "비밀문구")
    add_student(mod)
    name = mod.create_backup_archive("manual")
    assert name.endswith(".zip.enc")
    assert not list(mod.BACKUP_DIR.glob("*.zip"))
    data = (mod.BACKUP_DIR / name).read_bytes()
    with pytest.raises(ValueError):
        mod.restore_backup_archive(Upload(data), backup_passphrase="틀린암호")
    mod.restore_backup_archive(Upload(data))
    assert student_names(mod) == ["홍길동"]


def test_corrupt_db_in_backup_is_rejected(app_module):
    mod = app_module
    add_student(mod)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("counsel.db", b"not a database" * 100)
    with pytest.raises(ValueError):
        mod.restore_backup_archive(Upload(buf.getvalue()))
    assert student_names(mod) == ["홍길동"]


def test_path_traversal_rejected(app_module):
    mod = app_module
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../evil.txt", b"x")
        zf.writestr("counsel.db", b"x")
    with pytest.raises(ValueError):
        mod.restore_backup_archive(Upload(buf.getvalue()))
