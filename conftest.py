"""Root pytest configuration forwarding to backend conftest."""
import os
import sys
from pathlib import Path

backend_dir = Path(__file__).resolve().parent / "backend"
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from backend.conftest import *  # noqa: F401, F403
