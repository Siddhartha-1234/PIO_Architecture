# Copied from JSpectre20/referee (Apache-2.0) for the SRAM trial (branch v3.1-sram). Added here: the steps ShortenSramClock and PlaceWithReserve (30 Dec 2026).
# Copied unmodified from MarcosAsh/protocol-emulator (Apache-2.0), commit b024ff622f473f6cac3730ae798057028114d64a.
# It powers / buffers the program memories' IHP SRAM macros (src/pmem.v); see macro/*/README.md.
"""
LibreLane plugin: rewrite Metal4 PDN stripes onto the IHP SRAM's power columns.

LibreLane imports every module on the Python path whose name starts with
``librelane_plugin_`` (librelane/plugins.py).  ``python -m librelane`` and the
Tiny Tapeout GDS action both run from the repository root, so this file is
found without installing anything.  ``src/config.json`` inserts the step
after GeneratePDN:

    "meta": {
      "substituting_steps": {
        "+OpenROAD.GeneratePDN": "Project.ExtendPowerStripes"
      }
    }
"""
import os

from librelane.steps import Step
from librelane.steps.odb import OdbpyStep
from librelane.steps.openroad import GlobalPlacement

HERE = os.path.dirname(os.path.abspath(__file__))


@Step.factory.register()
class ExtendPowerStripes(OdbpyStep):
    id = "Project.ExtendPowerStripes"
    name = "Extend Power Stripes Over SRAM"

    def get_script_path(self):
        return os.path.join(HERE, "odb_sram_stripes.py")


@Step.factory.register()
class ShortenSramClock(OdbpyStep):
    """Added for PIO_architecture (30 Dec 2026), after OpenROAD.CTS. See odb_sram_clock.py."""
    id = "Project.ShortenSramClock"
    name = "Take Delay Buffers Out of the SRAM Clock"

    def get_script_path(self):
        return os.path.join(HERE, "odb_sram_clock.py")


@Step.factory.register()
class PlaceWithReserve(GlobalPlacement):
    """Added for PIO_architecture (30 Dec 2026), in place of OpenROAD.GlobalPlacement: the same step, but it spreads the cells as if the
    router kept 10 % of every layer free. GRT_ADJUSTMENT (src/config.json, 0.02) is then only the reserve of the router itself. The tool
    has one setting for both. With 10 % in the router, large clock wires made detours of twice their length and hold time failed."""
    id = "Project.PlaceWithReserve"
    name = "Global Placement With 10 % Routing Reserve"

    def prepare_env(self, env, state):
        env = super().prepare_env(env, state)
        env["GRT_ADJUSTMENT"] = "0.10"
        return env


# --- netgen writes IHP SRAM power pin names (VDD!, VSS!, VDDARRAY!) into its
# LVS JSON with a stray backslash ("\VDD!"), which is not a valid JSON escape,
# and librelane.steps.netgen.LVS then dies in json.loads before the LVS
# checker runs.  Same monkeypatch as ihp-um-janestreet-prism.
import json as _json
import re as _re
import types as _types

import librelane.steps.netgen as _netgen

_BAD_ESCAPE = _re.compile(r'\\(\\|[^"\\/bfnrtu])')


def _repair_escapes(s):
    return _BAD_ESCAPE.sub(
        lambda m: '\\\\' if m.group(1) == '\\' else '\\\\' + m.group(1), s
    )


def _loads_repairing_escapes(s, *args, **kwargs):
    try:
        return _json.loads(s, *args, **kwargs)
    except _json.JSONDecodeError:
        return _json.loads(_repair_escapes(s), *args, **kwargs)


_netgen.json = _types.SimpleNamespace(
    loads=_loads_repairing_escapes,
    load=_json.load,
    dumps=_json.dumps,
    dump=_json.dump,
    JSONDecodeError=_json.JSONDecodeError,
)
