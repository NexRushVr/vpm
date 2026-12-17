import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from build_vpm_zip import build, meta_guid, parse_tag, same_content


class BuildVpmZipTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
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

    def build_zip(self, tag="v0.2.3", out="dist"):
        return build(self.package, self.manifest, self.readme, tag, self.root / out)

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
                self.assertEqual(entry.date_time, (1980, 1, 1, 0, 0, 0))
                self.assertEqual(entry.compress_type, zipfile.ZIP_DEFLATED)
                self.assertEqual(entry.external_attr, 0o644 << 16)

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
            (b"class A {}\n", b"clip\n", "clip.ANIM", False),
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


if __name__ == "__main__":
    unittest.main()
