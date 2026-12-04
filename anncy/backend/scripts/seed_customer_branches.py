"""Insert the supplied Trolley and Multaa branches; preview unless --apply is set.

Run from backend: .venv/Scripts/python.exe scripts/seed_customer_branches.py --apply
Uses the backend's configured Firebase project. Repeated runs retain saved edits.
"""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core import get_db
from app.services.customer_branches import seed_customer_branches


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    db = get_db()
    print(json.dumps({"project": db.project, **seed_customer_branches(db, apply=args.apply)}, indent=2))


if __name__ == "__main__":
    main()
