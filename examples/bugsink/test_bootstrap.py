"""Isolated bootstrap checks: python -m unittest discover -s examples/bugsink."""

import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).with_name("bootstrap.sh")


class BootstrapTests(unittest.TestCase):
    def test_shell_syntax(self):
        for shell in ("sh", "bash"):
            with self.subTest(shell=shell):
                subprocess.run(
                    [shell, "-n", str(SCRIPT)], capture_output=True, check=True
                )

    def test_private_secrets_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as home:
            environment = {**os.environ, "HOME": home}
            result = subprocess.run(
                ["sh", str(SCRIPT)], env=environment, capture_output=True, check=True
            )
            directory = Path(home) / ".config/21id-bugsink"
            file = directory / "bootstrap.env"
            original = file.read_bytes()
            values = dict(line.split("=", 1) for line in original.decode().splitlines())
            self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600)
            self.assertRegex(values["BUGSINK_SECRET_KEY"], r"^[0-9a-f]{64}$")
            self.assertRegex(values["BUGSINK_DB_PASSWORD"], r"^[0-9a-f]{64}$")
            self.assertRegex(
                values["BUGSINK_CREATE_SUPERUSER"],
                r"^alex@sayfi\.uz:[0-9a-f]{48}$",
            )
            for value in values.values():
                self.assertNotIn(value.encode(), result.stdout + result.stderr)
            repeated = subprocess.run(
                ["sh", str(SCRIPT)], env=environment, capture_output=True, check=False
            )
            self.assertNotEqual(repeated.returncode, 0)
            self.assertEqual(file.read_bytes(), original)

    def test_existing_file_symlink_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as home:
            root = Path(home)
            directory = root / ".config/21id-bugsink"
            directory.mkdir(parents=True)
            target = root / "existing.env"
            original = b"synthetic-existing-credentials\n"
            target.write_bytes(original)
            file = directory / "bootstrap.env"
            file.symlink_to(target)
            result = subprocess.run(
                ["sh", str(SCRIPT)],
                env={**os.environ, "HOME": home},
                capture_output=True,
                check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertTrue(file.is_symlink())
            self.assertEqual(target.read_bytes(), original)

    def test_symlinked_directory_does_not_receive_secrets(self):
        with tempfile.TemporaryDirectory() as home:
            root = Path(home)
            (root / ".config").mkdir()
            target = root / "untrusted"
            target.mkdir()
            (root / ".config/21id-bugsink").symlink_to(target, target_is_directory=True)
            result = subprocess.run(
                ["sh", str(SCRIPT)],
                env={**os.environ, "HOME": home},
                capture_output=True,
                check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse((target / "bootstrap.env").exists())
