from pathlib import Path

import pytest
from click.testing import CliRunner

from xdis.bin.pydisasm import main


@pytest.mark.parametrize("invalid", ["missing.pyc", "directory", "short.pyc"])
def test_invalid_input_fails_but_continues(tmp_path, invalid):
    (tmp_path / "directory").mkdir()
    (tmp_path / "short.pyc").write_bytes(b"abc")
    valid = Path(__file__).resolve().parents[1] / "test/bytecode_3.11/pydisasm-example.pyc"

    result = CliRunner().invoke(main, [str(tmp_path / invalid), str(valid)])

    assert result.exit_code == 3
    assert "Python bytecode 3.11" in result.output
