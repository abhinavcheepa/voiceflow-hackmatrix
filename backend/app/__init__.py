"""The server, sorted by what the code does. main.py beside this folder holds the web addresses and uses all of it."""

from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]  # the databases, keys, recordings and .env lie here, never inside app/
