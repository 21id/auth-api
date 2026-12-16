"""Isolated bootstrap checks: uv run pytest examples/bugsink/test_bootstrap.py."""

# These standalone tests live outside the configured tests/** lint exclusions.
# ruff: noqa: S101, PLR2004

import os
import re
import stat
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).with_name("bootstrap.sh")


def test_shell_syntax() -> None:
    for shell in ("/bin/sh", "/bin/bash"):
        # Both executables are constant OS paths; SCRIPT is the controlled local fixture.
        subprocess.run(  # noqa: S603
            [shell, "-n", str(SCRIPT)], capture_output=True, check=True
        )


def test_private_secrets_and_no_overwrite(tmp_path: Path) -> None:
    environment = {**os.environ, "HOME": str(tmp_path)}
    # Constant OS executable and controlled local bootstrap script; no shell expansion.
    result = subprocess.run(  # noqa: S603
        ["/bin/sh", str(SCRIPT)], env=environment, capture_output=True, check=True
    )
    directory = tmp_path / ".config/21id-bugsink"
    file = directory / "bootstrap.env"
    original = file.read_bytes()
    values = dict(line.split("=", 1) for line in original.decode().splitlines())
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert stat.S_IMODE(file.stat().st_mode) == 0o600
    assert re.fullmatch(r"[0-9a-f]{64}", values["BUGSINK_SECRET_KEY"]) is not None
    assert re.fullmatch(r"[0-9a-f]{64}", values["BUGSINK_DB_PASSWORD"]) is not None
    assert (
        re.fullmatch(r"alex@sayfi\.uz:[0-9a-f]{48}", values["BUGSINK_CREATE_SUPERUSER"]) is not None
    )
    for value in values.values():
        assert value.encode() not in result.stdout + result.stderr
    # Constant OS executable and controlled local bootstrap script; no shell expansion.
    repeated = subprocess.run(  # noqa: S603
        ["/bin/sh", str(SCRIPT)], env=environment, capture_output=True, check=False
    )
    assert repeated.returncode != 0
    assert file.read_bytes() == original


def test_existing_file_symlink_is_not_overwritten(tmp_path: Path) -> None:
    directory = tmp_path / ".config/21id-bugsink"
    directory.mkdir(parents=True)
    target = tmp_path / "existing.env"
    original = b"synthetic-existing-credentials\n"
    target.write_bytes(original)
    file = directory / "bootstrap.env"
    file.symlink_to(target)
    # Constant OS executable and controlled local bootstrap script; no shell expansion.
    result = subprocess.run(  # noqa: S603
        ["/bin/sh", str(SCRIPT)],
        env={**os.environ, "HOME": str(tmp_path)},
        capture_output=True,
        check=False,
    )
    assert result.returncode != 0
    assert file.is_symlink()
    assert target.read_bytes() == original


def test_symlinked_directory_does_not_receive_secrets(tmp_path: Path) -> None:
    (tmp_path / ".config").mkdir()
    target = tmp_path / "untrusted"
    target.mkdir()
    (tmp_path / ".config/21id-bugsink").symlink_to(target, target_is_directory=True)
    # Constant OS executable and controlled local bootstrap script; no shell expansion.
    result = subprocess.run(  # noqa: S603
        ["/bin/sh", str(SCRIPT)],
        env={**os.environ, "HOME": str(tmp_path)},
        capture_output=True,
        check=False,
    )
    assert result.returncode != 0
    assert not (target / "bootstrap.env").exists()
