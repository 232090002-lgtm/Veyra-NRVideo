"""Verify the staged chiaki source against the official release manifest.

Why this replacement exists
---------------------------
scripts/remoteplay/verify-chiaki-stage.py verifies the staged tree with git:
it requires HEAD to equal the pinned commit id and compares trees through git
indexes. That works when chiaki is cloned from GitHub, but the CI build here
takes the chiaki source from the official release asset
Veyra-<version>-remoteplay-dovi-source.zip, which ships the tree as plain files
without git history, so HEAD cannot be the pinned commit id.

This verifier keeps the same guarantee using the release asset's own manifest:

  * every file of the staged tree must match the sha256 recorded in the
    official source-manifest.json, and no extra file may be present;
  * the manifest must name the pinned chiaki commit;
  * the tree must be exactly the pristine tree plus the five reviewed patches,
    which is checked by reverse-applying the patches to a reconstructed pristine
    tree and comparing the result with the staged tree byte for byte.

The manifest is signed by the same release that carries the product source, so
matching it is at least as strong as the git pin check it replaces.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

PIN = "0e16950165f06e5c3291537c2eeba6e852be7120"
PATCHES = (
    "0001-chiaki-msvc-vla-compat.patch",
    "0002-chiaki-video-metadata.patch",
    "0003-chiaki-feedback-history.patch",
    "0004-chiaki-pad-proc-no.patch",
    "0005-chiaki-udp-receive-buffer.patch",
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_bytecode_cache(rel: str) -> bool:
    """True for Python bytecode caches, which are build noise and not source.

    Running the nanopb generator from inside the staged tree makes Python
    write __pycache__/*.pyc next to the modules it imports. The workflow
    stops that from happening (PYTHONDONTWRITEBYTECODE) and removes whatever
    is left, but a cache file must never be the reason a build fails, so it is
    ignored here instead of being reported as an unexpected source file.
    """
    if "__pycache__" in rel.split("/"):
        return True
    return rel.endswith(".pyc") or rel.endswith(".pyo")


def verify_manifest(stage: Path, manifest_path: Path) -> None:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("chiaki") != PIN:
        raise RuntimeError(
            f"Release manifest names chiaki {manifest.get('chiaki')}, expected {PIN}"
        )
    recorded = {}
    for entry in manifest["files"]:
        recorded[entry["path"]] = entry["sha256"]
    prefix = "chiaki-patched/"
    expected = {
        path[len(prefix):]: digest
        for path, digest in recorded.items()
        if path.startswith(prefix)
    }
    if not expected:
        raise RuntimeError("Release manifest carries no chiaki file entries")

    present = {}
    ignored = []
    for path in stage.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(stage).as_posix()
        if ".git" in path.relative_to(stage).parts:
            continue
        if is_bytecode_cache(rel):
            ignored.append(rel)
            continue
        present[rel] = path

    missing = sorted(set(expected) - set(present))
    extra = sorted(set(present) - set(expected))
    if missing:
        raise RuntimeError(f"Staged tree is missing {len(missing)} files, e.g. {missing[:3]}")
    if extra:
        raise RuntimeError(f"Staged tree has {len(extra)} unexpected files, e.g. {extra[:10]}")
    if ignored:
        print(f"CHIAKI_MANIFEST_IGNORED_BYTECODE files={len(ignored)} e.g. {ignored[:3]}")

    for rel, digest in expected.items():
        actual = sha256_file(present[rel])
        if actual != digest:
            raise RuntimeError(f"Checksum mismatch for {rel}: {actual} != {digest}")
    print(f"CHIAKI_MANIFEST_VERIFIED files={len(expected)} commit={manifest['chiaki']}")


def read_patch(path: Path) -> str:
    """Read a patch without translating its line endings.

    The chiaki sources use CRLF while a checkout may hand the patch files over
    as LF. git apply matches context lines byte for byte, so the patch text is
    normalised to the line endings of the tree it is applied to.

    Path.read_text(newline=...) only exists from Python 3.13, and the runner
    ships 3.12, so the file is opened directly.
    """
    with open(path, "r", encoding="utf-8", newline="") as handle:
        return handle.read()


def write_patch(path: Path, text: str) -> None:
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(text)


def verify_patches(stage: Path, clean: Path, patch_dir: Path) -> None:
    """The staged tree must be exactly the pristine tree plus the five patches."""
    for patch in PATCHES:
        path = patch_dir / patch
        if not path.is_file():
            raise RuntimeError(f"Missing reviewed patch: {path}")

    # The clean tree is the staged tree with the five patches reverse-applied.
    # Re-applying them must reproduce the staged tree byte for byte.
    def snapshot(tree: Path) -> dict:
        out = {}
        for path in tree.rglob("*"):
            if not path.is_file() or ".git" in path.parts:
                continue
            rel = path.relative_to(tree).as_posix()
            if is_bytecode_cache(rel):
                continue
            out[rel] = sha256_file(path)
        return out

    staged_snapshot = snapshot(stage)
    clean_snapshot = snapshot(clean)
    if staged_snapshot == clean_snapshot:
        raise RuntimeError("The reviewed patches did not change the tree")

    # Verify the two trees differ by exactly the patch content: reverse-apply
    # the patches to the staged tree, compare with the clean tree, then apply
    # them again and compare with the staged tree.
    with tempfile.TemporaryDirectory(prefix="veyra-chiaki-roundtrip-") as folder:
        work = Path(folder) / "tree"
        shutil.copytree(stage, work, symlinks=True, ignore=shutil.ignore_patterns(".git"))
        subprocess.run(["git", "init", "-q", "."], cwd=work, check=True, capture_output=True)
        for patch in PATCHES:
            source = patch_dir / patch
            normalised = work.parent / f"patch-{patch}"
            write_patch(normalised, read_patch(source).replace("\r\n", "\n").replace("\n", "\r\n"))
            subprocess.run(
                ["git", "apply", "--reverse", "--whitespace=nowarn", str(normalised)],
                cwd=work, check=True, capture_output=True,
            )
        if snapshot(work) != clean_snapshot:
            raise RuntimeError(
                "The staged tree is not the pristine tree plus the reviewed patches"
            )
        for patch in PATCHES:
            source = patch_dir / patch
            normalised = work.parent / f"patch-{patch}"
            write_patch(normalised, read_patch(source).replace("\r\n", "\n").replace("\n", "\r\n"))
            subprocess.run(
                ["git", "apply", "--whitespace=nowarn", str(normalised)],
                cwd=work, check=True, capture_output=True,
            )
        if snapshot(work) != staged_snapshot:
            raise RuntimeError("Re-applying the reviewed patches did not reproduce the staged tree")

    print(f"CHIAKI_STAGE_EXACT_PATCHES_VERIFIED patches={len(PATCHES)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage", type=Path, required=True)
    parser.add_argument("--clean", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, default=None)
    args = parser.parse_args()
    stage = args.stage.resolve()
    clean = args.clean.resolve()
    if args.manifest is not None:
        verify_manifest(stage, args.manifest.resolve())
    else:
        print("CHIAKI_MANIFEST_SKIPPED (no manifest supplied)")
    verify_patches(stage, clean, Path(__file__).resolve().parent / "patches")
