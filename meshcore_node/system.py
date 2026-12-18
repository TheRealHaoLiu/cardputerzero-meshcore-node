"""Running the few fixed commands the helper needs. No shell, no caller-built command lines:
each action passes a literal argument list, and :class:`Runner` runs exactly that."""

import subprocess
from typing import List, Tuple


class Runner:
    def run(self, argv: List[str], stdin: str = "", timeout: float = 20.0) -> Tuple[int, str]:
        try:
            p = subprocess.run(argv, input=stdin or None, capture_output=True, text=True,
                               timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return 127, str(exc)
        return p.returncode, (p.stdout + p.stderr).strip()
