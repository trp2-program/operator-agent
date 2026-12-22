"""Runs the Week 2 harness's own front door from its committed code, without models, for tests."""

import sys
from pathlib import Path

import uvicorn
from harness.app import create_app
from harness.settings import Settings

folder, port, secret = Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
settings = Settings(signing_secret=secret, state_dir=folder / "state", workdir=folder / "work")
uvicorn.run(create_app(settings), host="127.0.0.1", port=port, log_level="warning")
