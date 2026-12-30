# SPDX-License-Identifier: Apache-2.0
"""The compiled image: settings by address, programs, and where each came from."""

import json
import os
from dataclasses import dataclass, field

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if not os.path.exists(os.path.join(ROOT, "spec")):          # in the chip repository this package is tools/v3c
    ROOT = os.path.dirname(ROOT)
ABI = json.load(open(os.path.join(ROOT, "spec", "abi.yaml"), encoding="utf-8"))
REG = {r["name"]: r for r in ABI["registers"]}
BY_ADDR = {r["addr"]: r for r in ABI["registers"]}


def target(name):
    path = os.path.join(ROOT, "targets", name + ".json")
    return json.load(open(path, encoding="utf-8")) if os.path.exists(path) else None


@dataclass
class Image:
    target: dict
    pins: dict = field(default_factory=dict)                 # name -> (number, direction)
    regs: dict = field(default_factory=dict)                 # address -> word
    source: dict = field(default_factory=dict)               # address or ("sm", n, pc) -> source line
    programs: dict = field(default_factory=dict)             # sm -> words
    labels: dict = field(default_factory=dict)
    settings: dict = field(default_factory=dict)             # sm -> [(selector, value)], the start address last
    run_mask: int = 0
    owners: dict = field(default_factory=dict)               # "pin 8", "TX1 out", ... -> name
    report: list = field(default_factory=list)

    def put(self, name, value, line):
        r = REG[name]
        assert 0 <= value <= 0xFFFF and value & ~r["mask"] == 0, (name, value)
        self.regs[r["addr"]] = value
        self.source[r["addr"]] = line
