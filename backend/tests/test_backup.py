"""Backup and restore. Uses a throwaway database so the shop data is left alone.

The shell scripts dump and restore the live `aiops` database. These tests use the
same pg_dump and pg_restore flags against a separate database, and they check that
restore.sh refuses to run unless RESTORE_CONFIRM=yes.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CHECK_DB = "aiops_backup_check"


def _docker(*args: str, input_bytes: bytes | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["docker", "compose", *args],
        cwd=ROOT,
        input=input_bytes,
        capture_output=True,
        check=False,
    )


def _psql(database: str, sql: str) -> str:
    result = _docker(
        "exec",
        "-T",
        "postgres",
        "psql",
        "-U",
        "postgres",
        "-d",
        database,
        "-v",
        "ON_ERROR_STOP=1",
        "-tA",
        "-c",
        sql,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).decode("utf-8", errors="replace")
        raise RuntimeError(detail)
    return result.stdout.decode("utf-8").strip()


@pytest.fixture
def check_database():
    probe = _docker("exec", "-T", "postgres", "pg_isready", "-U", "postgres")
    if probe.returncode != 0:
        pytest.skip("Postgres container is not running")
    _psql("postgres", f"DROP DATABASE IF EXISTS {CHECK_DB}")
    _psql("postgres", f"CREATE DATABASE {CHECK_DB}")
    try:
        yield CHECK_DB
    finally:
        _psql(
            "postgres",
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            f"WHERE datname = '{CHECK_DB}' AND pid <> pg_backend_pid()",
        )
        _psql("postgres", f"DROP DATABASE IF EXISTS {CHECK_DB}")


def test_custom_dump_restores_the_original_row(check_database: str, tmp_path: Path) -> None:
    _psql(
        check_database,
        "CREATE TABLE keepers (id int PRIMARY KEY, label text); "
        "INSERT INTO keepers (id, label) VALUES (1, 'original');",
    )
    dumped = _docker(
        "exec",
        "-T",
        "postgres",
        "pg_dump",
        "-U",
        "postgres",
        "-d",
        check_database,
        "-Fc",
    )
    assert dumped.returncode == 0, dumped.stderr.decode("utf-8", errors="replace")
    assert dumped.stdout.startswith(b"PGDMP")
    dump_path = tmp_path / "keepers.dump"
    dump_path.write_bytes(dumped.stdout)

    _psql(check_database, "UPDATE keepers SET label = 'changed' WHERE id = 1")
    assert _psql(check_database, "SELECT label FROM keepers WHERE id = 1") == "changed"

    restored = _docker(
        "exec",
        "-T",
        "postgres",
        "pg_restore",
        "-U",
        "postgres",
        "-d",
        check_database,
        "--clean",
        "--if-exists",
        "--no-owner",
        input_bytes=dump_path.read_bytes(),
    )
    assert restored.returncode == 0, restored.stderr.decode("utf-8", errors="replace")
    assert _psql(check_database, "SELECT label FROM keepers WHERE id = 1") == "original"


def _posix_shell() -> str | None:
    git = shutil.which("git")
    if git:
        bash = Path(git).resolve().parent.parent / "bin" / "bash.exe"
        if bash.exists():
            return str(bash)
    for candidate in (
        Path(r"C:\Program Files\Git\bin\bash.exe"),
        Path(r"C:\Program Files\Git\usr\bin\sh.exe"),
    ):
        if candidate.exists():
            return str(candidate)
    for name in ("bash", "sh"):
        found = shutil.which(name)
        if not found:
            continue
        probe = subprocess.run([found, "-c", "echo ok"], capture_output=True, text=True, check=False)
        if probe.returncode == 0 and "ok" in probe.stdout:
            return found
    return None


def test_restore_script_refuses_without_confirmation(tmp_path: Path) -> None:
    missing = tmp_path / "missing.dump"
    shell = _posix_shell()
    if shell:
        result = subprocess.run(
            [shell, str(ROOT / "scripts" / "restore.sh"), str(missing)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
    else:
        result = subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "-v",
                f"{ROOT}:/work",
                "postgres:16-alpine",
                "sh",
                "/work/scripts/restore.sh",
                "/tmp/missing.dump",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
    assert result.returncode == 1
    assert "RESTORE_CONFIRM=yes" in result.stdout + result.stderr
