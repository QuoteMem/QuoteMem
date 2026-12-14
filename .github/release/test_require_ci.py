"""Release CI must come from the exact commit being published."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("require_ci.sh")
SHA = "a" * 40


class RequireCITest(unittest.TestCase):
    def test_release_requires_successful_main_ci(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            gh = Path(directory) / "gh"
            gh.write_text(
                "#!/bin/bash\n"
                '[[ "$*" == *"event=push&branch=main&head_sha=$SHA&status=success"* ]] || exit 2\n'
                'printf "%s\\n" "$REPORTED"\n'
            )
            gh.chmod(0o700)
            for reported, code in [(SHA, 0), ("b" * 40, 1), ("", 1)]:
                with self.subTest(reported=reported):
                    result = subprocess.run(
                        ["bash", str(SCRIPT)], capture_output=True, text=True, check=False,
                        env={**os.environ, "PATH": f"{directory}:{os.environ['PATH']}",
                             "GITHUB_REPOSITORY": "example/project", "SHA": SHA,
                             "REPORTED": reported},
                    )
                    self.assertEqual(result.returncode, code, result.stdout + result.stderr)
