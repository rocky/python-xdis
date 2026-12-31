"""xdis.bytecode testing"""
import dis
import os.path as osp
import sys

import pytest
from xdis import IS_GRAAL, IS_PYPY
from xdis.bytecode import Bytecode
from xdis.op_imports import get_opcode_module
from xdis.version_info import (
    PYTHON_IMPLEMENTATION,
    PYTHON_VERSION_TRIPLE,
    PythonImplementation,
)


@pytest.mark.skipif(
    IS_PYPY or PYTHON_VERSION_TRIPLE[:2] not in ((3, 14), (3, 15)),
    reason="LOAD_COMMON_CONSTANT is specific to CPython 3.14 and 3.15",
)
def test_load_common_constant_argval_matches_dis() -> None:
    codes = [
        compile(source, "<test>", "exec")
        for source in (
            "assert False",
            'result = {"success": True, "failure": False}',
        )
    ]

    native = [
        (inst.arg, inst.argval, inst.argrepr)
        for code in codes
        for inst in dis.get_instructions(code)
        if inst.opname == "LOAD_COMMON_CONSTANT"
    ]
    cross = [
        (inst.arg, inst.argval, inst.argrepr)
        for code in codes
        for inst in Bytecode(
            code, get_opcode_module(PYTHON_VERSION_TRIPLE, PYTHON_IMPLEMENTATION)
        )
        if inst.opname == "LOAD_COMMON_CONSTANT"
    ]

    assert cross == native


@pytest.mark.skipif(
    IS_PYPY or IS_GRAAL or PYTHON_VERSION_TRIPLE < (3, 9),
    reason="IS_OP was added in CPython 3.9",
)
def test_is_op_argval_matches_dis() -> None:
    code = compile("a is b; a is not b", "<test>", "exec")

    native = [
        (inst.arg, inst.argval)
        for inst in dis.get_instructions(code)
        if inst.opname == "IS_OP"
    ]
    cross = [
        (inst.arg, inst.argval)
        for inst in Bytecode(
            code, get_opcode_module(PYTHON_VERSION_TRIPLE, PYTHON_IMPLEMENTATION)
        )
        if inst.opname == "IS_OP"
    ]

    assert native == [(0, 0), (1, 1)]
    assert cross == native


@pytest.mark.skipif(
    IS_PYPY or IS_GRAAL or PYTHON_VERSION_TRIPLE < (3, 12),
    reason="CALL_INTRINSIC_1 and CALL_INTRINSIC_2 were added in CPython 3.12",
)
def test_call_intrinsic_argrepr_matches_dis() -> None:
    module = compile(
        "def generator():\n    yield\ndef generic[T: int](): pass", "<test>", "exec"
    )

    def intrinsics(get_instructions, code):
        for inst in get_instructions(code):
            if inst.opname.startswith("CALL_INTRINSIC_"):
                yield inst.opname, inst.arg, inst.argrepr
        for const in code.co_consts:
            if hasattr(const, "co_code"):
                yield from intrinsics(get_instructions, const)

    opc = get_opcode_module(PYTHON_VERSION_TRIPLE, PYTHON_IMPLEMENTATION)
    native = list(intrinsics(dis.get_instructions, module))
    cross = list(intrinsics(lambda code: Bytecode(code, opc), module))

    assert {opname for opname, _, _ in native} == {
        "CALL_INTRINSIC_1",
        "CALL_INTRINSIC_2",
    }
    assert cross == native


def extended_arg_fn36() -> int:
    if __file__:
        return (
            0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
            + 0
        )
    return 3


#  Bytecode that has a single conditional jump forward and an unconditional jump backwards
def loop() -> bool:
    x = False
    while x:
        x = True
    return x


pytest.mark.skipif(
    PYTHON_VERSION_TRIPLE < (3, 6),
    reason="assume Python 3.6 or greater wordsize instructions",
)


def test_inst_size() -> None:
    if (PYTHON_VERSION_TRIPLE[:2] == (3, 6)) and not IS_PYPY:
        opc = get_opcode_module(sys.version_info)
        bytecode_obj = Bytecode(extended_arg_fn36, opc)
        instructions = list(bytecode_obj.get_instructions(extended_arg_fn36))

        inst1 = instructions[1]
        assert inst1.opname == "EXTENDED_ARG"
        assert inst1.argval == 0

        inst2 = instructions[2]
        assert inst2.opname == "POP_JUMP_IF_FALSE"
        assert inst2.has_extended_arg is True
        assert inst2.inst_size == 4

        # for inst in instructions:
        #     print(inst)
    else:
        assert True


