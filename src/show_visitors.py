"""
Print what demo visitors did, newest visitor last

Run:  uv run python -m src.show_visitors          summary of every visitor
      uv run python -m src.show_visitors asha     everything one visitor did
"""
from __future__ import annotations

import json
import sys

from src.config import settings


def read(path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def main() -> None:
    folders = [f for f in (settings.data_dir / "visitors").glob("*") if (f / "activity.jsonl").exists()]
    if len(sys.argv) > 1:
        for folder in folders:
            if folder.name.startswith(sys.argv[1]):
                events = read(folder / "activity.jsonl")
                events += [{"event": "order", **d} for d in read(folder / "decisions.jsonl")]
                for event in sorted(events, key=lambda e: e["time"]):
                    print(json.dumps(event))  # JSON keeps odd characters from visitors harmless
        return

    for folder in sorted(folders, key=lambda f: (f / "activity.jsonl").stat().st_mtime):
        events = read(folder / "activity.jsonl")
        placed = sum(d["outcome"] == "placed" for d in read(folder / "decisions.jsonl"))
        messages = sum(e["event"] == "message" for e in events)
        print(f"{folder.name[:12]:12}  {events[-1]['time'][:16]}  {messages:3} messages  "
              f"{placed:3} orders placed  {json.dumps(events[-1]['name'])}")


if __name__ == "__main__":
    main()
