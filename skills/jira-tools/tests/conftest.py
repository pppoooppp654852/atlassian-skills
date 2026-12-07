"""Test configuration -- add scripts/src to sys.path for atlassian_tools package."""

import struct
import sys
import zlib
from pathlib import Path

import pytest

# Add scripts/src to path so `import atlassian_tools` works
_scripts_src = str(Path(__file__).parent.parent / "scripts" / "src")
if _scripts_src not in sys.path:
    sys.path.insert(0, _scripts_src)


def make_test_png(path: Path, width: int = 100, height: int = 100) -> Path:
    """Create a minimal valid PNG file (solid red, no Pillow needed)."""

    def _chunk(chunk_type: bytes, data: bytes) -> bytes:
        c = chunk_type + data
        crc = zlib.crc32(c) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + c + struct.pack(">I", crc)

    header = b"\x89PNG\r\n\x1a\n"
    ihdr = _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
    raw = b"".join(b"\x00" + b"\xff\x00\x00" * width for _ in range(height))
    idat = _chunk(b"IDAT", zlib.compress(raw))
    iend = _chunk(b"IEND", b"")

    path.write_bytes(header + ihdr + idat + iend)
    return path


@pytest.fixture
def test_png(tmp_path: Path) -> Path:
    """Create a temporary test PNG file."""
    return make_test_png(tmp_path / "test-image.png")
