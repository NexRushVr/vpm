"""Build and compare ZIP archives for VRChat Package Manager releases."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import stat
import time
import zipfile
import zlib


NUMBER = r"(?:0|[1-9][0-9]*)"
TAG = re.compile(rf"v(?P<version>(?P<base>{NUMBER}\.{NUMBER}\.{NUMBER})(?:-beta\.{NUMBER})?)")
REQUIRED_FIELDS = ("name", "displayName", "version", "unity", "description", "author", "license")
TEXT_SUFFIXES = {
    ".cs", ".md", ".txt", ".json", ".asmdef", ".asmref", ".shader", ".cginc",
    ".hlsl", ".meta", ".yml", ".yaml", ".prefab", ".controller", ".anim",
    ".asset", ".mat", ".rendertexture", ".overridecontroller", ".mask",
    ".physicmaterial", ".unity", ".uss", ".uxml", ".xml", ".html", ".js", ".css",
}


def parse_tag(tag: str) -> tuple[str, str]:
    match = TAG.fullmatch(tag)
    if match is None:
        raise ValueError(f"invalid tag {tag!r}; expected vX.Y.Z or vX.Y.Z-beta.N")
    return match["base"], match["version"]


def meta_guid(package_name: str, filename: str) -> str:
    return hashlib.md5(f"{package_name}/{filename}".encode()).hexdigest()


def unity_meta(package_name: str, filename: str) -> bytes:
    return (
        "fileFormatVersion: 2\n"
        f"guid: {meta_guid(package_name, filename)}\n"
        "TextScriptImporter:\n"
        "  externalObjects: {}\n"
        "  userData: \n"
        "  assetBundleName: \n"
        "  assetBundleVariant: \n"
    ).encode("utf-8")


def refuse_links(path: Path) -> None:
    # Check each component before inspecting its descendants. On Windows this
    # also catches directory junctions and other reparse points.
    for component in [*reversed(path.absolute().parents), path.absolute()]:
        try:
            info = component.lstat()
        except FileNotFoundError:
            return
        if stat.S_ISLNK(info.st_mode) or (
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError(f"symlink or reparse point: {component}")


def package_entries(package_dir: Path, generated: dict[str, bytes]) -> dict[str, Path]:
    if not package_dir.is_dir():
        raise ValueError(f"package directory does not exist: {package_dir}")
    reserved = {name.casefold() for name in generated}
    files = {}
    directories = [package_dir]
    while directories:
        for path in directories.pop().iterdir():
            if path.name.startswith("."):
                continue
            refuse_links(path)
            name = path.relative_to(package_dir).as_posix()
            if name.casefold() in reserved:
                raise ValueError(f"package directory already contains {name}")
            if path.is_dir():
                directories.append(path)
            elif path.is_file():
                files[name] = path
            else:
                raise ValueError(f"unsupported file type: {path}")
    return files


def zip_date(timestamp: int) -> tuple[int, ...]:
    # Unity decides from file dates whether scripts changed, and VCC keeps the
    # dates from the ZIP. With one fixed date in every version, an update can
    # keep running the old compiled code.
    if not 1_500_000_000 <= timestamp < 4_300_000_000:  # a ZIP cannot store dates after 2107
        raise ValueError(f"{timestamp} is not a commit time")
    return time.gmtime(timestamp)[:6]


def build(package_dir: Path, manifest: Path, readme: Path | None, tag: str, out: Path, timestamp: int) -> Path:
    try:
        return write_package(package_dir, manifest, readme, tag, out, timestamp)
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile) as error:
        raise SystemExit(f"VPM ZIP NOT BUILT: {error}") from None


def validate_manifest_values(fields: dict) -> None:
    for field in ("displayName", "description", "license"):
        value = fields[field]
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"package.json {field} must be a non-empty string")

    unity = fields["unity"]
    if not isinstance(unity, str) or not re.fullmatch(r"\d{4}\.\d+", unity):
        raise ValueError("package.json unity must use YYYY.M format")

    author = fields["author"]
    author_name = author.get("name") if isinstance(author, dict) else author
    if not isinstance(author_name, str) or not author_name.strip():
        raise ValueError("package.json author must be a non-empty string or an object with a non-empty name")

    if "vpmDependencies" in fields:
        dependencies = fields["vpmDependencies"]
        if not isinstance(dependencies, dict) or not all(
            isinstance(version, str) for version in dependencies.values()
        ):
            raise ValueError("package.json vpmDependencies must be an object mapping strings to strings")


def write_package(
    package_dir: Path, manifest: Path, readme: Path | None, tag: str, out: Path, timestamp: int
) -> Path:
    base, version = parse_tag(tag)
    date = zip_date(timestamp)
    for path in (package_dir, manifest, out):
        refuse_links(path)
    if readme is not None:
        refuse_links(readme)
    if package_dir.resolve() == Path.cwd().resolve():
        raise ValueError("package directory must not be the current working directory")

    fields = json.loads(manifest.read_text(encoding="utf-8-sig"))
    if not isinstance(fields, dict):
        raise ValueError("package.json must contain a JSON object")
    for field in REQUIRED_FIELDS:
        if field not in fields:
            raise ValueError(f"package.json is missing required field: {field}")
    if fields["version"] != base:
        raise ValueError(f"package.json says {fields['version']} but the tag is {tag}")
    name = fields["name"]
    if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", name):
        raise ValueError("package.json contains an invalid package name")
    validate_manifest_values(fields)
    fields["version"] = version

    generated = {"package.json": (json.dumps(fields, indent=2) + "\n").encode("utf-8")}
    if readme is not None:
        generated["README.md"] = readme.read_bytes()
    for filename in list(generated):
        generated[f"{filename}.meta"] = unity_meta(name, filename)
    files = package_entries(package_dir, generated)

    out.mkdir(parents=True, exist_ok=True)
    destination = out / f"{name}-{version}.zip"
    try:
        output = destination.open("xb")
    except FileExistsError:
        raise ValueError(f"output already exists: {destination}") from None
    try:
        with output, zipfile.ZipFile(output, "w") as archive:
            for filename in sorted(generated.keys() | files.keys()):
                entry = zipfile.ZipInfo(filename, date)
                entry.create_system = 3
                entry.compress_type = zipfile.ZIP_DEFLATED
                entry.external_attr = 0o644 << 16
                data = generated[filename] if filename in generated else files[filename].read_bytes()
                archive.writestr(entry, data)
    except BaseException:
        destination.unlink()
        raise
    return destination


def same_content(a: Path, b: Path) -> bool:
    refuse_links(a)
    refuse_links(b)
    with zipfile.ZipFile(a) as first, zipfile.ZipFile(b) as second:
        first_entries = sorted(first.infolist(), key=lambda entry: entry.filename)
        second_entries = sorted(second.infolist(), key=lambda entry: entry.filename)
        if [entry.filename for entry in first_entries] != [entry.filename for entry in second_entries]:
            return False
        for left, right in zip(first_entries, second_entries):
            left_data = first.read(left)
            right_data = second.read(right)
            if Path(left.filename).suffix.lower() in TEXT_SUFFIXES:
                left_data = left_data.replace(b"\r\n", b"\n")
                right_data = right_data.replace(b"\r\n", b"\n")
            if left_data != right_data:
                return False
    return True


class ArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise SystemExit(f"VPM ZIP NOT BUILT: {message}")


def main() -> int:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--package-dir", type=Path)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--readme", type=Path)
    parser.add_argument("--tag")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--timestamp", type=int, help="commit time of the tag: git log -1 --format=%%ct")
    parser.add_argument("--compare", type=Path, nargs=2, metavar=("A", "B"))
    args = parser.parse_args()
    required = (args.package_dir, args.manifest, args.tag, args.out, args.timestamp)
    if args.compare is not None:
        if any(value is not None for value in (*required, args.readme)):
            parser.error("--compare cannot be combined with build options")
        try:
            return int(not same_content(*args.compare))
        except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, zlib.error) as error:
            parser.error(str(error))
    if not all(required):
        parser.error("--package-dir, --manifest, --tag, --out and --timestamp are required to build a ZIP")

    path = build(args.package_dir, args.manifest, args.readme, args.tag, args.out, args.timestamp)
    digest = hashlib.sha256()
    with path.open("rb") as archive:
        for chunk in iter(lambda: archive.read(1024 * 1024), b""):
            digest.update(chunk)
    print(f"{path} sha256 {digest.hexdigest()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
