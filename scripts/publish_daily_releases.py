#!/usr/bin/env python3
"""Publish a locked GitHub Release for each finalized UTC day that does not already have one.

Creates the Release as a draft, uploads uniquely named assets, then publishes it
so immutable Releases can lock the tag and assets. Attaches that day's document,
leaves, head.json, and OpenTimestamps proof (if present). Does not attach log.csv,
keys, or genesis chunks. Later OpenTimestamps upgrades stay in git only.

Copies new assets into .release-subjects/ so the workflow can attest them. Standard
library plus the GitHub CLI (`gh`). Run by .github/workflows/anchor.yml with the
built-in GITHUB_TOKEN.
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


def existing_releases() -> dict[str, dict]:
    """tagName -> {isDraft, ...} for up to 1000 releases."""
    proc = gh("release", "list", "--repo", REPO, "--limit", "1000", "--json", "tagName,isDraft", check=False)
    if proc.returncode != 0 or not proc.stdout.strip():
        return {}
    try:
        rows = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {}
    out = {}
    for row in rows:
        tag = row.get("tagName")
        if tag:
            out[tag] = row
    return out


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


def asset_specs(day: str) -> list[tuple[Path, str]]:
    """Local path plus the unique name the asset should have on the Release."""
    specs: list[tuple[Path, str]] = []
    mapping = [
        (ROOT / "days" / f"{day}.json", f"{day}.day.json"),
        (ROOT / "proofs" / f"{day}.head.json", f"{day}.head.json"),
        (ROOT / "leaves" / f"{day}.json", f"{day}.leaves.json"),
        (ROOT / "proofs" / f"{day}.head.json.ots", f"{day}.head.json.ots"),
    ]
    for path, name in mapping:
        if path.is_file():
            specs.append((path, name))
    return specs


def notes(day: str, specs: list[tuple[Path, str]]) -> str:
    names = "\n".join(f"- `{name}` (from `{path.relative_to(ROOT)}`)" for path, name in specs)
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


def delete_draft(tag: str) -> None:
    proc = gh("release", "delete", tag, "--repo", REPO, "--yes", "--cleanup-tag", check=False)
    if proc.returncode != 0:
        # --cleanup-tag is not on older gh; retry without it.
        proc = gh("release", "delete", tag, "--repo", REPO, "--yes", check=False)
    if proc.returncode != 0:
        print((proc.stderr or proc.stdout or "failed to delete draft"), file=sys.stderr)
        raise SystemExit(f"could not delete leftover draft {tag}")
    print(f"removed leftover draft {tag}")


def publish_day(day: str, have: dict[str, dict]) -> Path | None:
    tag = f"anchor-{day}"
    existing = have.get(tag)
    if existing and not existing.get("isDraft"):
        return None
    if existing and existing.get("isDraft"):
        delete_draft(tag)

    day_file = ROOT / "days" / f"{day}.json"
    head = ROOT / "proofs" / f"{day}.head.json"
    if not day_file.is_file() or not head.is_file():
        print(f"skip {day}: missing day document or head.json", file=sys.stderr)
        return None
    status = day_status(day_file)
    if status != "final":
        print(f"skip {day}: status is {status!r}, need final")
        return None

    specs = asset_specs(day)
    # Require the day document and head.json, already checked to exist.
    if not any(name == f"{day}.day.json" for _, name in specs) or not any(name == f"{day}.head.json" for _, name in specs):
        print(f"skip {day}: missing required assets", file=sys.stderr)
        return None

    target = commit_for(day_file)
    # Copy to uniquely named files. `gh release create path#name` sets the *label*,
    # not the asset name, so days/DATE.json and leaves/DATE.json would collide.
    upload_dir = ROOT / ".release-upload" / tag
    if upload_dir.exists():
        shutil.rmtree(upload_dir)
    upload_dir.mkdir(parents=True, exist_ok=True)
    upload_paths = []
    for path, name in specs:
        dest = upload_dir / name
        shutil.copy2(path, dest)
        upload_paths.append(str(dest))
    create = gh(
        "release", "create", tag,
        "--repo", REPO,
        "--draft",
        "--title", f"Anchor {day}",
        "--notes", notes(day, specs),
        "--target", target,
        *upload_paths,
        check=False,
    )
    if create.returncode != 0:
        print((create.stderr or "") + (create.stdout or ""), file=sys.stderr)
        # If a draft was left behind, try to clean it up so the next run can retry.
        view = gh("release", "view", tag, "--repo", REPO, "--json", "isDraft,tagName", check=False)
        if view.returncode == 0:
            try:
                info = json.loads(view.stdout)
            except json.JSONDecodeError:
                info = {}
            if info.get("isDraft"):
                delete_draft(tag)
        raise SystemExit(f"failed to create draft {tag}")

    publish = gh("release", "edit", tag, "--repo", REPO, "--draft=false", check=False)
    if publish.returncode != 0:
        print((publish.stderr or "") + (publish.stdout or ""), file=sys.stderr)
        raise SystemExit(f"failed to publish {tag}; draft may still exist")

    dest = STAGING / tag
    dest.mkdir(parents=True, exist_ok=True)
    for path, name in specs:
        shutil.copy2(path, dest / name)
    print(f"published {tag} at {target} with {len(specs)} assets")
    return dest


def main() -> int:
    if STAGING.exists():
        shutil.rmtree(STAGING)
    STAGING.mkdir(parents=True, exist_ok=True)

    have = existing_releases()
    days = sorted(
        p.stem
        for p in (ROOT / "days").glob("*.json")
        if DAY_RE.match(p.stem)
    )
    published = 0
    for day in days:
        if publish_day(day, have):
            published += 1
            have[f"anchor-{day}"] = {"tagName": f"anchor-{day}", "isDraft": False}

    # Stage already-published days too, so a run that publishes later days can
    # still attest earlier ones (attestations are by digest; a locked Release
    # cannot be changed).
    for day in days:
        tag = f"anchor-{day}"
        dest = STAGING / tag
        if dest.exists():
            continue
        existing = have.get(tag)
        if not existing or existing.get("isDraft"):
            continue
        if day_status(ROOT / "days" / f"{day}.json") != "final":
            continue
        dest.mkdir(parents=True, exist_ok=True)
        for path, name in asset_specs(day):
            shutil.copy2(path, dest / name)

    if published == 0 and not any(STAGING.glob("*/*") if STAGING.exists() else []):
        if STAGING.exists() and not any(STAGING.iterdir()):
            shutil.rmtree(STAGING)
        print("no new daily Releases")
        return 0

    print(f"published {published} daily Release(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
