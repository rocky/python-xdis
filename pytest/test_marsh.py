"""Check that what xdis.marsh writes can be read back, by xdis and by Python."""

import glob
import importlib.util
import marshal
import os

from datetime import datetime, timezone
from io import BytesIO

import pytest

from xdis import iscode
from xdis.codetype import codeType2Portable
import xdis.load
from xdis.load import load_module, write_bytecode_file
from xdis.magics import by_version, magic2int
from xdis.marsh import dumps
from xdis.unmarshal import load_code
from xdis.version_info import IS_GRAAL, IS_PYPY, PYTHON_VERSION_TRIPLE

TEST_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "test")

CODE_FIELDS = """co_argcount co_posonlyargcount co_kwonlyargcount co_nlocals
co_stacksize co_flags co_code co_consts co_names co_varnames co_freevars
co_cellvars co_filename co_name co_qualname co_firstlineno co_linetable
co_exceptiontable""".split()

SOURCE = '''
import os.path as path

class Shape:
    """Docstring"""
    squares = [i * i for i in range(3)]
    getters = [lambda: j for j in range(3)]

    def cls(self):
        return __class__

def scale(a, b=1.5, /, c=2j, *args, d=True, **kwargs):
    total = 0
    try:
        for x in (1, 2**40, -(2**70), None, ..., b"\\xff\\0"):
            total += x in {1, "k", 2**33}
    except TypeError:
        total = "é😀" + "a" * 300
    return lambda: (a, args, kwargs, d, total)

NAMES = scale(1)()
'''


def as_tuple(x):
    """Turn a code object, and all that is in it, into something that can be
    compared by both value and type."""
    if iscode(x):
        return tuple((name, as_tuple(getattr(x, name, None))) for name in CODE_FIELDS)
    if isinstance(x, tuple):
        return tuple(map(as_tuple, x))
    if isinstance(x, (set, frozenset)):
        return sorted(repr(as_tuple(item)) for item in x)
    return repr(x)


@pytest.mark.parametrize(
    "version",
    ["3.3", "3.4", "3.6", "3.7", "3.8", "3.9", "3.10", "3.11", "3.12", "3.13", "3.14"]
    + ["3.15", "pypy39", "pypy310"],
)
def test_write_bytecode_file_roundtrip(version, tmp_path):
    if version == f"{PYTHON_VERSION_TRIPLE[0]}.{PYTHON_VERSION_TRIPLE[1]}":
        pytest.skip("Python itself reads this version")
    paths = sorted(glob.glob(os.path.join(TEST_DIR, f"bytecode_{version}", "*.pyc")))
    assert paths
    checked = 0
    for path in paths[:25]:
        _, _, magic_int, code, *_ = load_module(path)
        if magic_int == 3401:
            # An alpha of Python 3.8, from before positional-only parameters.
            continue
        new_path = str(tmp_path / os.path.basename(path))
        write_bytecode_file(new_path, code, magic_int)
        assert as_tuple(load_module(new_path)[3]) == as_tuple(code), path
        checked += 1
    assert checked


@pytest.mark.parametrize("text", ["text", "caf\xe9", "\u4e2d\u56fd", "\U0001f600"])
@pytest.mark.parametrize("type_code", [b"s", b"u"])
def test_python2_strings(type_code, text):
    """Python 2 str and unicode constants are written as they were read."""
    data = text.encode("utf-8")
    marshaled = type_code + len(data).to_bytes(4, "little") + data
    value = load_code(BytesIO(marshaled), magic2int(by_version["2.7"]))
    assert dumps(value, python_version=(2, 7)) == marshaled


def test_python2_file_with_non_ascii_string(tmp_path):
    path = os.path.join(TEST_DIR, "bytecode_2.7", "01_unicode.pyc")
    _, timestamp, magic_int, code, *_ = load_module(path)
    new_path = str(tmp_path / "01_unicode.pyc")
    write_bytecode_file(new_path, code, magic_int, timestamp)
    with open(path, "rb") as old, open(new_path, "rb") as new:
        assert new.read() == old.read()


@pytest.mark.parametrize(
    ("timestamp", "expected"),
    [(0, 0), (42, 42), (datetime(1970, 1, 1, tzinfo=timezone.utc), 0), (None, 1234)],
)
def test_write_bytecode_file_timestamp(timestamp, expected, tmp_path, monkeypatch):
    if timestamp is None:
        class FixedDatetime(datetime):
            @classmethod
            def now(cls):
                return cls.fromtimestamp(1234, timezone.utc)

        monkeypatch.setattr(xdis.load, "datetime", FixedDatetime)

    path = str(tmp_path / "timestamp.pyc")
    code = compile("answer = 42", "timestamp.py", "exec")
    magic_int = magic2int(importlib.util.MAGIC_NUMBER)
    write_bytecode_file(path, code, magic_int, compilation_ts=timestamp)
    assert load_module(path)[1] == expected


@pytest.mark.skipif(IS_PYPY or IS_GRAAL, reason="Compares with CPython's marshal")
def test_python_reads_code():
    """The Python that we are running can read, and run, the code we write."""
    native = compile(SOURCE, "<é>", "exec")
    for code in (native, codeType2Portable(native)):
        result = marshal.loads(dumps(code))
        assert as_tuple(result) == as_tuple(native)
        # This one also compares what is kept for each variable.
        assert result == native
        namespace = {"__name__": "test"}
        exec(result, namespace)
        assert namespace["NAMES"] == (1, (), {}, True, 1)
        assert namespace["Shape"].squares == [0, 1, 4]


@pytest.mark.parametrize(
    "value",
    [
        (None, True, False, ..., StopIteration),
        (0, 1, -1, 2**31 - 1, 2**31, -(2**31), -(2**31) - 1, 2**64, -(2**100)),
        (0.0, -0.0, 0.1, 1e300, float("inf"), 5j, -1.5 - 2j),
        (b"", b"a\xff\0", "", "a", "é", "😀", "\ud800", "a" * 300, "é" * 300),
        tuple(range(300)),
        ((), ((),), [1, [2]], {"a": 1, 2: (3,)}, {4}, frozenset(["b", 5])),
    ],
)
def test_python_reads_value(value):
    assert as_tuple(marshal.loads(dumps(value))) == as_tuple(value)


def test_shared_objects():
    """Objects that are met again are written as a reference to the first."""
    shared = ("name", 2.5)
    value = (shared, "name", [shared, shared], shared)
    result = marshal.loads(dumps(value))
    assert result == value
    assert result[0] is result[3] is result[2][0]
