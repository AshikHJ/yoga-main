"""
Pytest Session Isolation Configuration.
Guarantees the automated test suite ALWAYS runs against an isolated temporary SQLite
database and NEVER connects to or mutates the live Supabase PostgreSQL database
configured in .env.
"""

import atexit
import os
import shutil
import tempfile
from pathlib import Path

# Set BEFORE config.settings runs load_dotenv() so .env live Supabase credentials
# are never activated inside pytest.
os.environ["DATABASE_URL"] = ""
os.environ["REQUIRE_POSTGRES"] = "false"
os.environ["SHARED_RATE_LIMIT"] = "false"
os.environ["FLASK_ENV"] = "development"

_PYTEST_DB_DIR = Path(tempfile.mkdtemp(prefix="ki_ai_pytest_db_"))
_PYTEST_DB_PATH = _PYTEST_DB_DIR / "isolated_test_yoga.db"


def _cleanup_pytest_db_dir():
    shutil.rmtree(_PYTEST_DB_DIR, ignore_errors=True)


atexit.register(_cleanup_pytest_db_dir)

# Configure settings.DB_PATH before web_app or Database defaults read it.
from config import settings  # noqa: E402

settings.DB_PATH = _PYTEST_DB_PATH
settings.REQUIRE_POSTGRES = False
settings.IS_PRODUCTION = False
settings.SHARED_RATE_LIMIT = False
