"""Build an offline evidence viewer from a completed module audit."""
import argparse
import json
from pathlib import Path

from scripts.module_audit import BASE, collect, units
from scripts.run_judge import anon_code


def review_data(rows):
    modules = []
    for path in sorted((BASE / "packets").glob("*.json"), key=anon_code):
        packet = json.loads(path.read_text())["packet"]
        items = [
            {"name": name, **target, **rows[path.name, name]}
            for name, target in units(packet) if not name.endswith(".control")
        ]
        modules.append({"code": anon_code(path), "topic": packet["topic"],
                        "items": items, "sources": packet["source_chunks"]})
    return modules


def render(modules):
    data = json.dumps(modules, ensure_ascii=False).replace("<", "\\u003c")
    return Path(__file__).with_suffix(".html").read_text().replace("__MODULES__", data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.write_text(render(review_data(collect())))
