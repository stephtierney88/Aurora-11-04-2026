"""Build a single offline interactive viewer from the local Little Buddy assets."""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aurora_avatar_pixel_owl import sprite, PALETTE
from aurora_avatar_markup import Expression


def build(target):
    target = Path(target)
    if target.suffix.lower() != ".html":
        raise ValueError("Choose a new HTML file.")
    assets = ROOT / "assets" / "little_buddy"
    doc = Path(__file__).with_name("riverlight-template.html").read_text(encoding="utf8")
    poses = [
        [sprite(Expression(face="curious", gaze=i * 45), j) for j in range(8)] for i in range(8)
    ]
    code = (assets / "three-186.min.js").read_text(encoding="utf8")
    notice = (assets / "three-LICENSE.txt").read_text(encoding="utf8")
    bits = {
        "THREE": "/*\n" + notice + "\n*/\n" + code,
        "RIVERLIGHT": (assets / "riverlight.js").read_text(encoding="utf8"),
        "OWL": json.dumps(dict(palette=PALETTE, frames=poses), separators=(",", ":")),
        "FOILS": (assets / "foils.json").read_text(encoding="utf8"),
    }
    for key, value in bits.items():
        marker = "/*" + key + "*/"
        if doc.count(marker) != 1 or "</script" in value.lower():
            raise ValueError("Unexpected lab input.")
        doc = doc.replace(marker, value)
    with target.open("x", encoding="utf8", newline="\n") as f:
        f.write(doc)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("new_file", type=Path)
    build(parser.parse_args().new_file)
