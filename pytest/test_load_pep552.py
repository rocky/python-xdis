import io
import struct

from xdis.load import load_module_from_file_object
from xdis.magics import PYTHON_MAGIC_INT, int2magic


def test_hash_based_header():
    # PEP 552: a little-endian flags word, then the 8-byte source hash
    for flags in (1, 3):
        header = int2magic(PYTHON_MAGIC_INT) + struct.pack("<IQ", flags, 0x1122334455667788)
        result = load_module_from_file_object(io.BytesIO(header), get_code=False)
        timestamp, source_size, sip_hash = result[1], result[5], result[6]
        assert (timestamp, source_size, sip_hash) == (None, None, 0x1122334455667788)
