"""Write a new copy of an exported study without the question-local source labels.

    PYTHONPATH=. uv run python scripts/blind_study_packets.py <packets> --out <new directory>

Use the new directory for both run_judge.py and import_study_packets.py. Filenames and pair IDs
stay the same. Pass a separate JSONL output to run_judge.py so it does not resume old ratings.
"""

import argparse
import json
from pathlib import Path

from app.generation.study_packets import StudyFile, blind_module_packet


def blind_folder(source: Path, out: Path) -> int:
    paths = sorted(source.glob("*.json"))
    if not paths:
        raise ValueError(f"No study packets in {source}")
    copies = []
    for path in paths:
        original = path.read_text(encoding="utf-8")
        data = json.loads(original)
        study = StudyFile.model_validate(data)
        blinded = blind_module_packet(study.packet)
        if blinded != study.packet:
            data["packet"] = blinded.model_dump()
            original = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        copies.append((path.name, original))
    out.mkdir(parents=True, exist_ok=False)
    for name, value in copies:
        (out / name).write_text(value, encoding="utf-8")
    return len(copies)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    count = blind_folder(args.source, args.out)
    print(f"{count} study packets written to {args.out}")


if __name__ == "__main__":
    main()
