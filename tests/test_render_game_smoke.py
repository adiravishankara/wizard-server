"""Wire the jsdom app.js smoke into pytest."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SMOKE = ROOT / "tests" / "test_render_game_smoke.mjs"


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_render_game_round1_hand_and_bid_smoke():
    assert SMOKE.is_file()
    result = subprocess.run(
        ["node", str(SMOKE)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        env={**os.environ, "NODE_PATH": str(ROOT / "node_modules")},
    )
    if result.returncode != 0:
        sys.stdout.write(result.stdout)
        sys.stderr.write(result.stderr)
    assert result.returncode == 0, result.stderr or result.stdout
