#!/usr/bin/env python3
"""Check that the Remote Play workflow really asks for the Remote Play backend.

A silent text replacement once left the workflow building without the backend,
so the build succeeded and produced an exe without chiaki in it. This check
fails loudly when any required piece is missing.
"""
from __future__ import annotations

import pathlib
import sys

def find_workflow() -> pathlib.Path:
    """Locate the workflow whether the script runs from the repo or beside it."""
    here = pathlib.Path(__file__).resolve()
    candidates = [
        here.parents[2] / ".github/workflows/windows-build-remoteplay.yml",
        here.parent.parent / "windows-build-remoteplay.yml",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0]


WORKFLOW = find_workflow()

REQUIRED = {
    "-DVEYRA_ENABLE_REMOTEPLAY=ON": "the Remote Play backend must be enabled",
    "-DVEYRA_RP_CHIAKI_SOURCE_DIR=": "the patched chiaki source tree must be passed",
    "-DVEYRA_RP_CHIAKI_VERIFY_DIR=": "the clean chiaki tree must be passed",
    "-DVEYRA_RP_CHIAKI_MANIFEST=": "the official source manifest must be passed",
    "Protoc_PROTOC_EXECUTABLE": "nanopb needs protoc",
    "PKG_CONFIG_EXECUTABLE": "chiaki needs pkg-config",
    "fetch-remoteplay-deps.ps1": "the chiaki staging step must run",
    "Install the native libraries chiaki links against": "the native dependencies must be installed",
    "Download the official Remote Play source asset": "the chiaki source must be downloaded",
    "PYTHONDONTWRITEBYTECODE": "Python must not write bytecode into the verified chiaki tree",
    "NANOPB_PB2_TEMP_DIR": "the nanopb generator must not write into the verified chiaki tree",
    "verify-chiaki-stage.py": "the staged tree must be re-verified after the nanopb generator ran",
}


def main() -> int:
    text = WORKFLOW.read_text(encoding="utf-8")
    problems = []
    for needle, why in REQUIRED.items():
        if needle not in text:
            problems.append(f"  MISSING: {needle}  ({why})")

    # The remoteplay flags must live inside the Configure step, not just
    # somewhere in the file.
    marker = "- name: Configure"
    idx = text.find(marker)
    if idx < 0:
        problems.append("  MISSING: the Configure step")
    else:
        block = text[idx : idx + 2000]
        for needle in ("-DVEYRA_ENABLE_REMOTEPLAY=ON", "-DVEYRA_RP_CHIAKI_SOURCE_DIR="):
            if needle not in block:
                problems.append(f"  NOT IN THE CONFIGURE STEP: {needle}")

    # The two environment guards have to cover the whole job, so that the
    # build step runs the nanopb generator under the same rules as the probe
    # that runs before it.
    steps_at = text.find("steps:")
    for guard in ("PYTHONDONTWRITEBYTECODE", "NANOPB_PB2_TEMP_DIR"):
        guard_at = text.find(guard)
        if guard_at < 0 or steps_at < 0 or guard_at > steps_at:
            problems.append(f"  NOT A JOB LEVEL SETTING: {guard}")

    if problems:
        print(f"{WORKFLOW.name}: FAILED")
        print("\n".join(problems))
        return 1
    print(f"{WORKFLOW.name}: OK, all {len(REQUIRED)} required settings are present")
    return 0


if __name__ == "__main__":
    sys.exit(main())
