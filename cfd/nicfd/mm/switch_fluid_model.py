#!/usr/bin/env python3
"""Switch the SU2 fluid model of the siloxane-MM cases (z4 ... z9) between
Peng-Robinson (PR_GAS) and CoolProp (COOLPROP).

For every case the script rewrites only the fluid-model block of the SU2
section of INL.cfg:

    FLUID_MODEL= PR_GAS                    %FLUID_MODEL= PR_GAS
    CRITICAL_TEMPERATURE= 518.75    ->     %CRITICAL_TEMPERATURE= 518.75
    CRITICAL_PRESSURE= 1939000             %CRITICAL_PRESSURE= 1939000
    GAS_CONSTANT= 51.2                      %GAS_CONSTANT= 51.2
    GAMMA_VALUE= 1.02                       %GAMMA_VALUE= 1.02
    ACENTRIC_FACTOR= 0.418                  %ACENTRIC_FACTOR= 0.418
    % FLUID_MODEL = COOLPROP                FLUID_MODEL = COOLPROP
    % FLUID_NAME = MM                       FLUID_NAME = MM

Everything else in INL.cfg is left byte for byte unchanged, so the case
conditions (FREESTREAM_*, MARKER_RIEMANN) and the darwin/prepro/OTHER sections
are untouched.  Running the script twice is harmless: the second run finds the
file already converted and does nothing.

Usage
-----
    python3 switch_fluid_model.py                 # z4..z9, PR -> COOLPROP
    python3 switch_fluid_model.py --cases z4 z5   # subset only
    python3 switch_fluid_model.py --dry-run       # print the diff, write nothing
    python3 switch_fluid_model.py --revert        # COOLPROP -> PR
    python3 switch_fluid_model.py --root /other/mm

Notes
-----
* A backup of the file as it was before the first conversion is kept as
  ``INL.cfg.PR.bak`` (or ``INL.cfg.COOLPROP.bak`` when --revert is used) and is
  never overwritten.
* The existing ``flow_*.vtu`` / restart files were produced with the other
  equation of state.  2nd.sh starts from RESTART_SOL= NO unless
  INITIALIZE_FLOW_0= YES, so a plain rerun recomputes everything from scratch;
  if INITIALIZE_FLOW_0 is YES, move the old ``init_flow.dat`` away first.
"""

from __future__ import annotations

import argparse
import difflib
import re
import shutil
import sys
from pathlib import Path

DEFAULT_CASES = ("z4", "z5", "z6", "z7", "z8", "z9")

PR_PARAMS = (
    "CRITICAL_TEMPERATURE",
    "CRITICAL_PRESSURE",
    "GAS_CONSTANT",
    "GAMMA_VALUE",
    "ACENTRIC_FACTOR",
)

# lines inside the <SU2 CONFIGURATION> ... <END OF SU2 CONFIGURATION> block
_MODEL_PR = re.compile(r"^[ \t]*%?[ \t]*FLUID_MODEL[ \t]*=[ \t]*PR_GAS[ \t]*$")
_MODEL_CP = re.compile(r"^[ \t]*%?[ \t]*FLUID_MODEL[ \t]*=[ \t]*COOLPROP[ \t]*$")
_NAME = re.compile(r"^[ \t]*%?[ \t]*FLUID_NAME[ \t]*=[ \t]*(?P<value>\S+)[ \t]*$")
_PARAM = re.compile(
    r"^[ \t]*%?[ \t]*(?P<key>"
    + "|".join(PR_PARAMS)
    + r")[ \t]*=[ \t]*(?P<value>\S+)[ \t]*$"
)

SU2_START = "<SU2 CONFIGURATION>"
SU2_END = "<END OF SU2 CONFIGURATION>"


def su2_bounds(lines: list[str]) -> tuple[int, int]:
    """Return the slice [start, end) of the SU2 block (marker lines excluded)."""
    start = None
    for i, line in enumerate(lines):
        if start is None and SU2_START in line:
            start = i + 1
        elif start is not None and SU2_END in line:
            return start, i
    raise ValueError(f"'{SU2_START}' / '{SU2_END}' markers not found")


