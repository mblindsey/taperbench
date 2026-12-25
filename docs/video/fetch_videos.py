#!/usr/bin/env python3
"""Gets the newest demo videos, for the workflows that need them:

    python3 docs/video/fetch_videos.py DIR            # fetch them into DIR
    python3 docs/video/fetch_videos.py --check DIR    # is the site serving them?

The videos aren't in the repository or on the Releases page: the guide's
site is where they're kept. docs.yml replaces the whole site each time it
publishes, so it first fetches the videos with this, and videos.yml
fetches them to copy the ones that haven't changed. They come from:

1. the newest "videos" artifact videos.yml made on main (GitHub keeps one
   for 90 days), found and downloaded with `gh`, which needs GH_TOKEN and
   GITHUB_REPOSITORY;
2. for each video that isn't in it, the live site (its SHA256SUMS.txt says
   what each file must be).

A video whose script is new and that no run has made yet is only
reported. If one that exists can't be fetched whole, this fails, so that
docs.yml never publishes a site without it. DIR gets every video's four
files, video-inputs.txt (see make_video.py) and SHA256SUMS.txt.

--check needs only DIR's SHA256SUMS.txt: the site must have the same one
and serve every file it lists and, with --full, each file's bytes must
match. It allows the site a few minutes to catch up after being published.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from make_video import INPUTS, outputs, read_inputs  # noqa: E402

SITE = "https://taperbench.com/videos/"
SUMS = "SHA256SUMS.txt"


def sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def download(name: str, into: Path):
    """One file of the live site's videos."""
    with urllib.request.urlopen(SITE + name, timeout=60) as r, (into / name).open("wb") as f:
        while block := r.read(1 << 20):
            f.write(block)


def newest_artifact(listing: dict) -> dict | None:
    """The newest usable "videos" artifact: one a run on this repository's
    own main made, never one from a pull request or a fork."""
    ours = [a for a in listing["artifacts"]
            if a["name"] == "videos" and not a["expired"]
            and a["workflow_run"]["head_branch"] == "main"
            and a["workflow_run"]["head_repository_id"] == a["workflow_run"]["repository_id"]]
    return max(ours, key=lambda a: a["created_at"], default=None)


def fetch_artifact(into: Path):
    """Unpacks the newest videos artifact into `into`; nothing if there is none."""
    repo = os.environ["GITHUB_REPOSITORY"]
    listing = subprocess.run(["gh", "api", f"repos/{repo}/actions/artifacts?name=videos&per_page=100"],
                             check=True, capture_output=True, text=True).stdout
    found = newest_artifact(json.loads(listing))
    if not found:
        print("No videos artifact is kept: using the live site's")
        return
    run = str(found["workflow_run"]["id"])
    print(f"Videos made by run {run} ({found['created_at']})", flush=True)
    subprocess.run(["gh", "run", "download", run, "--repo", repo, "--name", "videos", "--dir", str(into)],
                   check=True)


def read_sums(path: Path) -> dict:
    """A SHA256SUMS.txt: each file's name and its hash."""
    return {name: digest for digest, name in (line.split(maxsplit=1) for line in path.read_text().splitlines())}


def fetch(into: Path, wanted: list):
    """Puts the newest copy of each wanted video in `into`."""
    into.mkdir(parents=True, exist_ok=True)
    if any(into.iterdir()):
        sys.exit(f"{into} isn't empty")
    fetch_artifact(into)
    have = {n: d for n, d in read_inputs(into).items() if n in wanted}
    for name in have:
        if missing := [f for f in outputs(name) if not (into / f).is_file()]:
            sys.exit(f"The artifact lists {name} but not its {', '.join(missing)}")
    if rest := [n for n in wanted if n not in have]:
        with tempfile.TemporaryDirectory() as d:
            site = Path(d)
            download(INPUTS, site)
            download(SUMS, site)
            listed, sums = read_inputs(site), read_sums(site / SUMS)
        for name in rest:
            if name not in listed:
                print(f"::warning::{name} hasn't been made yet: the next release makes it")
                continue
            for f in outputs(name):
                download(f, into)
                if sha256(into / f) != sums.get(f):
                    sys.exit(f"{SITE}{f} isn't the file its {SUMS} lists")
            have[name] = listed[name]
            print(f"{name}: from the live site", flush=True)
    if not have:
        sys.exit("No videos were found")
    # Only the wanted videos: one whose script was deleted goes too.
    keep = {f for n in have for f in outputs(n)}
    for f in into.iterdir():
        if f.name not in keep:
            f.unlink()
    (into / INPUTS).write_text("".join(f"{d} {n}\n" for n, d in sorted(have.items())))
    (into / SUMS).write_text("".join(f"{sha256(into / f)}  {f}\n" for f in sorted(keep | {INPUTS})))
    print(f"{len(have)} video(s) in {into}")


def wrong_on_site(folder: Path, full: bool) -> list:
    """The files of `folder`'s SHA256SUMS.txt that the live site doesn't
    serve (with `full`, whose bytes differ too)."""
    wrong = []
    sums = read_sums(folder / SUMS)
    for name, digest in [(SUMS, sha256(folder / SUMS)), *sums.items()]:
        try:
            if full or name == SUMS:
                with tempfile.TemporaryDirectory() as d:
                    download(name, Path(d))
                    good = sha256(Path(d) / name) == digest
            else:
                with urllib.request.urlopen(urllib.request.Request(SITE + name, method="HEAD"), timeout=60):
                    good = True
        except OSError as e:  # URLError and HTTPError are OSErrors
            print(f"{name}: {e}")
            good = False
        if not good:
            wrong.append(name)
    return wrong


def check(folder: Path, full: bool, tries: int = 6, wait: int = 120):
    for left in reversed(range(tries)):
        wrong = wrong_on_site(folder, full)
        if not wrong:
            print(f"{SITE} serves every file" + (", byte for byte" if full else ""))
            print((folder / SUMS).read_text())
            return
        print(f"Not right on the site: {', '.join(wrong)}", flush=True)
        if left:
            time.sleep(wait)
    sys.exit(f"{len(wrong)} file(s) aren't right at {SITE}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", type=Path, metavar="DIR")
    ap.add_argument("--check", action="store_true", help="check the live site against DIR's SHA256SUMS.txt instead of filling DIR")
    ap.add_argument("--full", action="store_true", help="with --check, download every file and compare its bytes")
    args = ap.parse_args()
    if args.check:
        check(args.folder, args.full)
    else:
        fetch(args.folder, sorted(p.stem for p in (HERE / "scripts").glob("*.toml")))


if __name__ == "__main__":
    main()
