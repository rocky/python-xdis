# Copyright (c) 2015-2021, 2024-2025 by Rocky Bernstein
#  This program is free software; you can redistribute it and/or
#  modify it under the terms of the GNU General Public License
#  as published by the Free Software Foundation; either version 2
#  of the License, or (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with this program; if not, write to the Free Software
#  Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA  02110-1301, USA.

import marshal
import os.path as osp
import py_compile
import sys
import tempfile
import types
from datetime import datetime
from os import close
from struct import pack, unpack
from types import CodeType

import xdis.marsh
import xdis.unmarshal
from xdis.dropbox.decrypt25 import fix_dropbox_pyc
from xdis.magics import (
    GRAAL3_MAGICS,
    INTERIM_MAGIC_INTS,
    JYTHON_MAGICS,
    PYPY3_MAGICS,
    PYTHON_MAGIC_INT,
    RUSTPYTHON_MAGICS,
    int2magic,
    magic2int,
    magic_int2tuple,
    magicint2version,
    py_str2tuple,
    versions,
)
from xdis.version_info import PYTHON3, PYTHON_VERSION_TRIPLE, PythonImplementation


def is_python_source(path) -> bool:
    try:
        data = open(path, "r").read()
    except UnicodeDecodeError:
        for encoding in ("utf-8", "utf-16", "latin-1", "iso-8859-15"):
            try:
                data = open(path, "r", encoding=encoding).read()
            except UnicodeDecodeError:
                pass
            else:
                break
    except Exception:
        return False

    try:
        compile(data, path, "exec")
    except Exception:
        return False
    return True


def is_bytecode_extension(path: str) -> bool:
    """
    Return True if filename ``path`` is named like a bytecode file,
    that is,  has extension ".pyc" or ".pyo"
    """
    return path.endswith(".pyc") or path.endswith(".pyo")


# FIXME: the function name is weird. This checks and returns the path.
def check_object_path(path: str) -> str:
    if not is_bytecode_extension(path) and is_python_source(path):
        try:
            import importlib

            bytecode_path = importlib.util.cache_from_source(path, optimization="")
            if osp.exists(bytecode_path):
                return bytecode_path
        except Exception:
            try:
                import imp

                imp.cache_from_source(path, debug_override=False)
            except Exception:
                pass
            pass
        basename = osp.basename(path)[0:-3]
        if PYTHON3:
            spath = path
        else:
            spath = path.decode("utf-8")

        # It would be better to use a context manager function like WithNamedTemporary.
        # However we are seeing write errors when this is done in Windows.
        # So until this is resolved, we'll use mkstemp and explicitly do a close.
        fd, path = tempfile.mkstemp(prefix=basename + "-", suffix=".pyc", text=False)
        close(fd)
        py_compile.compile(spath, cfile=path, doraise=True)

    if not is_bytecode_extension(path):
        raise ValueError(
            f"Path {path} must point to a Python source that can be compiled, or Python bytecode (.pyc, .pyo)\n"
        )
    return path


def is_pypy(magic_int: int, filename) -> bool:
    # PyPy 3.8 starts pyston's trend of using Python's magic numbers.
    if magic_int in (3413, 3414) and filename.endswith("pypy38.pyc"):
        return True
    return magic_int in ((62211 + 7, 3180 + 7) + PYPY3_MAGICS)


def load_file(filename: str, out=sys.stdout) -> CodeType:
    """
    load a Python source file and compile it to byte-code
    _load_file(filename: string): code_object
    filename:	name of file containing Python source code
                (normally a .py)
    code_object: code_object compiled from this source code
    This function does NOT write any file!
    """
    fp = open(filename, "rb")
    try:
        source = fp.read()
        try:
            if PYTHON_VERSION_TRIPLE < (2, 6):
                co = compile(source, filename, "exec")
            else:
                co = compile(source, filename, "exec", dont_inherit=True)
        except SyntaxError:
            out.write(f">>Syntax error in {filename}\n")
            raise
    finally:
        fp.close()
    return co


