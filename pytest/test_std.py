# std
import os
import shutil
import sys
import tempfile
from contextlib import closing
from datetime import datetime

# compat
import six

# 3rd party
import pytest

# local
import xdis.std as dis
from xdis import (
    IS_GRAAL,
    IS_PYPY,
    PYTHON3,
    PYTHON_VERSION_TRIPLE,
    Code3,
    list2bytecode,
    opcodes,
    write_bytecode_file,
)
from xdis.load import load_module
from xdis.version_info import PythonImplementation

if PYTHON_VERSION_TRIPLE >= (3, 2):
    if pytest.__version__ >= "3.2.0":
        yield_fixture = pytest.fixture
    else:
        yield_fixture = pytest.yield_fixture


# just a simple bit of code that should be the same across python versions,
# we are testing the api here really, leave it to the other tests to perform
# more complicated implementation verification.


TEST_SOURCE_CODE = "a = 10"
TEST_CODE = compile(TEST_SOURCE_CODE, "<disassembly>", "single")


TEST_BRANCH_SOURCE_CODE = "a = 0 if 1 else 2"
TEST_BRANCH_CODE = compile(TEST_BRANCH_SOURCE_CODE, "<disassembly>", "single")


EXPECTED_CODE_INFO = (
    """# Method Name:       <module>
# Filename:          <disassembly>
# Argument count:    0
"""
    + ("# Position-only argument count: 0\n" if PYTHON_VERSION_TRIPLE >= (3, 8) else "")
    + ("# Keyword-only arguments: 0\n" if PYTHON3 else "")
    + """# Number of locals:  0
# Stack size:        1
# Flags:             {flags}
# First Line:        1
# Constants:
#    0: 10
"""
    + ("#    1: None\n" if PYTHON_VERSION_TRIPLE < (3, 15) else "")
    # In Python 3.15+, None is no longer in co_consts; it is loaded via
    # LOAD_COMMON_CONSTANT(7) instead, so the implicit "return None" does
    # not produce a constant entry.
    + """# Names:
#    0: a"""
).format(
    flags="0x00000000 (0x0)"
    if (PYTHON_VERSION_TRIPLE >= (3, 11) and not IS_PYPY) or (IS_PYPY and PYTHON_VERSION_TRIPLE < (3, 5))
    else "0x00000040 (NOFREE)"
)

EXPECTED_DIS = """\
  1:           0 LOAD_CONST           (10)
               3 STORE_NAME           (a)
               6 LOAD_CONST           (None)
               9 RETURN_VALUE
"""

EXPECTED_DIS_36 = """\
  1:           0 LOAD_CONST           (10)
               2 STORE_NAME           (a)
               4 LOAD_CONST           (None)
               6 RETURN_VALUE
"""

if PYTHON_VERSION_TRIPLE < (3, 6):
    expected_dis = EXPECTED_DIS
else:
    expected_dis = EXPECTED_DIS_36


