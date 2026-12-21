"""Build passage IDs from the pinned Software Carpentry shell-novice source archive."""
import argparse
import hashlib
import re
import tarfile
from pathlib import Path

REVISION = "d9a25b64b8e71ea4ddfb962eebb60659d2719625"
ROOT = Path(__file__).resolve().parents[2] / "docs/measurements/shell-validation"


def passages(archive, repo="shell-novice", revision=REVISION, episodes=7):
    data = {}
    with tarfile.open(archive, "r:gz") as tar:
        for name in sorted(tar.getnames()):
            if not re.fullmatch(rf"{re.escape(repo)}-{revision}/episodes/[0-9][0-9]-[\w-]+\.R?md", name):
                continue
            text = tar.extractfile(name).read().decode()
            start, lines = 1, []
            for i, line in enumerate(text.splitlines(), 1):
                if not line.startswith((":::", "```")):
                    lines.append(line)
                if not line.strip() and len(" ".join(lines).split()) >= 135:
                    data[f"{Path(name).stem[:2]}-{start}"] = "\n".join(lines).strip()
                    start, lines = i+1, []
            if lines and "\n".join(lines).strip():
                data[f"{Path(name).stem[:2]}-{start}"] = "\n".join(lines).strip()
    if len({k[:2] for k in data}) != episodes:
        raise ValueError("Unexpected episode count at pinned revision")
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    for key, text in passages(args.archive).items():
        print(key, hashlib.sha256(text.encode()).hexdigest())