def load_module(
    filename: str,
    code_objects=None,
    fast_load: bool = False,
    get_code: bool = True,
    save_file_offsets: bool = False,
):
    """load a module without importing it.
    Parameters:
       filename:    name of file containing Python byte-code object
                    (normally a .pyc)

       code_objects: list of additional code_object from this
                     file. This might be a types.CodeType or one of
                     the portable xdis code types, e.g. Code38, Code3,
                     Code2, etc. This can be empty.

       fast_load:    If True, then use Python's builtin loader. This can be done only if
                     the bytecode version matches the current bytecode interpreter.

       get_code:     Parsing the code object takes a bit of
                     parsing time, but sometimes all you want is the
                     module info, time string, code size, python
                     version, etc. For that, set `get_code` to
                     `False`.

    Return values are as follows:
        version_tuple: a tuple version number for the given magic_int,
                       e.g. (2, 7) or (3, 4)
        timestamp: int; the seconds since EPOCH of the time of the bytecode creation, or None
                        if no timestamp was stored
        magic_int: int, a bytecode-specific version number. This is related to the Python version
                     number, the two aren't quite the same thing.
        co         : code object
        python_implementation : The variant of Python the bytecode is written in, e.g. CPython, Graal, Rust, Jython, ...
        source_size: The size of the source code mod 2**32, if that was stored in the bytecode.
                     None otherwise.
        sip_hash   : the SIP Hash for the file (only in Python 3.7 or greater), if the file
                     was created with a SIP hash or None otherwise. Note that if the sip_hash is not
                     none, then the timestamp and source_size will be invalid.
    """

    # Some sanity checks
    if not osp.exists(filename):
        raise ImportError(f"File name: '{filename}' doesn't exist")
    elif not osp.isfile(filename):
        raise ImportError(f"File name: '{filename}' isn't a file")
    elif osp.getsize(filename) < 50:
        raise ImportError(
            "File name: '%s (%d bytes)' is too short to be a valid pyc file"
            % (filename, osp.getsize(filename))
        )

    with open(filename, "rb") as fp:
        return load_module_from_file_object(
            fp,
            filename=filename,
            code_objects=code_objects,
            fast_load=fast_load,
            get_code=get_code,
            save_file_offsets=save_file_offsets,
        )


def _is_rustpython_313_with_3531_magic(fp, code_start: int) -> bool:
    """Return True if a magic_int 3531 stream has RustPython 3.13 code layout.

    CPython 3.12 and RustPython 3.13 (0.4.0+) share magic_int 3531. CPython 3.12
    usually writes TYPE_CODE | FLAG_REF (0xe3) at offset 0x10, while RustPython
    writes plain TYPE_CODE (b"c"). Valid CPython 3.12 bytecode (such as marshal
    version <= 2 or unflagged root code objects) can also start with b"c", so
    inspect the CPython 3.12 code header before reclassifying as 35310.
    """
    fp.seek(code_start)
    # 1 (type) + 20 (5 uint32/int32 counts/flags) + 1 (co_code type) + 4 (co_code len)
    header = fp.read(26)
    if not header or header[0] != 0x63:
        return False
    if len(header) < 26:
        return True
    argcount, posonly, _kwonly, _stacksize, _flags = unpack("<IiIII", header[1:21])
    if 0 <= posonly <= argcount and (header[21] & 0x7F) == 0x73:
        code_len = unpack("<I", header[22:26])[0]
        if code_len % 2 == 0:
            fp.seek(code_start + 26 + code_len)
            consts_type = fp.read(1)
            if len(consts_type) == 1 and (consts_type[0] & 0x7F) in (0x28, 0x29):
                return False
    return True


