"""web-ui, Requirement "Vendored assets are pinned" (design D9): vendor/ holds
htmx and its SSE extension, pinned by sha256, and factoryd refuses to start
without them."""

import hashlib
from pathlib import Path

import pytest

from refinery.factoryd.app import create_app
from refinery.web.app import VENDOR_DIR, VendorError
from refinery.web.html import SCRIPTS
from tests.review.conftest import ReviewFactory


def listed(vendor: Path) -> dict[str, str]:
    """``SHA256SUMS``: file name -> sha256 (``sha256sum`` format)."""
    sums: dict[str, str] = {}
    for line in (vendor / "SHA256SUMS").read_text().splitlines():
        if line.strip():
            digest, name = line.split(maxsplit=1)
            sums[name.lstrip("*")] = digest
    return sums


def test_every_vendored_file_matches_its_checksum() -> None:
    sums = listed(VENDOR_DIR)
    assert set(SCRIPTS) <= set(sums), f"SHA256SUMS lacks {set(SCRIPTS) - set(sums)}"
    mismatched = [
        name
        for name, digest in sorted(sums.items())
        if not (VENDOR_DIR / name).is_file()
        or hashlib.sha256((VENDOR_DIR / name).read_bytes()).hexdigest() != digest
    ]
    assert mismatched == [], f"vendored files not matching SHA256SUMS: {mismatched}"


def test_every_vendored_script_is_listed() -> None:
    scripts = {p.name for p in VENDOR_DIR.glob("*.js")}
    assert scripts
    assert scripts <= set(listed(VENDOR_DIR))


def test_the_readme_gives_version_source_and_licence() -> None:
    readme = (VENDOR_DIR / "README.md").read_text()
    for name in listed(VENDOR_DIR):
        assert name in readme
    assert "0BSD" in readme
    assert "https://" in readme


def vendor_copy(tmp_path: Path, missing: str) -> Path:
    vendor = tmp_path / "vendor"
    vendor.mkdir()
    lines: list[str] = []
    for name in SCRIPTS:
        body = f"/* {name} */\n".encode()
        lines.append(f"{hashlib.sha256(body).hexdigest()}  {name}")
        if name != missing:
            (vendor / name).write_bytes(body)
    (vendor / "SHA256SUMS").write_text("\n".join(lines) + "\n")
    return vendor


@pytest.mark.parametrize("missing", SCRIPTS)
def test_factoryd_does_not_start_without_a_vendored_file(
    rf: ReviewFactory, tmp_path: Path, missing: str
) -> None:
    vendor = vendor_copy(tmp_path, missing)
    with pytest.raises(VendorError, match=missing.replace(".", r"\.")):
        create_app(rf.config, vendor_dir=vendor)


def test_factoryd_starts_with_every_vendored_file(
    rf: ReviewFactory, tmp_path: Path
) -> None:
    vendor = vendor_copy(tmp_path, missing="")
    create_app(rf.config, vendor_dir=vendor)  # does not raise
    (vendor / "SHA256SUMS").unlink()
    with pytest.raises(VendorError, match="SHA256SUMS"):
        create_app(rf.config, vendor_dir=vendor)
