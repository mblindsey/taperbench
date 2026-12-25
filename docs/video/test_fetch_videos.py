"""Tests for fetch_videos.py, with a made-up site and artifact (no network):

    python3 -m unittest discover -s docs/video -p 'test_*.py'
"""

import contextlib
import hashlib
import io
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import fetch_videos as fv
from make_video import INPUTS, outputs, read_inputs


def fill(folder: Path, names: list, version: str):
    """A folder of made-up videos, as videos.yml or the site has them."""
    folder.mkdir()
    digest = hashlib.sha256(version.encode()).hexdigest()
    (folder / INPUTS).write_text("".join(f"{digest} {n}\n" for n in names))
    for f in [f for n in names for f in outputs(n)]:
        (folder / f).write_text(f"{version} {f}")
    (folder / fv.SUMS).write_text("".join(f"{fv.sha256(p)}  {p.name}\n" for p in sorted(folder.iterdir())))


class Fetch(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.out, self.site, self.artifact = (self.dir / n for n in ("out", "site", "artifact"))

        def from_site(name, into):
            if not (self.site / name).exists():
                raise OSError(f"404 {name}")
            shutil.copy(self.site / name, into / name)

        def from_artifact(into):
            if self.artifact.exists():
                (self.artifact / fv.SUMS).unlink(missing_ok=True)
                shutil.copytree(self.artifact, into, dirs_exist_ok=True)

        for name, fake in [("download", from_site), ("fetch_artifact", from_artifact)]:
            patch = mock.patch.object(fv, name, fake)
            patch.start()
            self.addCleanup(patch.stop)

    def fetch(self, wanted):
        with contextlib.redirect_stdout(io.StringIO()) as said:
            fv.fetch(self.out, wanted)
        return said.getvalue()

    def test_a_whole_artifact_needs_no_site(self):
        fill(self.artifact, ["a", "b"], "new")
        self.fetch(["a", "b"])
        self.assertEqual(sorted(read_inputs(self.out)), ["a", "b"])
        self.assertEqual(sorted(p.name for p in self.out.iterdir()),
                         sorted([*outputs("a"), *outputs("b"), INPUTS, fv.SUMS]))

    def test_a_video_the_last_run_missed_comes_from_the_site(self):
        fill(self.artifact, ["a"], "new")
        fill(self.site, ["a", "b"], "old")
        self.fetch(["a", "b"])
        self.assertEqual((self.out / "a.mp4").read_text(), "new a.mp4")
        self.assertEqual((self.out / "b.mp4").read_text(), "old b.mp4")
        inputs = read_inputs(self.out)
        self.assertNotEqual(inputs["a"], inputs["b"])

    def test_the_site_alone_is_enough_and_can_be_fetched_again(self):
        fill(self.site, ["a", "b"], "old")
        self.fetch(["a", "b"])
        shutil.rmtree(self.site)
        self.out.rename(self.site)
        self.fetch(["a", "b"])
        self.assertEqual((self.out / "b.vtt").read_text(), "old b.vtt")

    def test_a_deleted_scripts_video_goes_and_a_new_ones_is_reported(self):
        fill(self.artifact, ["a", "gone"], "new")
        fill(self.site, ["a", "gone"], "old")
        self.assertIn("fresh hasn't been made yet", self.fetch(["a", "fresh"]))
        self.assertEqual(list(read_inputs(self.out)), ["a"])
        self.assertFalse((self.out / "gone.mp4").exists())

    def test_it_fails_rather_than_leave_a_video_out(self):
        # Nothing anywhere, a file missing from the site, a damaged one.
        with self.assertRaises(OSError):
            self.fetch(["a"])
        fill(self.site, ["a"], "old")
        shutil.rmtree(self.out)
        (self.site / "a.mp4").write_text("cut sho")
        with self.assertRaises(SystemExit):
            self.fetch(["a"])
        shutil.rmtree(self.out)
        (self.site / "a.mp4").unlink()
        with self.assertRaises(OSError):
            self.fetch(["a"])

    def test_check_finds_a_wrong_file(self):
        fill(self.site, ["a"], "new")
        fill(self.out, ["a"], "new")
        self.assertEqual(fv.wrong_on_site(self.out, True), [])
        (self.site / "a.mp4").write_text("old")
        self.assertEqual(fv.wrong_on_site(self.out, True), ["a.mp4"])


class Artifact(unittest.TestCase):
    def test_only_a_main_runs_own_artifact_is_used(self):
        def made(n, day, branch="main", repo=1, **more):
            return {"id": n, "name": "videos", "expired": False, "created_at": f"2026-12-{day}T00:00:00Z",
                    "workflow_run": {"head_branch": branch, "head_repository_id": repo, "repository_id": 1}} | more

        listing = [made(1, 10), made(2, 12), made(3, 13, expired=True), made(4, 14, branch="x"),
                   made(5, 15, repo=2), made(6, 16, name="videos-old")]
        self.assertEqual(fv.newest_artifact({"artifacts": listing})["id"], 2)
        self.assertIsNone(fv.newest_artifact({"artifacts": listing[2:]}))


if __name__ == "__main__":
    unittest.main()