def load_module_from_file_object(
    fp,
    filename="<unknown>",
    code_objects=None,
    fast_load=False,
    get_code=True,
    save_file_offsets=False,
):
    """load a module from a file object without importing it.

    See :func:load_module for a list of return values.
    """

    if code_objects is None:
        code_objects = {}

    timestamp = 0
    file_offsets = {}
    try:
        magic = fp.read(4)
        magic_int = magic2int(magic)

        if magic_int == 3531:
            # This magic int is used for both CPython 3.12 and RustPython 3.13.
            header_pos = fp.tell()
            if _is_rustpython_313_with_3531_magic(fp, header_pos + 12):
                # RustPython 3.13 using CPython's 3.12 magic number.
                magic_int = 35310
            fp.seek(header_pos)

        # For reasons I don't understand, PyPy 3.2 stores a magic
        # of '0'...  The two values below are for Python 2.x and 3.x respectively
        if magic[0:1] in ["0", b"0"]:
            magic = int2magic(3180 + 7)
            magic_int = magic2int(magic)

        try:
            # FIXME: use the internal routine below
            version_triple = magic_int2tuple(magic_int)
        except KeyError:
            if len(magic) >= 2:
                raise ImportError(
                    "Unknown magic number %s in %s"
                    % (ord(magic[0:1]) + 256 * ord(magic[1:2]), filename)
                )
            else:
                raise ImportError(f"Bad magic number: '{magic}'")

        version = magic_int2tuple(magic_int)

        if magic_int in INTERIM_MAGIC_INTS:
            raise ImportError(
                "%s is interim Python %s (%d) bytecode which is "
                "not supported.\nFinal released versions are "
                "supported." % (filename, versions[magic], magic2int(magic))
            )
        elif magic_int == 62135:
            fp.seek(0)
            return fix_dropbox_pyc(fp)
        elif magic_int == 62215:
            raise ImportError(
                "%s is a dropbox-hacked Python %s (bytecode %d).\n"
                "See https://github.com/kholia/dedrop for how to "
                "decrypt." % (filename, versions[magic], magic2int(magic))
            )

        try:
            my_magic_int = PYTHON_MAGIC_INT

            timestamp = None
            source_size = None
            sip_hash = None

            ts = fp.read(4)
            if magic_int in (3439,) or version >= (3, 7):
                # PEP 552. https://www.python.org/dev/peps/pep-0552/
                pep_bits = ts[0]
                if PYTHON_VERSION_TRIPLE <= (2, 7):
                    pep_bits = ord(pep_bits)
                if (pep_bits & 1) or magic_int == 3393:  # 3393 is 3.7.0beta3
                    # SipHash
                    sip_hash = unpack("<Q", fp.read(8))[0]
                else:
                    # Uses older-style timestamp and size
                    timestamp = unpack("<I", fp.read(4))[0]  # pep552_bits
                    source_size = unpack("<I", fp.read(4))[0]  # size mod 2**32
                    pass
            else:

                # Early Pyston targeting 2.7 doesn't seem to have a timestamp!
                if magic_int not in (2657,):
                    timestamp = unpack("<I", ts)[0]

                # Note: a higher magic number doesn't necessarily mean a later
                # release.  At Python 3.0 the magic number decreased
                # significantly. Hence, the range below. Also note inclusion of
                # the size info, occurred within a Python major/minor
                # release. That is why there is the test on the magic value rather than
                # PYTHON_VERSION, although PYTHON_VERSION would probably work.
                if (
                    (3200 <= magic_int < 20121)
                    and version >= (1, 5)
                    or magic_int in list(PYPY3_MAGICS) + [2657]
                ):
                    source_size = unpack("<I", fp.read(4))[0]  # size mod 2**32

            if get_code:
                # Graal uses the same magic int for separate major/minor releases!
                # So we can't get the major minor number using just a magic check.
                # Instead we'd also need to seek for a "graal number" typically
                # lower number like 25, 29, or 85. to distinguish.
                # Furthermore, runnin unmarshal in graal on graal, can cause the
                # the graal python interpreter to crash!
                # For these reasons, we are better off using our marshal routines
                # for Graal Python.
                if magic_int in GRAAL3_MAGICS:
                    is_graal = True
                    python_implementation = PythonImplementation.Graal
                else:
                    is_graal = False
                if save_file_offsets and not is_graal:
                    co, file_offsets = xdis.unmarshal.load_code_and_get_file_offsets(
                        fp, magic_int, code_objects
                    )

                elif my_magic_int == magic_int and not is_graal:
                    bytecode = fp.read()
                    co = marshal.loads(bytecode)
                    # Python 3.10 returns a tuple here?
                    if isinstance(co, tuple):
                        co = co[0]
                        assert isinstance(co, types.CodeType)
                elif fast_load:
                    co = xdis.marsh.load(fp, magicint2version[magic_int])
                else:
                    co = xdis.unmarshal.load_code(fp, magic_int, code_objects)
                pass
            else:
                co = None
        except NotImplementedError:
            raise
        except Exception:
            kind, msg = sys.exc_info()[0:2]
            import traceback

            traceback.print_exc()
            raise ImportError(f"Ill-formed bytecode file {filename}\n{kind}; {msg}")

    finally:
        fp.close()

    python_implementation = PythonImplementation.RustPython if magic_int in RUSTPYTHON_MAGICS else PythonImplementation.CPython
    if is_pypy(magic_int, filename):
        python_implementation = PythonImplementation.PyPy
    elif magic_int in RUSTPYTHON_MAGICS:
        python_implementation = PythonImplementation.RustPython
    elif magic_int in GRAAL3_MAGICS:
        python_implementation = PythonImplementation.Graal
    else:
        python_implementation = PythonImplementation.CPython

    # Below we need to return co.version_triple instead of version_triple,
    # because Graal uses the *same* magic number but different bytecode
    # for Python 3.11 and Python 3.12. What a zoo we have here.
    if hasattr(co, "version_triple") and co.version_triple != (0, 0, 0):
        version_triple = co.version_triple

    return (
        version_triple,
        timestamp,
        magic_int,
        co,
        python_implementation,
        source_size,
        sip_hash,
        file_offsets,
    )