pytest.mark.skipif(
    PYTHON_VERSION_TRIPLE < (2, 7), reason="assume Python 2.7 or greater"
)


def test_inst_jumps() -> None:
    if (3, 1) <= sys.version_info < (3, 11) and not IS_GRAAL:
        variant = "pypy" if IS_PYPY else None
        opc = get_opcode_module(sys.version_info, variant)
        bytecode_obj = Bytecode(extended_arg_fn36, opc)
        instructions = list(bytecode_obj.get_instructions(loop))
        seen_pjif = False
        seen_ja = False
        for inst in instructions:
            if inst.opname == "POP_JUMP_IF_FALSE":
                assert inst.is_jump()
                seen_pjif = True
            elif inst.opname == "JUMP_ABSOLUTE":
                assert inst.is_jump()
                assert not inst.jumps_forward()
                seen_ja = True
                pass
            pass
        assert seen_pjif
        # Python 3.10 code generation is more efficient and doesn't
        # and removes a JUMP_ABSOLUTE.
        if PYTHON_VERSION_TRIPLE < (3, 10):
            assert seen_ja


@pytest.mark.parametrize("version", ["3.13", "3.14"])
def test_with_except_start_has_no_arg(version: str) -> None:
    """WITH_EXCEPT_START takes no operand, even though in 3.13 its
    opcode (44) equals HAVE_ARGUMENT. dis uses ``hasarg`` there, so
    xdis should report arg None rather than the padding byte."""
    from xdis.codetype.base import iscode
    from xdis.load import load_module

    test_pyc = osp.join(
        osp.dirname(__file__), "..", "test", "bytecode_" + version, "03_async_await.pyc"
    )
    version_tuple, _, _, co, *_ = load_module(test_pyc)
    opc = get_opcode_module(version_tuple, PythonImplementation.CPython)

    def walk(code):
        yield code
        for const in code.co_consts:
            if iscode(const):
                yield from walk(const)

    seen = 0
    for code in walk(co):
        for inst in Bytecode(code, opc):
            if inst.opname == "WITH_EXCEPT_START":
                seen += 1
                assert not inst.has_arg
                assert inst.arg is None
    assert seen > 0


@pytest.mark.parametrize("version", ["3.12", "3.13", "3.14"])
def test_load_null_position_in_argrepr(version: str) -> None:
    """Starting in 3.13 the NULL (or self) pushed by LOAD_GLOBAL,
    LOAD_ATTR and LOAD_SUPER_ATTR goes above the loaded value, so dis
    shows it after the name ("datetime + NULL") instead of before it."""
    from xdis.codetype.base import iscode
    from xdis.load import load_module

    test_pyc = osp.join(
        osp.dirname(__file__), "..", "test", "bytecode_" + version, "04_call_function.pyc"
    )
    version_tuple, _, _, co, *_ = load_module(test_pyc)
    opc = get_opcode_module(version_tuple, PythonImplementation.CPython)

    def walk(code):
        yield code
        for const in code.co_consts:
            if iscode(const):
                yield from walk(const)

    argreprs = {
        (inst.opname, inst.argrepr)
        for code in walk(co)
        for inst in Bytecode(code, opc)
        if inst.opname in ("LOAD_GLOBAL", "LOAD_ATTR", "LOAD_SUPER_ATTR")
        and inst.arg & 1
    }

    expected = [
        ("LOAD_ATTR", "NULL|self", "get_context"),
        ("LOAD_GLOBAL", "NULL", "datetime"),
        ("LOAD_GLOBAL", "NULL", "timedelta"),
        ("LOAD_GLOBAL", "NULL", "timezone"),
        ("LOAD_SUPER_ATTR", "NULL|self", "__init__"),
    ]
    if version_tuple >= (3, 13):
        assert argreprs == {(op, f"{name} + {null}") for op, null, name in expected}
    else:
        assert argreprs == {(op, f"{null} + {name}") for op, null, name in expected}


if __name__ == "__main__":
    test_inst_jumps()
