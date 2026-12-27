import os.path as osp

from xdis.load import load_module


def code_objects(co):
    yield co
    for const in co.co_consts:
        if hasattr(const, "co_name"):
            yield from code_objects(const)


def test_cell_and_free_variables_of_older_bytecode():
    """Before 3.11, co_freevars is marshaled before co_cellvars."""
    path = osp.join(osp.dirname(__file__), "..", "test", "bytecode_3.10", "01_call_function.pyc")
    co = load_module(path)[3]
    outer = next(c for c in code_objects(co) if c.co_name == "cmp_to_key")
    assert tuple(outer.co_cellvars) == ("mycmp",)
    assert tuple(outer.co_freevars) == ()
