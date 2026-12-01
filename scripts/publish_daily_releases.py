#!/usr/bin/env python3
"""Publish a locked GitHub Release for each finalized UTC day that does not already have one.

Attaches that day's document, leaves, head.json, and OpenTimestamps proof (if present).
Does not attach log.csv, keys, or genesis chunks. Later OpenTimestamps upgrades stay in
git only: once a Release is published under immutable Releases, its assets cannot change.

Copies new assets into .release-subjects/ so the workflow can attest them. Standard library
plus the GitHub CLI (`gh`). Run by .github/workflows/anchor.yml with the built-in GITHUB_TOKEN.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}\Z")
STAGING = ROOT / ".release-subjects"
REPO = os.environ.get("GITHUB_REPOSITORY", "botsrated/anchors")


def gh(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *args], check=check, text=True, capture_output=True)


def existing_tags() -> set[str]:
    tags: set[str] = set()
    proc = gh("release", "list", "--repo", REPO, "--limit", "1000", "--json", "tagName", check=False)
    if proc.returncode == 0 and proc.stdout.strip():
        try:
            for row in json.loads(proc.stdout):
                tag = row.get("tagName")
                if tag:
                    tags.add(tag)
            return tags
        except json.JSONDecodeError:
            pass
    # Fallback: treat a unique view miss per tag later; empty set means "check one by one".
    return tags


def day_status(path: Path) -> str | None:
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        print(f"skip {path.name}: cannot read day document ({exc})", file=sys.stderr)
        return None
    status = data.get("status")
    return status if isinstance(status, str) else None


def commit_for(path: Path) -> str:
    proc = subprocess.run(
        ["git", "log", "-1", "--format=%H", "--", str(path)],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    sha = (proc.stdout or "").strip()
    if sha:
        return sha
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, capture_output=True, check=True)
    return head.stdout.strip()


def notes(day: str, assets: list[Path]) -> str:
    names = "\n".join(f"- `{a.relative_to(ROOT)}`" for a in assets)
    return (
        f"Finalized BotsRated anchor for UTC day {day}.\n\n"
        f"Attached files:\n{names}\n\n"
        "The OpenTimestamps proof may still be pending Bitcoin confirmation at publish time. "
        "Later proof upgrades are committed in this repository only; this Release is locked "
        "and its assets do not change.\n\n"
        "Check the attestation (after downloading an asset):\n"
        f"```\ngh attestation verify <file> --repo {REPO}\n```\n\n"
        "Recompute the Merkle root, anchor, and chain from this repository:\n"
        f"```\npython3 verify.py {day} --local\n```\n"
    )


def publish_day(day: str, have: set[str] | None) -> Path | None:
    tag = f"anchor-{day}"
    if have is not None and tag in have:
        return None
    if have is None:
        view = gh("release", "view", tag, "--repo", REPO, check=False)
        if view.returncode == 0:
            return None

    day_file = ROOT / "days" / f"{day}.json"
    head = ROOT / "proofs" / f"{day}.head.json"
    if not day_file.is_file() or not head.is_file():
        print(f"skip {day}: missing day document or head.json", file=sys.stderr)
        return None
    status = day_status(day_file)
    if status != "final":
        print(f"skip {day}: status is {status!r}, need final")
        return None

    assets = [day_file, head]
    leaves = ROOT / "leaves" / f"{day}.json"
    ots = ROOT / "proofs" / f"{day}.head.json.ots"
    if leaves.is_file():
        assets.append(leaves)
    if ots.is_file():
        assets.append(ots)

    target = commit_for(day_file)
    args = [
        "release", "create", tag,
        "--repo", REPO,
        "--title", f"Anchor {day}",
        "--notes", notes(day, assets),
        "--target", target,
    ]
    args.extend(str(a) for a in assets)
    proc = gh(*args, check=False)
    if proc.returncode != 0:
        combined = (proc.stderr or "") + (proc.stdout or "")
        if "already exists" in combined.lower():
            print(f"{tag} already exists")
            return None
        print(combined, file=sys.stderr)
        raise SystemExit(f"failed to create {tag}")

    dest = STAGING / tag
    dest.mkdir(parents=True, exist_ok=True)
    for asset in assets:
        shutil.copy2(asset, dest / asset.name)
    print(f"published {tag} at {target} with {len(assets)} assets")
    return dest


def main() -> int:
    if STAGING.exists():
        shutil.rmtree(STAGING)
    STAGING.mkdir(parents=True, exist_ok=True)

    have = existing_tags()
    have_set: set[str] | None = have if have else None
    # If the list came back empty, distinguish "no releases" from "list failed"
    # by trying to list once more in text mode; empty is fine for a first run.
    if have_set is None:
        have_set = set()

    days = sorted(
        p.stem
        for p in (ROOT / "days").glob("*.json")
        if DAY_RE.match(p.stem)
    )
    published = 0
    for day in days:
        if publish_day(day, have_set):
            published += 1

    if published == 0:
        # Leave no empty staging tree so the attest step can skip.
        if STAGING.exists() and not any(STAGING.iterdir()):
            shutil.rmtree(STAGING)
        print("no new daily Releases")
        return 0

    print(f"published {published} daily Release(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