if PYTHON_VERSION_TRIPLE >= (3, 2) and not IS_GRAAL:

    @pytest.fixture
    def bytecode_fixture():
        return dis.Bytecode(TEST_SOURCE_CODE)

    @pytest.fixture
    def traceback_fixture():
        try:
            raise Exception
        except Exception:
            _, _, tb = sys.exc_info()
            return tb

    @yield_fixture
    def stream_fixture():
        with closing(six.StringIO()) as s:
            yield s

    def test_bytecode_from_traceback(traceback_fixture):
        assert len(list(dis.Bytecode.from_traceback(traceback_fixture))) > 0

    def test_bytecode_codeobj(bytecode_fixture):
        assert bytecode_fixture.codeobj is not None

    def test_bytecode_first_line(bytecode_fixture):
        assert bytecode_fixture.first_line is not None

    @pytest.fixture
    def first_line_code():
        def sample():
            value = 1
            return value

        return sample.__code__

    @pytest.fixture
    def shifted_lines():
        return ([100] if "RESUME" in dis.opmap else []) + [101, 102]

    def test_bytecode_iter_first_line(first_line_code, shifted_lines):
        instructions = dis.Bytecode(first_line_code, first_line=100)
        assert [
            i.starts_line for i in instructions if i.starts_line is not None
        ] == shifted_lines

    def test_bytecode_get_instructions_first_line(first_line_code, shifted_lines):
        bytecode = dis.Bytecode(first_line_code, first_line=100)
        instructions = bytecode.get_instructions(first_line_code)
        assert [
            i.starts_line for i in instructions if i.starts_line is not None
        ] == shifted_lines

    def test_bytecode_get_instructions_other_code():
        # The two code objects are equal, but only one is the instance's own.
        source = "x = 1\ny = 2"
        code, other = (compile(source, name, "exec") for name in ("a.py", "b.py"))
        instructions = dis.Bytecode(code, first_line=100).get_instructions(other)
        assert [i.starts_line for i in instructions] == [
            i.starts_line for i in dis.Bytecode(other)
        ]

    def test_get_instructions_first_line(first_line_code, shifted_lines):
        instructions = dis.get_instructions(first_line_code, first_line=100)
        assert [
            i.starts_line for i in instructions if i.starts_line is not None
        ] == shifted_lines

    def test_bytecode_dis_first_line(first_line_code, shifted_lines):
        actual = dis.Bytecode(first_line_code, first_line=100).dis()
        assert [
            int(line.split(":", 1)[0])
            for line in actual.splitlines()
            if line.split(":", 1)[0].strip().isdigit()
        ] == shifted_lines

    def test_bytecode_dis_first_line_with_source(first_line_code):
        actual = dis.Bytecode(first_line_code, first_line=100).dis(show_source=True)
        assert "# def sample():" in actual
        assert "# value = 1\n101:" in actual
        assert "# return value\n102:" in actual

    def test_bytecode_dis_first_line_without_source_line():
        def sample(path):
            with open(path) as stream:
                yield stream

        start = sample.__code__.co_firstlineno
        lines = [
            [i.starts_line for i in bytecode if i.starts_line is not None]
            for bytecode in (dis.Bytecode(sample), dis.Bytecode(sample, first_line=100))
        ]
        assert lines[1] == [line + 100 - start for line in lines[0]]
        assert "102:" in dis.Bytecode(sample, first_line=100).dis()

    # def test_bytecode_dis(bytecode_fixture):
    #     assert bytecode_fixture.dis() == expected_dis

    def test_bytecode_info(bytecode_fixture):
        actual = bytecode_fixture.info()
        assert actual == EXPECTED_CODE_INFO

    def test_bytecode__iter__(bytecode_fixture):
        assert len(list(bytecode_fixture)) > 0

    def test_code_info():
        assert dis.code_info(TEST_SOURCE_CODE) == EXPECTED_CODE_INFO

    def test_show_code(stream_fixture):
        dis.show_code(TEST_SOURCE_CODE, file=stream_fixture)
        actual = stream_fixture.getvalue()
        assert actual == EXPECTED_CODE_INFO + "\n"

    def test_pretty_flags():
        assert dis.pretty_flags(1) == "0x00000001 (OPTIMIZED)"

    # def test_dis(stream_fixture):
    #     dis.dis(TEST_SOURCE_CODE, file=stream_fixture)
    #     actual = stream_fixture.getvalue()
    #     assert actual == expected_dis + '\n'

    def test_distb(traceback_fixture, stream_fixture):
        dis.distb(traceback_fixture, file=stream_fixture)
        actual = stream_fixture.getvalue()
        actual_len = len(actual)
        assert actual_len > 0

    def test_distb_marks_last_instruction(stream_fixture):
        def divide(divisor):
            return 1 / divisor

        with pytest.raises(ZeroDivisionError) as exc_info:
            divide(0)

        tb = exc_info.value.__traceback__
        while tb.tb_next:
            tb = tb.tb_next

        dis.distb(tb, file=stream_fixture)
        actual = stream_fixture.getvalue()
        marked = [line for line in actual.splitlines() if "-->" in line]
        assert len(marked) == 1
        assert marked[0].split("-->", 1)[1].split()[0] == str(tb.tb_lasti)

    def test_disassemble_marks_only_outer_code(stream_fixture):
        def outer():
            def inner():
                return 1

            return inner

        code = outer.__code__
        inner_offsets = {instr.offset for instr in dis.get_instructions(outer())}
        lasti = next(
            instr.offset for instr in dis.get_instructions(code)
            if instr.offset in inner_offsets
        )

        with closing(six.StringIO()) as unmarked_stream:
            dis.disassemble(code, file=unmarked_stream)
            assert "-->" not in unmarked_stream.getvalue()

        dis.disassemble(code, lasti, file=stream_fixture)
        actual = stream_fixture.getvalue()
        assert actual.count("-->") == 1
        assert actual.index("-->") < actual.index("# Method Name:       inner")

    def test_dis_last_traceback(monkeypatch, traceback_fixture, stream_fixture):
        monkeypatch.setattr(sys, "last_traceback", traceback_fixture, raising=False)
        with closing(six.StringIO()) as expected_stream:
            dis.distb(file=expected_stream)
            expected = expected_stream.getvalue()

        dis.dis(file=stream_fixture)
        actual = stream_fixture.getvalue()
        assert actual
        assert actual == expected

    def test_dis_without_last_traceback(monkeypatch, stream_fixture):
        monkeypatch.delattr(sys, "last_traceback", raising=False)
        with pytest.raises(RuntimeError, match="^no last traceback to disassemble$"):
            dis.dis(file=stream_fixture)

    # def test_disassemble(stream_fixture):
    #     dis.disassemble(TEST_CODE, file=stream_fixture)
    #     actual = stream_fixture.getvalue()[8:]
    #     expected = EXPECTED_CODE_INFO + '\n' + expected_dis + '\n'
    #     print("\n".split(expected)expected)
    #     assert actual == expected

    @pytest.mark.parametrize(
        "version, load_size, nop_size", [((3, 5), 3, 1), ((3, 12), 2, 2)]
    )
    def test_instruction_constructor(version, load_size, nop_size):
        api = dis.make_std_api(version, PythonImplementation.CPython)
        load = api.Instruction(
            api.opmap["LOAD_CONST"], "LOAD_CONST", 0, 42, "42", 0, 1, False
        )
        assert load.has_arg is True
        assert load.optype == "const"
        assert load.inst_size == load_size
        assert load.positions is None

        nop = api.Instruction(
            api.opmap["NOP"], "NOP", None, None, "", load_size, None, True
        )
        assert nop.has_arg is False
        assert nop.inst_size == nop_size

    def test_instruction_extended_fields():
        inst = dis.Instruction(
            dis.opmap["LOAD_CONST"],
            "LOAD_CONST",
            256,
            42,
            "42",
            0,
            1,
            False,
            positions=(1, 1, 0, 2),
            inst_size=4,
            has_extended_arg=True,
        )
        assert inst.positions == (1, 1, 0, 2)
        assert inst.inst_size == 4
        assert inst.has_extended_arg is True
        assert dis.Instruction(*inst) == inst

    def test_get_instructions():
        # opc = get_opcode_module(PYTHON_VERSION_TRIPLE, PYTHON_IMPLEMENTATION)
        actual = list(dis.get_instructions(TEST_SOURCE_CODE))
        actual_len = len(actual)
        assert actual_len > 0

    @pytest.mark.skipif(
        IS_PYPY, reason="Pypy can't be converted to a floating point number"
    )
    def test_make_std_api():
        api24_tup = dis.make_std_api((2, 4, 6, "final", 0))
        api24_float = dis.make_std_api(2.4)
        assert (
            api24_tup.opmap == api24_float.opmap
        ), "Can get std_api using a floating-point number"

    @pytest.mark.parametrize(
        "version, implementation, filename, expected",
        [
            (
                (3, 11),
                PythonImplementation.CPython,
                "bytecode_3.11/pydisasm-example.pyc",
                "PRECALL",
            ),
            (
                (2, 7),
                PythonImplementation.CPython,
                "bytecode_2.7/02_complex.pyc",
                "STORE_NAME",
            ),
            (
                (3, 8),
                PythonImplementation.PyPy,
                "bytecode_pypy38/10_fstring.py.pypy38.pyc",
                "LOOKUP_METHOD",
            ),
        ],
    )
    def test_std_api_other_version(
        version, implementation, filename, expected, stream_fixture
    ):
        """The opcodes are those of the version asked for, not the running one."""
        path = os.path.join(os.path.dirname(__file__), "..", "test", filename)
        code = load_module(path)[3]
        api = dis.make_std_api(version, implementation)

        instructions = list(api.get_instructions(code))
        assert expected in [inst.opname for inst in instructions]
        for inst in instructions:
            assert inst.opname == api.opname[inst.opcode]

        api.dis(code, file=stream_fixture)
        assert expected in stream_fixture.getvalue()

        stream_fixture.seek(0)
        stream_fixture.truncate()
        api.disassemble(code, file=stream_fixture)
        assert expected in stream_fixture.getvalue()

    @pytest.mark.parametrize(
        "version, filename, expected",
        [
            (
                (3, 13),
                "bytecode_3.13/03_func_params.pyc",
                {1: "defaults", 2: "kwdefaults", 8: "closure"},
            ),
            (
                (3, 14),
                "bytecode_3.14/04_def_annotate.pyc",
                {1: "defaults", 2: "kwdefaults", 8: "closure", 16: "annotate"},
            ),
        ],
    )
    def test_set_function_attribute_argrepr(version, filename, expected):
        """SET_FUNCTION_ATTRIBUTE shows which function attribute is set,
        as dis does."""
        path = os.path.join(os.path.dirname(__file__), "..", "test", filename)
        code = load_module(path)[3]
        api = dis.make_std_api(version)

        seen = {}
        todo = [code]
        while todo:
            co = todo.pop()
            todo.extend(c for c in co.co_consts if hasattr(c, "co_code"))
            for inst in api.get_instructions(co):
                if inst.opname == "SET_FUNCTION_ATTRIBUTE":
                    seen[inst.arg] = inst.argrepr
        assert seen == expected

    @pytest.mark.parametrize(
        "filename, expected",
        [
            ("bytecode_3.14/04_withas.pyc", {0: "__enter__", 1: "__exit__"}),
            ("bytecode_3.14/10_async.pyc", {2: "__aenter__", 3: "__aexit__"}),
        ],
    )
    def test_load_special_argrepr(filename, expected):
        """LOAD_SPECIAL shows the name of the method it loads, as dis does."""
        path = os.path.join(os.path.dirname(__file__), "..", "test", filename)
        code = load_module(path)[3]
        api = dis.make_std_api((3, 14))

        seen = {}
        todo = [code]
        while todo:
            co = todo.pop()
            todo.extend(c for c in co.co_consts if hasattr(c, "co_code"))
            for inst in api.get_instructions(co):
                if inst.opname == "LOAD_SPECIAL":
                    seen[inst.arg] = inst.argrepr
        assert seen == expected

    def test_findlinestarts():
        actual = list(dis.findlinestarts(TEST_CODE))
        actual_len = len(actual)
        assert actual_len > 0

    @pytest.mark.skipif(
        PYTHON_VERSION_TRIPLE >= (3, 10),
        reason="Python 3.10 and above doesn't have branches in this code",
    )
    def test_findlabels():
        if PYTHON_VERSION_TRIPLE < (3, 6):
            test_code = TEST_BRANCH_CODE
        else:
            test_code = TEST_BRANCH_CODE.co_code

        actual = list(dis.findlabels(test_code))
        actual_len = len(actual)
        assert actual_len > 0

    def _create_python3_code_object():
        consts = (None, 2)
        varnames = ("a",)
        instructions = [
            ("LOAD_CONST", 2),
            ("STORE_FAST", "a"),
            ("LOAD_FAST", "a"),
            ("RETURN_VALUE",),
        ]

        text = "def fact():\n\ta = 8\n\ta = 0\n"

        code = list2bytecode(instructions, opcodes.opcode_34, varnames, consts)
        fn_code = compile(text, "<string>", "exec")

        line_table_value = (
            fn_code.co_lnotab
            if PYTHON_VERSION_TRIPLE < (3, 11) and hasattr(fn_code, "co_lnotab")
            else fn_code.co_linetable
        )

        return Code3(
            fn_code.co_argcount,
            fn_code.co_kwonlyargcount,  # Add this in Python3
            fn_code.co_nlocals,
            fn_code.co_stacksize,
            fn_code.co_flags,
            # These are changed
            code,
            consts,
            fn_code.co_names,
            varnames,
            fn_code.co_filename,
            fn_code.co_name,
            fn_code.co_firstlineno,
            line_table_value,
            fn_code.co_freevars,
            fn_code.co_cellvars,
        )

    def test_write_bytecode_file():
        temp_dir = tempfile.mkdtemp()
        target_path = os.path.join(temp_dir, "test1.pyc")
        code_object = _create_python3_code_object()
        write_bytecode_file(target_path, code_object, 3394, 10)
        shutil.rmtree(temp_dir)

    def test_write_bytecode_bad_timestamp_type():
        temp_dir = tempfile.mkdtemp()
        target_path = os.path.join(temp_dir, "test2.pyc")
        code_object = _create_python3_code_object()
        with pytest.raises(TypeError):
            write_bytecode_file(
                target_path, code_object, 3394, datetime.now().timestamp()
            )
        shutil.rmtree(temp_dir)


if __name__ == "__main__":
    test_findlabels()
    # test_find_linestarts()
