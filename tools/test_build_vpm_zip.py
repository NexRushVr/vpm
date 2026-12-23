import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

from build_vpm_zip import build, meta_guid, parse_tag, same_content


REPO = Path(__file__).resolve().parents[1]
COMMIT_TIME = 1_797_999_666  # 2026-12-23 04:21:06 UTC


class BuildVpmZipTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=REPO)
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.package = self.root / "Package"
        editor = self.package / "Editor"
        editor.mkdir(parents=True)
        (editor / "A.cs").write_bytes(b"class A {}\n")
        (editor / "A.cs.meta").write_bytes(b"fileFormatVersion: 2\n")
        (self.package / "Editor.meta").write_bytes(b"fileFormatVersion: 2\n")
        self.manifest = self.root / "package.json"
        self.fields = {
            "name": "com.example.pkg",
            "displayName": "Example Package",
            "version": "0.2.3",
            "unity": "2022.3",
            "description": "An example Unity package.",
            "author": {"name": "Example"},
            "license": "MIT",
            "vpmDependencies": {"com.vrchat.avatars": ">=3.0.0"},
        }
        self.write_manifest(self.fields)
        self.readme = self.root / "README.md"
        self.readme.write_bytes(b"# Example Package\n")

    def write_manifest(self, fields):
        self.manifest.write_text(json.dumps(fields), encoding="utf-8")

    def build_zip(self, tag="v0.2.3", out="dist", timestamp=COMMIT_TIME):
        return build(self.package, self.manifest, self.readme, tag, self.root / out, timestamp)

    def run_builder(self, *args, cwd=None):
        return subprocess.run(
            [sys.executable, "-I", REPO / "tools" / "build_vpm_zip.py", *args],
            cwd=cwd, capture_output=True, text=True, check=False,
        )

    def test_parse_tag(self):
        self.assertEqual(parse_tag("v0.2.3"), ("0.2.3", "0.2.3"))
        self.assertEqual(parse_tag("v0.2.3-beta.1"), ("0.2.3", "0.2.3-beta.1"))
        for tag in ("v0.2.3-beta", "0.2.3", "v0.2", "v0.2.3-rc.1", "v00.2.3"):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                parse_tag(tag)

    def test_zip_layout(self):
        expected = [
            "package.json", "package.json.meta", "README.md", "README.md.meta",
            "Editor.meta", "Editor/A.cs", "Editor/A.cs.meta",
        ]
        with zipfile.ZipFile(self.build_zip()) as archive:
            self.assertEqual(archive.namelist(), sorted(expected))
            self.assertEqual(archive.read("Editor/A.cs"), b"class A {}\n")
            self.assertEqual(archive.read("README.md"), self.readme.read_bytes())

    def test_version_written(self):
        path = self.build_zip(tag="v0.2.3-beta.1")
        self.assertEqual(path.name, "com.example.pkg-0.2.3-beta.1.zip")
        with zipfile.ZipFile(path) as archive:
            self.assertEqual(
                json.loads(archive.read("package.json")),
                {**self.fields, "version": "0.2.3-beta.1"},
            )
        self.assertEqual(json.loads(self.manifest.read_bytes()), self.fields)

    def test_version_mismatch(self):
        with self.assertRaisesRegex(
            SystemExit, r"package\.json says 0\.2\.3 but the tag is v0\.2\.4"
        ):
            self.build_zip(tag="v0.2.4")

    def test_manifest_required_fields(self):
        for field in ("name", "displayName", "version", "unity", "description", "author", "license"):
            with self.subTest(field=field):
                fields = self.fields.copy()
                del fields[field]
                self.write_manifest(fields)
                with self.assertRaisesRegex(SystemExit, f"required field: {field}"):
                    self.build_zip()

    def test_manifest_rejects_invalid_values(self):
        invalid = (
            ("displayName", ""),
            ("description", False),
            ("license", " "),
            ("unity", None),
            ("unity", "2022.3.1"),
            ("author", 0),
            ("author", ""),
            ("author", {"name": ""}),
            ("author", {"name": 0}),
            ("author", {"url": "https://example.com"}),
            ("vpmDependencies", None),
            ("vpmDependencies", {"com.example.other": 1}),
        )
        for index, (field, value) in enumerate(invalid):
            with self.subTest(field=field, value=value):
                self.write_manifest({**self.fields, field: value})
                with self.assertRaisesRegex(SystemExit, rf"^VPM ZIP NOT BUILT: .*{field}\b"):
                    self.build_zip(out=f"invalid-{index}")

    def test_skips_dotfiles_and_dot_directories(self):
        for folder in (self.package, self.package / "Editor"):
            (folder / ".hidden").write_bytes(b"hidden file")
            hidden_dir = folder / ".hidden-dir"
            hidden_dir.mkdir()
            (hidden_dir / "visible.cs").write_bytes(b"hidden inside a directory")
        with zipfile.ZipFile(self.build_zip()) as archive:
            self.assertIn("Editor/A.cs", archive.namelist())
            for name in archive.namelist():
                self.assertFalse(any(part.startswith(".") for part in name.split("/")), name)

    def test_refuses_package_directory_resolving_to_working_directory(self):
        for index, package_dir in enumerate((".", self.package, Path("Editor", ".."))):
            with self.subTest(package_dir=package_dir):
                result = self.run_builder(
                    "--package-dir", package_dir, "--manifest", self.manifest,
                    "--tag", "v0.2.3", "--out", self.root / f"output-{index}",
                    "--timestamp", str(COMMIT_TIME),
                    cwd=self.package,
                )
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertRegex(result.stderr, r"^VPM ZIP NOT BUILT: .*working directory")

    def test_refuses_package_json_in_folder(self):
        (self.package / "package.json").write_bytes(b"{}")
        with self.assertRaisesRegex(SystemExit, r"already contains package\.json"):
            self.build_zip()

    def test_reproducible(self):
        first = self.build_zip(out="first")
        second = self.build_zip(out="second")
        self.assertEqual(
            hashlib.sha256(first.read_bytes()).hexdigest(),
            hashlib.sha256(second.read_bytes()).hexdigest(),
        )
        with zipfile.ZipFile(first) as archive:
            for entry in archive.infolist():
                self.assertEqual(entry.date_time, (2026, 12, 23, 4, 21, 6))
                self.assertEqual(entry.compress_type, zipfile.ZIP_DEFLATED)
                self.assertEqual(entry.external_attr, 0o644 << 16)

    def test_dates_differ_between_versions(self):
        dates = []
        for out, timestamp in (("old", COMMIT_TIME), ("new", COMMIT_TIME + 3600)):
            with zipfile.ZipFile(self.build_zip(out=out, timestamp=timestamp)) as archive:
                dates.append({entry.date_time for entry in archive.infolist()})
        self.assertEqual([len(found) for found in dates], [1, 1])
        self.assertNotEqual(*dates)

    def test_refuses_missing_or_fixed_date(self):
        for timestamp in (0, 5_000_000_000):
            with self.subTest(timestamp=timestamp), self.assertRaisesRegex(SystemExit, "not a commit time"):
                self.build_zip(timestamp=timestamp)
        result = self.run_builder(
            "--package-dir", self.package, "--manifest", self.manifest,
            "--tag", "v0.2.3", "--out", self.root / "no-date",
        )
        self.assertEqual(result.returncode, 1)
        self.assertRegex(result.stderr, "--timestamp")

    def test_meta_guid(self):
        guid = hashlib.md5(b"com.example.pkg/package.json").hexdigest()
        self.assertEqual(meta_guid("com.example.pkg", "package.json"), guid)
        with zipfile.ZipFile(self.build_zip()) as archive:
            self.assertIn(f"guid: {guid}\n".encode(), archive.read("package.json.meta"))

    def test_out_not_overwritten(self):
        out = self.root / "dist"
        out.mkdir()
        zip_path = out / "com.example.pkg-0.2.3.zip"
        zip_path.write_bytes(b"already exists")
        with self.assertRaisesRegex(SystemExit, "already exists"):
            self.build_zip()
        self.assertEqual(zip_path.read_bytes(), b"already exists")

    def test_same_content(self):
        first = self.root / "first.zip"
        second = self.root / "second.zip"
        with zipfile.ZipFile(first, "w", compression=zipfile.ZIP_STORED) as archive:
            archive.writestr("Editor/A.cs", b"class A {}\r\n")
            archive.writestr("clip.ANIM", b"clip\r\n")

        cases = (
            (b"class A {}\n", b"clip\r\n", "clip.ANIM", True),
            (b"class B {}\n", b"clip\r\n", "clip.ANIM", False),
            (b"class A {}\n", b"clip\n", "clip.ANIM", True),
            (b"class A {}\n", b"clip\r\n", "other.ANIM", False),
        )
        for script, clip, clip_name, expected in cases:
            with self.subTest(script=script, clip=clip, clip_name=clip_name):
                if second.exists():
                    second.unlink()
                with zipfile.ZipFile(second, "x", compression=zipfile.ZIP_DEFLATED) as archive:
                    archive.writestr(clip_name, clip)
                    archive.writestr("Editor/A.cs", script)
                self.assertEqual(same_content(first, second), expected)


    def test_compare_normalizes_crlf_only_for_text_suffixes(self):
        cases = (
            ("script.cs", True),
            ("texture.renderTexture", True),
            ("controller.OVERRIDECONTROLLER", True),
            ("library.dll", False),
            ("data.unknown", False),
            ("data", False),
        )
        for entry, expected in cases:
            with self.subTest(entry=entry):
                first = self.root / f"{entry}-lf.zip"
                second = self.root / f"{entry}-crlf.zip"
                for path, data in ((first, b"line\n"), (second, b"line\r\n")):
                    with zipfile.ZipFile(path, "x") as archive:
                        archive.writestr(entry, data)
                result = self.run_builder("--compare", first, second)
                self.assertEqual(result.returncode, 0 if expected else 1)
                self.assertEqual(result.stderr, "")

    def test_compare_refuses_damaged_zip(self):
        entry = "member.txt"
        for compression, first_byte in ((zipfile.ZIP_DEFLATED, 0x07), (zipfile.ZIP_STORED, 0)):
            with self.subTest(compression=compression):
                valid = self.root / f"valid-{compression}.zip"
                with zipfile.ZipFile(valid, "x", compression=compression) as archive:
                    archive.writestr(entry, b"member data")
                data = bytearray(valid.read_bytes())
                # The member data follows the 30-byte local header and filename.
                data[30 + len(entry)] = first_byte
                damaged = self.root / f"damaged-{compression}.zip"
                damaged.write_bytes(data)

                result = self.run_builder("--compare", valid, damaged)
                self.assertEqual(result.returncode, 1)
                self.assertRegex(result.stderr, r"^VPM ZIP NOT BUILT: .+")
                self.assertNotIn("Traceback", result.stderr)


class ReadmeTests(unittest.TestCase):
    def test_caller_passes_dispatch_token_explicitly(self):
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        caller = readme.split("```yaml\n", 1)[1].split("\n```", 1)[0]
        self.assertNotIn("secrets: inherit", caller)
        self.assertIn(
            "    secrets:\n      VPM_DISPATCH_TOKEN: ${{ secrets.VPM_DISPATCH_TOKEN }}", caller
        )

    def test_documents_listing_setup_and_release_requirements(self):
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        for instruction in (
            "## First-time setup",
            "**Settings** > **Pages**",
            "**Source** to **GitHub Actions**",
            "In each package repository, set the `VPM_DISPATCH_TOKEN` repository secret",
            "Add a repository to `source.json` only after it has at least one published release",
            "fails on repositories with zero releases",
            "Keep GitHub immutable releases disabled",
            "attaches the ZIP after the release is published",
        ):
            with self.subTest(instruction=instruction):
                self.assertIn(instruction, readme)


if __name__ == "__main__":
    unittest.main()
