# SPDX-License-Identifier: Apache-2.0
"""python -m v3c file.v3 [-o folder] [--target name] [-D NAME=value]    writes name.image.json, name.lst, name.sm0.hex, name.sm1.hex"""

import argparse
import json
import os
import sys

from . import pack, verify
from .allocate import compile_text
from .errors import V3Error


def build(path, target=None, defs=None):
    text = open(path, encoding="utf-8").read()
    img = pack.pack(compile_text(text, target, defs), text, os.path.splitext(os.path.basename(path))[0])
    bad = verify.problems(img)
    if bad:
        raise V3Error("E_INTERNAL", "the compiler made an image that its checker refuses: " + "; ".join(bad))
    return img


def save(path, text):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def main():
    ap = argparse.ArgumentParser(prog="v3c", description="Compile a protocol description for the V3 engine")
    ap.add_argument("source")
    ap.add_argument("-o", "--out", help="folder for the results (default: only check and print the listing)")
    ap.add_argument("--target", help="another chip than the file names, see targets/")
    ap.add_argument("-D", dest="defs", action="append", default=[], metavar="NAME=value", help="replace the constant of a 'let' line")
    o = ap.parse_args()
    if not all("=" in d for d in o.defs):
        ap.error("-D needs NAME=value")
    try:
        img = build(o.source, o.target, dict(d.split("=", 1) for d in o.defs))
    except OSError as e:
        print(e, file=sys.stderr)
        return 1
    except V3Error as e:
        print(e, file=sys.stderr)
        return 1
    print(pack.listing(img), end="")
    if o.out:
        os.makedirs(o.out, exist_ok=True)
        base = os.path.join(o.out, img["name"])
        save(base + ".image.json", json.dumps(img, indent=1, sort_keys=True) + "\n")
        save(base + ".lst", pack.listing(img))
        for sm, words in img["programs"].items():
            save(f"{base}.sm{sm}.hex", pack.hexfile(words))
    return 0


if __name__ == "__main__":
    sys.exit(main())