def build_block(params: dict[str, str], fluid: str, to_coolprop: bool) -> list[str]:
    """Canonical fluid-model block, in the style used by z8 and z9."""
    if to_coolprop:
        out = ["%FLUID_MODEL= PR_GAS"]
        out += [f"%{key}= {params[key]}" for key in PR_PARAMS if key in params]
        out += ["FLUID_MODEL = COOLPROP", f"FLUID_NAME = {fluid}"]
    else:
        out = ["FLUID_MODEL= PR_GAS"]
        out += [f"{key}= {params[key]}" for key in PR_PARAMS if key in params]
        out += ["%FLUID_MODEL = COOLPROP", f"%FLUID_NAME = {fluid}"]
    return [line + "\n" for line in out]


def transform(text: str, to_coolprop: bool) -> str:
    """Return `text` with the fluid-model block set to CoolProp or PR."""
    lines = text.splitlines(keepends=True)
    start, end = su2_bounds(lines)

    idxs: list[int] = []
    params: dict[str, str] = {}
    fluid = None

    for i in range(start, end):
        body = lines[i].rstrip("\n")
        if _MODEL_PR.match(body) or _MODEL_CP.match(body):
            idxs.append(i)
        else:
            m = _NAME.match(body)
            if m is not None:
                idxs.append(i)
                fluid = m.group("value")
                continue
            m = _PARAM.match(body)
            if m is not None:
                idxs.append(i)
                params.setdefault(m.group("key"), m.group("value"))

    if not idxs:
        raise ValueError("no FLUID_MODEL line found in the SU2 block")
    missing = [k for k in PR_PARAMS if k not in params]
    if missing:
        print(f"  warning: PR constants not found, left out: {', '.join(missing)}",
              file=sys.stderr)

    block_start, block_end = min(idxs), max(idxs)
    new_block = build_block(params, fluid or "MM", to_coolprop)
    return "".join(lines[:block_start] + new_block + lines[block_end + 1:])


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Switch the SU2 fluid model of the MM cases between PR and CoolProp."
    )
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent,
                        help="directory containing the z4 ... z9 cases (default: this script's directory)")
    parser.add_argument("--cases", nargs="+", default=list(DEFAULT_CASES),
                        help="case directories to process (default: z4 z5 z6 z7 z8 z9)")
    parser.add_argument("--revert", action="store_true",
                        help="convert COOLPROP back to PR_GAS")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the diff but do not write anything")
    args = parser.parse_args()

    target = "PR_GAS" if args.revert else "COOLPROP"
    rc = 0

    for case in args.cases:
        cfg = args.root / case / "INL.cfg"
        if not cfg.is_file():
            print(f"{case}: INL.cfg not found under {args.root / case}", file=sys.stderr)
            rc = 1
            continue

        old = cfg.read_text(encoding="utf-8")
        try:
            new = transform(old, to_coolprop=not args.revert)
        except ValueError as exc:
            print(f"{case}: {exc}", file=sys.stderr)
            rc = 1
            continue

        if new == old:
            print(f"{case}: already {target}, nothing to do")
            continue

        if args.dry_run:
            print("".join(difflib.unified_diff(
                old.splitlines(keepends=True), new.splitlines(keepends=True),
                fromfile=f"{case}/INL.cfg", tofile=f"{case}/INL.cfg (new)", n=2)))
            continue

        backup = cfg.with_name(cfg.name + (".PR.bak" if not args.revert else ".COOLPROP.bak"))
        if not backup.exists():
            shutil.copy2(cfg, backup)
        cfg.write_text(new, encoding="utf-8")
        print(f"{case}: fluid model -> {target}  (backup: {backup.name})")

    return rc


if __name__ == "__main__":
    sys.exit(main())
