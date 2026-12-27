import os.path as osp

from xdis.load import load_module


def code_objects(co):
    yield co
    for const in co.co_consts:
        if hasattr(const, "co_name"):
            yield from code_objects(const)


def test_co_positions_matches_cpython():
    """The values are what co_positions() returns in CPython 3.13."""
    path = osp.join(osp.dirname(__file__), "..", "test", "bytecode_3.13", "01_call_function.pyc")
    co = load_module(path)[3]
    function = next(c for c in code_objects(co) if c.co_name == "cmp_to_key")
    assert list(function.co_positions()) == (
        [(None, None, None, None), (19, 19, 0, 0)]
        + [(20, 22, 4, 26)] * 8
        + [(20, 20, 12, 18)] * 5
        + [(20, 22, 4, 26)] * 5
        + [(23, 23, 4, 10)]
    )


def test_graalpy_co_positions():
    """Verify Code311Graal.co_positions() decodes GraalPy srcOffsetTable positions."""
    path = osp.join(
        osp.dirname(__file__),
        "..",
        "test",
        "bytecode_graal312",
        "01_call_function.graalpy312.pyc",
    )
    co = load_module(path)[3]
    function = next(c for c in code_objects(co) if c.co_name == "cmp_to_key")
    assert list(function.co_positions()) == (
        [(20, 22, 4, 26)] * 5
        + [(20, 20, 12, 18)]
        + [(20, 22, 4, 26)] * 3
        + [(23, 23, 4, 10)] * 2
        + [(0, 0, 0, 0)]
    )