def write_bytecode_file(
    bytecode_path,
    code_obj,
    magic_int,
    compilation_ts=None,
    filesize: int = 0,
    allow_native: bool = True,
) -> None:
    """Write bytecode file _bytecode_path_, with code for having Python
    magic_int (i.e. bytecode associated with some version of Python)
    """
    fp = open(bytecode_path, "wb")
    version_tuple = py_str2tuple(magicint2version[magic_int])
    if version_tuple >= (3, 0):
        fp.write(pack("<Hcc", magic_int, b"\r", b"\n"))
        if version_tuple >= (3, 7):  # pep552 bytes
            fp.write(pack("<I", 0))  # pep552 bytes
    else:
        fp.write(pack("<Hcc", magic_int, b"\r", b"\n"))

    if compilation_ts is not None:
        if isinstance(compilation_ts, datetime):
            fp.write(pack("<I", int(compilation_ts.timestamp())))
        elif isinstance(compilation_ts, int):
            fp.write(pack("<I", compilation_ts))
        else:
            raise TypeError("Timestamp must be a datetime, int or None")
    else:
        fp.write(pack("<I", int(datetime.now().timestamp())))

    if version_tuple >= (3, 3):
        # In Python 3.3+, these 4 bytes are the size of the source code_obj file (mod 2^32)
        fp.write(pack("<I", filesize))
    if allow_native and isinstance(code_obj, types.CodeType):
        fp.write(marshal.dumps(code_obj))
    else:
        code_sequence = xdis.marsh.dumps(
            code_obj,
            python_version=version_tuple,
            is_pypy=magic_int in PYPY3_MAGICS,
        )
        if isinstance(code_sequence, str):
            # Python 1.x uses code strings, not bytes. To get this into bytes needed by
            # fp.write, encode the string using 'latin-1' and 'unicode_escape' to convert escape sequences
            # into the raw byte values. 'latin-1' is a single-byte encoding that works well for this.
            code_bytes = (
                code_sequence.encode("latin-1")
                .decode("unicode_escape")
                .encode("latin-1")
            )
        else:
            code_bytes = code_sequence
        fp.write(code_bytes)
    fp.close()


if __name__ == "__main__":
    co = load_file(__file__)
    obj_path = check_object_path(__file__)
    version, timestamp, magic_int, co2, pypy, source_size, sip_hash, file_offsets = (
        load_module(obj_path)
    )
    print("version", version, "magic int", magic_int, "is_pypy", pypy)
    if timestamp is not None:
        print(datetime.fromtimestamp(timestamp))
    if source_size is not None:
        print("source size mod 2**32: %d" % source_size)
    if sip_hash is not None:
        print(f"Sip Hash: 0x{sip_hash:x}")
    assert co == co2
