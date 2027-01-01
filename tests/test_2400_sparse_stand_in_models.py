"""The stand-in model files of the tests must not fill the disk."""

import re
from pathlib import Path

from tests.sparse_files import bytes_on_disk, sparse_file

TESTS = Path(__file__).resolve().parent


def test_a_stand_in_model_has_its_size_and_header_but_hardly_any_disk_use(tmp_path):
    path = tmp_path / "model.ckpt"
    sparse_file(path, 639331213, b"PK\x03\x04")
    assert path.stat().st_size == 639331213
    with path.open("rb") as handle:
        assert handle.read(8) == b"PK\x03\x04\0\0\0\0"
    assert bytes_on_disk(path) < 4 * 1024 * 1024


def test_no_test_writes_a_stand_in_model_in_full():
    offenders = []
    for path in sorted(TESTS.glob("test_*.py")):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if re.search(r"\.truncate\([^)]", line):
                offenders.append(f"{path.name}:{number}")
    assert not offenders, "use tests.sparse_files.sparse_file: " + ", ".join(offenders)
