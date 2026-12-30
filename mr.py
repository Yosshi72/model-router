"""Compatibility launcher for python mr.py and ./mr."""
from model_router.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
