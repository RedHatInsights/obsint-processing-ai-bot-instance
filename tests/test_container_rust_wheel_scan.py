import importlib.util
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCANNER = (
    ROOT
    / "instance/developer-bot/agent/.opencode/skills/resolve-cve/scripts/container_rust_wheel_scan.py"
)


def load_scanner():
    spec = importlib.util.spec_from_file_location("container_rust_wheel_scan", SCANNER)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_container_rust_wheel_scanner_is_executable() -> None:
    assert SCANNER.is_file()
    assert SCANNER.stat().st_mode & 0o111


def test_container_rust_wheel_scanner_finds_crate_bytes(tmp_path: Path) -> None:
    scanner = load_scanner()
    dist = tmp_path / "usr/lib/python3.12/site-packages/cachebox-6.2.12.dist-info"
    dist.mkdir(parents=True)
    (dist / "METADATA").write_text("Name: cachebox\nVersion: 6.2.12\n")
    package = tmp_path / "usr/lib/python3.12/site-packages/cachebox"
    package.mkdir()
    extension = package / "cachebox.abi3.so"
    extension.write_bytes(b"ELF.../cargo/registry/src/bit-vec-0.9.1/src/lib.rs...dep-v0")

    packages = scanner.python_packages(tmp_path)
    findings = []
    for candidate in scanner.file_candidates(tmp_path):
        findings.extend(scanner.scan_file(candidate, tmp_path, scanner.crate_patterns("bit-vec", [])))

    assert packages[0].name == "cachebox"
    assert packages[0].version == "6.2.12"
    assert packages[0].native_extensions == [
        "usr/lib/python3.12/site-packages/cachebox/cachebox.abi3.so"
    ]
    assert findings[0].path == "usr/lib/python3.12/site-packages/cachebox/cachebox.abi3.so"
    assert findings[0].kind == "native-binary"
    assert scanner.status_from_findings(findings) == "native_evidence_found"


def test_container_rust_wheel_scanner_avoids_short_substring_false_positives(tmp_path: Path) -> None:
    scanner = load_scanner()
    package = tmp_path / "usr/lib/python3.12/site-packages/example"
    package.mkdir(parents=True)
    extension = package / "example.abi3.so"
    extension.write_bytes(b"random_entry_point catalog runtime")

    findings = []
    for crate in ("rand", "log", "time"):
        findings.extend(scanner.scan_file(extension, tmp_path, scanner.crate_patterns(crate, [])))

    assert findings == []
    extension.write_bytes(b"/cargo/registry/src/rand-0.8.5/src/lib.rs")
    findings = scanner.scan_file(extension, tmp_path, scanner.crate_patterns("rand", []))
    assert findings[0].kind == "native-binary"


def test_container_rust_wheel_scanner_separates_text_references(tmp_path: Path) -> None:
    scanner = load_scanner()
    package = tmp_path / "usr/lib/python3.12/site-packages/example"
    package.mkdir(parents=True)
    note = package / "METADATA"
    note.write_text("This package mentions rand-0.8.5 in documentation.\n")

    findings = scanner.scan_file(note, tmp_path, scanner.crate_patterns("rand", []))

    assert findings[0].kind == "text-reference"
    assert scanner.status_from_findings(findings) == "text_reference_found"


def test_container_rust_wheel_scanner_maps_separator_package_names(tmp_path: Path) -> None:
    scanner = load_scanner()
    dist = tmp_path / "usr/lib/python3.12/site-packages/ruamel.yaml-1.0.dist-info"
    dist.mkdir(parents=True)
    (dist / "METADATA").write_text("Name: ruamel.yaml\nVersion: 1.0\n")
    package = tmp_path / "usr/lib/python3.12/site-packages/ruamel/yaml"
    package.mkdir(parents=True)
    (package / "_ruamel_yaml.abi3.so").write_bytes(b"ELF")

    packages = scanner.python_packages(tmp_path)

    assert packages[0].native_extensions == [
        "usr/lib/python3.12/site-packages/ruamel/yaml/_ruamel_yaml.abi3.so"
    ]
