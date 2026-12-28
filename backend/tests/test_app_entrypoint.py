"""Import the real API in a fresh process without pytest's backend path injection."""
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("directory,module", [(ROOT, "backend.app.main"), (ROOT / "backend", "app.main")])
def test_api_entrypoint_loads_it_battle_without_pythonpath(directory, module):
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    # conftest provides fake OAuth/DB settings. Import only; no lifespan, OAuth,
    # or DB connection is started in this subprocess.
    code = f"from {module} import app\n" + """
import asyncio
import httpx

async def probe():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        response = await client.get('/api/gamezone/it-quiz/config')
        assert response.status_code == 401, response.status_code

asyncio.run(probe())
"""
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=directory, env=env,
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
