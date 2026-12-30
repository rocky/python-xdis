import marshal

from xdis.unmarshal import load_code

MAGIC_3_12 = 3531


def test_reference_to_first_object():
    # ('x', 'y', reference to 'x')
    data = b")\x03\xda\x01x\xda\x01yr\x00\x00\x00\x00"
    assert load_code(data, MAGIC_3_12) == ("x", "y", "x")


def test_reference_to_large_tuple():
    # more than 255 items, so marshal writes TYPE_TUPLE rather than TYPE_SMALL_TUPLE
    big = tuple(range(256))
    assert load_code(marshal.dumps((big, big), 4), MAGIC_3_12) == (big, big)
