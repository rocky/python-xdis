import os.path as osp
from dis import findlabels as findlabels_std

import pytest
from xdis import get_instructions_bytes, iscode, load_module
from xdis.cross_dis import findlabels
from xdis.op_imports import get_opcode_module
from xdis.version_info import IS_GRAAL, PYTHON_IMPLEMENTATION, PYTHON_VERSION_TRIPLE


@pytest.mark.skipif(IS_GRAAL, reason="Graal label finding is wonky")
@pytest.mark.skipif(
    PYTHON_VERSION_TRIPLE >= (3, 14),
    reason="Python >= 3.14 is not complete.",
)
def test_findlabels():
    code = findlabels.__code__.co_code
    opc = get_opcode_module(PYTHON_VERSION_TRIPLE, PYTHON_IMPLEMENTATION)

    assert findlabels(code, opc) == findlabels_std(code)


def find_code(code, name: str):
    """Return the first code object called ``name`` inside ``code``."""
    if code.co_name == name:
        return code
    for const in code.co_consts:
        if iscode(const):
            found = find_code(const, name)
            if found is not None:
                return found
    return None


# Python 3.11 added jumps that go backwards, and 3.12 added inline cache entries
# after FOR_ITER and SEND. The expected values for 3.11 to 3.13 are what
# dis.findlabels() gives in that version of Python.
@pytest.mark.skipif(IS_GRAAL, reason="Graal label finding is wonky")
@pytest.mark.parametrize(
    ("pyc_path", "code_name", "expected"),
    [
        ("bytecode_3.10/01_for_continue.pyc", "<module>", [14, 8]),
        ("bytecode_3.11/04_withas.py.pyc", "test_re_tests", [76, 6, 66]),
        ("bytecode_3.12/01_for_continue.pyc", "<module>", [26, 18]),
        ("bytecode_3.12/02_async_for.pyc", "a", [24, 14, 10]),
        ("bytecode_3.13/01_for_continue.pyc", "<module>", [28, 18]),
        ("bytecode_3.13/02_async_for.pyc", "a", [24, 14, 10]),
        ("bytecode_3.14/01_for_continue.pyc", "<module>", [28, 18]),
        ("bytecode_3.14/02_async_for.pyc", "a", [24, 14, 10]),
    ],
)
def test_jump_targets(pyc_path, code_name, expected):
    test_dir = osp.join(osp.dirname(osp.abspath(__file__)), "..", "test")
    version_tuple, _, _, module_code, implementation = load_module(
        osp.join(test_dir, pyc_path)
    )[:5]
    code = find_code(module_code, code_name)
    opc = get_opcode_module(version_tuple, implementation)

    # xdis has two of these: a general one, and the one that opcode modules use.
    assert findlabels(code.co_code, opc) == expected
    assert opc.findlabels(code.co_code, opc) == expected

    instructions = list(get_instructions_bytes(code, opc))
    marked = {inst.offset for inst in instructions if inst.is_jump_target}
    jumped_to = {inst.argval for inst in instructions if inst.optype == "jrel"}
    assert set(expected) <= marked
    assert jumped_to <= marked


# CONVERT_VALUE replaced the conversion bits of FORMAT_VALUE in 3.13;
# dis shows its operand as "str", "repr" or "ascii".
@pytest.mark.parametrize(
    ("pyc_path", "expected"),
    [
        ("bytecode_3.13/10_fstring.pyc", [(34, 2, "repr")]),
        ("bytecode_3.14/10_fstring.pyc", [(34, 2, "repr")]),
    ],
)
def test_convert_value_argrepr(pyc_path, expected):
    test_dir = osp.join(osp.dirname(osp.abspath(__file__)), "..", "test")
    version_tuple, _, _, module_code, implementation = load_module(
        osp.join(test_dir, pyc_path)
    )[:5]
    opc = get_opcode_module(version_tuple, implementation)

    found = [
        (inst.offset, inst.arg, inst.argrepr)
        for inst in get_instructions_bytes(module_code, opc)
        if inst.opname == "CONVERT_VALUE"
    ]
    assert found == expected

    fmt = opc.opcode_arg_fmt["CONVERT_VALUE"]
    assert [fmt(arg) for arg in range(4)] == ["", "str", "repr", "ascii"]


if __name__ == "__main__":
    test_findlabels()
