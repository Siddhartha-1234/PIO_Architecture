# SPDX-License-Identifier: Apache-2.0
"""Image -> records for the loader, listing, hex files. The same input always gives the same bytes."""

import hashlib
import json

from .ir import ABI, BY_ADDR


def digest(body):
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def pack(im, source_text, name):
    regs = [[a, v] for a, v in sorted(im.regs.items(), key=lambda p: (p[0] == 0, p[0]))]       # the enable word last
    where = {(f"{k:04X}" if isinstance(k, int) else f"sm{k[0]}:{k[1]}"): v for k, v in im.source.items() if v}
    body = dict(format=1, name=name, abi=ABI["abi"], target=im.target["name"], version=im.target["version"], profile=im.target["profile"],
                clock_hz=im.target["clock_hz"], source_sha256=hashlib.sha256(source_text.encode()).hexdigest(),
                programs={str(k): v for k, v in sorted(im.programs.items())},
                settings={str(k): [list(p) for p in v] for k, v in sorted(im.settings.items())}, v3=regs, run_mask=im.run_mask,
                labels={str(k): dict(sorted(v.items())) for k, v in sorted(im.labels.items())},          # for a host that changes constants in a program
                pins={k: list(v) for k, v in sorted(im.pins.items())}, owners=dict(sorted(im.owners.items())), report=im.report,
                source_map=dict(sorted(where.items())))
    return {**body, "sha256": digest(body)}


def intact(img):
    return digest({k: v for k, v in img.items() if k != "sha256"}) == img.get("sha256")


def listing(img):
    out = [f"{img['name']}  for {img['target']}  (sha256 {img['sha256'][:16]})", ""] + ["  " + r for r in img["report"]]
    out += ["", "owners:"] + [f"  {k:10} {v}" for k, v in img["owners"].items()]
    for sm, words in img["programs"].items():
        out += ["", f"program sm{sm}:"]
        out += [f"  {pc:2}  {w:04X}   line {img['source_map'].get(f'sm{sm}:{pc}', '-')}" for pc, w in enumerate(words)]
        out += [f"  setting {s:2} = {v:04X}" for s, v in img["settings"][sm]]
    for sm in img["settings"].keys() - img["programs"].keys():
        out += ["", f"sm{sm} without a program:"] + [f"  setting {s:2} = {v:04X}" for s, v in img["settings"][sm]]
    if img["v3"]:
        out += ["", "V3 settings:"] + [f"  {a:04X} = {v:04X}   {BY_ADDR[a]['name']}" for a, v in img["v3"]]
    return "\n".join(out) + "\n"


def hexfile(words):
    digits = 8 if any(w > 0xffff for w in words) else 4
    return "".join(f"{w:0{digits}X}\n" for w in words)
