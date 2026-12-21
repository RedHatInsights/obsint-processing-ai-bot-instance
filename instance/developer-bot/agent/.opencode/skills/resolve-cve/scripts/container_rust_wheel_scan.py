#!/usr/bin/env python3
"""Inspect a published container image for Rust crate evidence in Python wheels.

This is a direct-image fallback for CVEs where Lightwell package access fails or
is explicitly out of scope. It records observable evidence from the runtime image
and keeps the verdict conservative for stripped native extensions.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable


NATIVE_SUFFIXES = (".so", ".pyd", ".dylib")
PYTHON_SITE_RE = re.compile(r"(?:^|/)site-packages/")


@dataclass
class Finding:
    path: str
    kind: str
    evidence: str


@dataclass(frozen=True)
class CratePattern:
    label: str
    regex: bytes


@dataclass
class PythonPackage:
    name: str
    version: str
    metadata: str
    native_extensions: list[str]


def run(command: list[str], *, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=str(cwd) if cwd else None,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )


def require(command: str) -> None:
    if not shutil.which(command):
        raise RuntimeError(f"{command} is required")


def image_ref(image: str) -> str:
    return image if "://" in image else f"docker://{image}"


def copy_image_to_dir(image: str, target: Path, *, os_name: str, arch: str) -> None:
    require("skopeo")
    completed = run(
        [
            "skopeo",
            "copy",
            "--override-os",
            os_name,
            "--override-arch",
            arch,
            image_ref(image),
            f"dir:{target}",
        ]
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).strip().splitlines()
        raise RuntimeError("skopeo copy failed: " + (detail[-1][:500] if detail else "unknown error"))


def extract_layers(image_dir: Path, root: Path) -> list[str]:
    manifest = json.loads((image_dir / "manifest.json").read_text(encoding="utf-8"))
    layers = [layer["digest"] for layer in manifest.get("layers", [])]
    extracted: list[str] = []
    for digest in layers:
        algorithm, value = digest.split(":", 1)
        candidates = [image_dir / value, image_dir / digest.replace(":", "_")]
        layer_path = next((candidate for candidate in candidates if candidate.exists()), None)
        if layer_path is None:
            raise RuntimeError(f"layer blob missing for {digest}")
        completed = run(["tar", "-xf", str(layer_path), "-C", str(root)])
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout).strip().splitlines()
            raise RuntimeError("layer extraction failed: " + (detail[-1][:500] if detail else digest))
        apply_whiteouts(root)
        extracted.append(f"{algorithm}:{value}")
    return extracted


def apply_whiteouts(root: Path) -> None:
    for whiteout in list(root.rglob(".wh.*")):
        if whiteout.name == ".wh..wh..opq":
            for child in whiteout.parent.iterdir():
                if child != whiteout:
                    remove_path(child)
            whiteout.unlink(missing_ok=True)
            continue
        target = whiteout.with_name(whiteout.name[4:])
        remove_path(target)
        whiteout.unlink(missing_ok=True)


def remove_path(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)
    else:
        path.unlink(missing_ok=True)


def parse_metadata(path: Path) -> tuple[str, str] | None:
    name = version = None
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        lower = line.lower()
        if lower.startswith("name:"):
            name = line.split(":", 1)[1].strip()
        elif lower.startswith("version:"):
            version = line.split(":", 1)[1].strip()
        if name and version:
            return name, version
    return None


def distribution_path_pattern(name: str) -> str:
    """Return a path regex for a Python distribution name.

    Distribution names normalize ``-``, ``_`` and ``.`` together, while package
    paths can also split dotted names into directories. Build the pattern from
    unescaped pieces; replacing after ``re.escape`` creates broken expressions
    such as ``my\\[-_.]+pkg``.
    """
    parts = [part for part in re.split(r"[-_.]+", name) if part]
    return r"[-_./]+".join(re.escape(part) for part in parts) if parts else re.escape(name)


def python_packages(root: Path) -> list[PythonPackage]:
    packages: list[PythonPackage] = []
    for metadata in root.rglob("*.dist-info/METADATA"):
        parsed = parse_metadata(metadata)
        if not parsed:
            continue
        name, version = parsed
        site = metadata.parent.parent
        normalized = distribution_path_pattern(name)
        native: list[str] = []
        for candidate in site.rglob("*"):
            if not candidate.is_file() or candidate.suffix not in NATIVE_SUFFIXES:
                continue
            if re.search(normalized, candidate.as_posix(), re.IGNORECASE):
                native.append(candidate.relative_to(root).as_posix())
        packages.append(
            PythonPackage(
                name=name,
                version=version,
                metadata=metadata.relative_to(root).as_posix(),
                native_extensions=sorted(native),
            )
        )
    return sorted(packages, key=lambda package: (package.name.lower(), package.version))


def file_candidates(root: Path) -> Iterable[Path]:
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix().lower()
        if PYTHON_SITE_RE.search(rel) or path.suffix in NATIVE_SUFFIXES:
            yield path


def crate_patterns(crate: str, extras: list[str]) -> list[CratePattern]:
    names = [crate, crate.replace("-", "_"), *extras]
    patterns: list[CratePattern] = []
    for name in dict.fromkeys(names):
        encoded = name.encode()
        # Avoid raw substring hits such as rand/random, log/catalog or
        # time/runtime. Permit Cargo registry/source path forms like
        # `/rand-0.8.5/` by allowing a version delimiter (`-` + digit) after the
        # crate name; do not match sibling crates such as `rand_core`.
        regex = (
            rb"(?<![A-Za-z0-9_.-])"
            + re.escape(encoded)
            + rb"(?=$|[^A-Za-z0-9_.-]|-[0-9])"
        )
        patterns.append(CratePattern(label=name, regex=regex))
    return patterns


def scan_file(path: Path, root: Path, patterns: list[CratePattern]) -> list[Finding]:
    rel = path.relative_to(root).as_posix()
    try:
        data = path.read_bytes()
    except OSError:
        return []
    findings: list[Finding] = []
    for pattern in patterns:
        if re.search(pattern.regex, data):
            findings.append(
                Finding(
                    path=rel,
                    kind="native-binary" if path.suffix in NATIVE_SUFFIXES else "text-reference",
                    evidence=pattern.label,
                )
            )
    return findings


def syft_inventory(image: str) -> dict[str, object] | None:
    if not shutil.which("syft"):
        return None
    completed = run(["syft", image_ref(image), "--from", "registry", "-o", "json"])
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).strip().splitlines()
        return {"error": detail[-1][:500] if detail else "syft failed"}
    try:
        data = json.loads(completed.stdout)
    except json.JSONDecodeError:
        return {"error": "syft returned non-json output"}
    artifacts = data.get("artifacts") or []
    return {
        "package_count": len(artifacts),
        "python_packages": [
            {"name": item.get("name"), "version": item.get("version"), "type": item.get("type")}
            for item in artifacts
            if item.get("type") in {"python", "python-pkg"}
        ],
    }


def status_from_findings(findings: list[Finding]) -> str:
    if any(finding.kind == "native-binary" for finding in findings):
        return "native_evidence_found"
    if findings:
        return "text_reference_found"
    return "not_found"


def scan(args: argparse.Namespace) -> int:
    patterns = crate_patterns(args.crate, args.extra_pattern)
    with tempfile.TemporaryDirectory(prefix="container-rust-wheel-scan-", dir=args.tmpdir) as tmp:
        tmp_path = Path(tmp)
        image_dir = tmp_path / "image"
        root = tmp_path / "rootfs"
        image_dir.mkdir()
        root.mkdir()
        copy_image_to_dir(args.image, image_dir, os_name=args.os, arch=args.arch)
        layers = extract_layers(image_dir, root)
        packages = python_packages(root)
        native_extensions = sorted(
            path.relative_to(root).as_posix()
            for path in file_candidates(root)
            if path.suffix in NATIVE_SUFFIXES
        )
        findings: list[Finding] = []
        for path in file_candidates(root):
            findings.extend(scan_file(path, root, patterns))
        native_findings = [finding for finding in findings if finding.kind == "native-binary"]
        text_findings = [finding for finding in findings if finding.kind != "native-binary"]
        result = {
            "image": args.image,
            "platform": f"{args.os}/{args.arch}",
            "cve": args.cve,
            "crate": args.crate,
            "status": status_from_findings(findings),
            "layers_extracted": len(layers),
            "python_package_count": len(packages),
            "native_extension_count": len(native_extensions),
            "python_packages": [asdict(package) for package in packages],
            "native_extensions": native_extensions,
            "findings": [asdict(finding) for finding in findings],
            "native_findings": [asdict(finding) for finding in native_findings],
            "text_findings": [asdict(finding) for finding in text_findings],
            "syft": syft_inventory(args.image),
            "limitations": [
                "Only native-binary findings are runtime evidence. Text references are leads for source/build follow-up, not proof that vulnerable code is compiled into the runtime.",
                "A negative string/metadata scan does not prove absence inside stripped Rust native extensions.",
                "For conclusive absence, retain an exact Cargo-auditable inventory, exact build lockfile, or equivalent supplier/build metadata for the runtime binaries.",
            ],
        }
        print(json.dumps(result, indent=2, sort_keys=True))
        return 2 if native_findings else 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--image", required=True, help="container image reference to inspect")
    p.add_argument("--crate", required=True, help="Rust crate name, for example bit-vec")
    p.add_argument("--cve", default="", help="CVE identifier for report context")
    p.add_argument("--os", default="linux", help="target OS for skopeo copy")
    p.add_argument("--arch", default="amd64", help="target architecture for skopeo copy")
    p.add_argument("--tmpdir", default=None, help="temporary directory parent")
    p.add_argument("--extra-pattern", action="append", default=[], help="additional string/byte pattern")
    return p


def main() -> int:
    try:
        return scan(parser().parse_args())
    except Exception as exc:  # noqa: BLE001 - compact machine-readable failure for task evidence.
        print(json.dumps({"ok": False, "error": str(exc)}, indent=2, sort_keys=True), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
