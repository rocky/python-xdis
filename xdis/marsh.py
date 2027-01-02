# (C) Copyright 2018-2026 by Rocky Bernstein
#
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

"""Internal Python object serialization

This module contains functions that can read and write Python values
in a binary format. The format is specific to Python, but independent
of machine architecture issues (e.g., you can write a Python value to
a file on a PC, transport the file to a Sun, and read it back
there). Details of the format may change between Python versions.

"""

import struct
import types
from sys import intern
from types import CodeType, EllipsisType
from typing import Any

from xdis.codetype import Code2, Code3, Code15
from xdis.cross_types import UnicodeForPython3
from xdis.unmarshal import (
    FLAG_REF,
    TYPE_ASCII,
    TYPE_ASCII_INTERNED,
    TYPE_BINARY_COMPLEX,
    TYPE_BINARY_FLOAT,
    TYPE_CODE,
    TYPE_COMPLEX,
    TYPE_DICT,
    TYPE_ELLIPSIS,
    TYPE_FALSE,
    TYPE_FLOAT,
    TYPE_FROZENDICT,
    TYPE_FROZENSET,
    TYPE_INT,
    TYPE_INT64,
    TYPE_INTERNED,
    TYPE_LIST,
    TYPE_LONG,
    TYPE_NONE,
    TYPE_NULL,
    TYPE_REF,
    TYPE_SET,
    TYPE_SHORT_ASCII,
    TYPE_SHORT_ASCII_INTERNED,
    TYPE_SLICE,
    TYPE_SMALL_TUPLE,
    TYPE_STOPITER,
    TYPE_STRING,
    TYPE_STRINGREF,
    TYPE_TRUE,
    TYPE_TUPLE,
    TYPE_UNICODE,
    long,
)
from xdis.version_info import PYTHON_VERSION_TRIPLE, version_tuple_to_str

# Bits of code.co_flags that say what the variables of a code object are.
CO_OPTIMIZED = 0x01
CO_VARARGS = 0x04
CO_VARKEYWORDS = 0x08

# The kind of a variable, in the bytes that go with the "localsplus" names of a
# code object. Since Python 3.11; see Include/internal/pycore_code.h.
CO_FAST_ARG_POS = 0x02  # The CO_FAST_ARG_... bits are since 3.14.
CO_FAST_ARG_KW = 0x04
CO_FAST_ARG_VAR = 0x08
CO_FAST_HIDDEN = 0x10  # since 3.12
CO_FAST_LOCAL = 0x20
CO_FAST_CELL = 0x40
CO_FAST_FREE = 0x80

# NOTE: This module is used in the Python3 interpreter, but also by
# the "sandboxed" process.  It must work for Python2 as well.

try:
    from __pypy__ import builtinify

except ImportError:

    def builtinify(f):
        return f


class _Marshaller:
    """Marshalling routine for the format used before Python 3.4.
    We also extend to allow for xdis Code15, Code2, and Code3 types and instances.
    """

    dispatch = {}

    def __init__(
        self,
        writefunc,
        python_version: tuple,
        is_pypy: bool | None = None,
        collection_order={},
        reference_objects=set(),
    ) -> None:
        self._write = writefunc
        self.collection_order = collection_order
        self.is_pypy = is_pypy
        self.python_version = python_version
        self.reference_objects = reference_objects

    def dump(self, x) -> None:
        if (
            isinstance(x, types.CodeType)
            and PYTHON_VERSION_TRIPLE[:2] != self.python_version[:2]
        ):
            raise RuntimeError(
                f"code type passed for version {version_tuple_to_str()} but we are running version {self.python_version}"
            )
        try:
            self.dispatch[type(x)](self, x)
        except KeyError:
            if isinstance(x, Code3):
                self.dispatch[Code3](self, x)
                return
            elif isinstance(x, Code2):
                self.dispatch[Code2](self, x)
                return
            elif isinstance(x, Code15):
                self.dispatch[Code15](self, x)
                return
            else:
                for tp in type(x).mro():
                    func = self.dispatch.get(tp)
                    if func:
                        break
                else:
                    raise ValueError("unmarshallable object")
            func(self, x)

    def dump_binary_complex(self, x) -> None:
        write = self._write
        write(TYPE_BINARY_COMPLEX)
        write(struct.pack("<d", x.real))
        write(struct.pack("<d", x.imag))

    dispatch[TYPE_BINARY_COMPLEX] = dump_binary_complex

    def dump_binary_float(self, x) -> None:
        write = self._write
        write(TYPE_BINARY_FLOAT)
        write(struct.pack("<d", x))

    def dump_bool(self, x) -> None:
        if x:
            self._write(TYPE_TRUE)
        else:
            self._write(TYPE_FALSE)

    dispatch[bool] = dump_bool

    def dump_code15(self, x) -> None:
        # Careful here: many Python 2 code objects are strings,
        # but Python 3 marshaling, by default, will dump strings as
        # unicode. Force marsaling this type as string.

        self._write(TYPE_CODE)
        self.w_short(x.co_argcount)
        self.w_short(x.co_nlocals)
        self.w_short(x.co_stacksize)
        self.w_short(x.co_flags)
        self.dump_string(x.co_code)

        # If running in a Python3 interpreter, some constants will get
        # converted from string to unicode. For now, let's see if
        # that's okay.
        self.dump(x.co_consts)

        # The tuple "names" in Python 1.x must have string entries
        self._write(TYPE_TUPLE)
        self.w_long(len(x.co_names))
        for name in x.co_names:
            self.dump_string(name)

        # The tuple "varnames" in Python 1.x also must have string entries
        self._write(TYPE_TUPLE)
        self.w_long(len(x.co_varnames))
        for name in x.co_varnames:
            self.dump_string(name)

        self.dump_string(x.co_filename)
        self.dump_string(x.co_name)
        self.w_long(x.co_firstlineno)
        self.dump_string(x.co_lnotab)
        return

    dispatch[Code15] = dump_code15

    def dump_code2(self, x) -> None:
        # Careful here: many Python 2 code objects are strings,
        # but Python 3 marshaling, by default, will dump strings as
        # unicode. Force marsaling this type as string.

        self._write(TYPE_CODE)
        self.w_long(x.co_argcount)
        self.w_long(x.co_nlocals)
        self.w_long(x.co_stacksize)
        self.w_long(x.co_flags)
        self.dump_string(x.co_code)

        # If running in a Python3 interpreter, some constants will get
        # converted from string to unicode. For now, let's see if
        # that's okay.
        self.dump(x.co_consts)

        # The tuple "names" in Python2 must have string entries
        self._write(TYPE_TUPLE)
        self.w_long(len(x.co_names))
        for name in x.co_names:
            self.dump_string(name)

        # The tuple "varnames" in Python2 also must have string entries
        self._write(TYPE_TUPLE)
        self.w_long(len(x.co_varnames))
        for name in x.co_varnames:
            self.dump_string(name)

        self.dump(x.co_freevars)
        self.dump(x.co_cellvars)
        self.dump_unicode(x.co_filename)
        self.dump_string(x.co_name)
        self.w_long(x.co_firstlineno)
        self.dump_string(x.co_lnotab)
        return

    dispatch[Code2] = dump_code2

    # FIXME: will probably have to adjust similar to how we
    # adjusted dump_code2
    def dump_code3(self, code) -> None:
        self._write(TYPE_CODE)
        self.w_long(code.co_argcount)
        self.w_long(code.co_kwonlyargcount)
        self.w_long(code.co_nlocals)
        self.w_long(code.co_stacksize)
        self.w_long(code.co_flags)
        self.dump(code.co_code)
        self.dump(code.co_consts)
        self.dump(code.co_names)
        self.dump(code.co_varnames)
        self.dump(code.co_freevars)
        self.dump(code.co_cellvars)
        self.dump_unicode(code.co_filename)
        self.dump_unicode(code.co_name)
        self.w_long(code.co_firstlineno)

        self.dump_string(code.co_lnotab)

    dispatch[Code3] = dump_code3

    # FIXME: this is wrong.
    try:
        dispatch[types.CodeType] = dump_code3
    except NameError:
        pass

    def dump_collection(self, type_code: str, bag: frozenset | set | dict) -> None:
        """
        Save marshalled version of frozenset fs.
        Use self.collection_order, to ensure that the order
        or set elements that may have appeared from unmarshalling the appears
        the same way. This helps roundtrip checking, among possibly other things.
        """
        self._write(type_code)
        self.w_long(len(bag))
        collection = self.collection_order.get(bag, bag)
        for each in collection:
            self.dump(each)

    def dump_complex(self, x) -> None:
        write = self._write
        write(TYPE_COMPLEX)
        s = repr(x.real)
        write(chr(len(s)))
        write(s)
        s = repr(x.imag)
        write(chr(len(s)))
        write(s)

    try:
        dispatch[complex] = dump_complex
    except NameError:
        pass

    def dump_dict(self, x) -> None:
        self._write(TYPE_DICT)
        for key, value in x.items():
            self.dump(key)
            self.dump(value)
        self._write(TYPE_NULL)

    dispatch[dict] = dump_dict

    def dump_ellipsis(self, _) -> None:
        self._write(TYPE_ELLIPSIS)

    try:
        dispatch[type(Ellipsis)] = dump_ellipsis
    except NameError:
        pass

    def dump_float(self, x) -> None:
        write = self._write
        write(TYPE_FLOAT)
        s = repr(x)
        write(chr(len(s)))
        write(s)

    dispatch[float] = dump_float
    dispatch[TYPE_BINARY_FLOAT] = dump_float

    def dump_frozenset(self, fs: frozenset) -> None:
        """
        Save marshalled version of frozenset fs.
        """
        self.dump_collection(TYPE_FROZENSET, fs)

    try:
        dispatch[frozenset] = dump_frozenset
    except NameError:
        pass

    def w_long(self, x: int) -> None:
        a = chr(x & 0xFF)
        x >>= 8
        b = chr(x & 0xFF)
        x >>= 8
        c = chr(x & 0xFF)
        x >>= 8
        d = chr(x & 0xFF)
        self._write(a + b + c + d)

    def w_long64(self, x) -> None:
        self.w_long(x)
        self.w_long(x >> 32)

    def dump_none(self, _) -> None:
        self._write(TYPE_NONE)

    dispatch[type(None)] = dump_none

    def dump_int(self, value: int) -> None:
        if -(1 << 31) <= value < (1 << 31):
            self._write(TYPE_INT)
            self.w_long(value)
        elif -(1 << 63) <= value < (1 << 63):
            self._write(TYPE_INT64)
            self.w_long64(value)
        else:
            self.dump_long(value)

    dispatch[int] = dump_int

    def dump_list(self, x) -> None:
        self._write(TYPE_LIST)
        self.w_long(len(x))
        for item in x:
            self.dump(item)

    dispatch[list] = dump_list

    def dump_long(self, x) -> None:
        self._write(TYPE_LONG)
        sign = 1
        if x < 0:
            sign = -1
            x = -x
        digits = []
        while x:
            digits.append(x & 0x7FFF)
            x = x >> 15
        self.w_long(len(digits) * sign)
        for d in digits:
            self.w_short(d)

    try:
        long
    except NameError:
        dispatch[int] = dump_long
    else:
        dispatch[long] = dump_long  # noqa

    def dump_set(self, s: set[Any]) -> None:
        """
        Save marshalled version of set s.
        """
        self.dump_collection(TYPE_SET, s)

    dispatch[set] = dump_set

    def w_short(self, x: int) -> None:
        self._write(chr(x & 0xFF))
        self._write(chr((x >> 8) & 0xFF))

    def dump_stopiter(self, x) -> None:
        if x is not StopIteration:
            raise ValueError("unmarshallable object")
        self._write(TYPE_STOPITER)

    dispatch[type(StopIteration)] = dump_stopiter

    def dump_string(self, s) -> None:
        if self.python_version >= (3, 0):
            type_code = TYPE_STRING
        else:
            # Python 2.x.
            # FIXME: save string somewhere if it isn't in string table.
            type_code = TYPE_INTERNED if s in self.reference_objects else TYPE_STRING

        self._write(type_code)
        self.w_long(len(s))
        self._write(s)

    dispatch[bytes] = dump_string
    dispatch[bytearray] = dump_string

    def dump_tuple(self, tuple_object: tuple) -> None:
        type_code = TYPE_TUPLE
        self._write(type_code)
        self.w_long(len(tuple_object))
        for item in tuple_object:
            self.dump(item)

    dispatch[tuple] = dump_tuple
    dispatch[TYPE_TUPLE] = dump_tuple
    dispatch[TYPE_LIST] = dump_tuple

    def dump_unicode(self, s) -> None:
        if self.python_version < (2, 0):
            type_code = TYPE_STRING
        elif (2, 0) <= self.python_version < (3, 0):
            # FIXME: probably need to save string somewhere
            # if it isn't in string table.
            type_code = TYPE_INTERNED if s in self.reference_objects else TYPE_STRING
            if isinstance(s, UnicodeForPython3):
                # A Python 2 Unicode string, its value is the UTF-8 data.
                type_code = TYPE_UNICODE
                s = s.value
            elif isinstance(s, str):
                # xdis.unmarshal decodes strings as UTF-8.
                s = s.encode("utf-8", "surrogatepass")
        else:
            type_code = TYPE_UNICODE
            if isinstance(s, str):
                s = s.encode("utf-8", "surrogatepass")

        self._write(type_code)
        self.w_long(len(s))
        self._write(s)

    try:
        unicode
    except NameError:
        dispatch[str] = dump_unicode
    else:
        dispatch[unicode] = dump_unicode  # noqa


class _RefMarshaller:
    """Marshalling routine for the format used since Python 3.4.

    Any object can be written with FLAG_REF set. The reader numbers these
    objects in the order in which they start, and a later TYPE_REF stands for the
    object with that number. So the numbering here has to follow every FLAG_REF
    that is written.
    """

    def __init__(
        self,
        python_version: tuple,
        is_pypy: bool | None = None,
        collection_order={},
        reference_objects=set(),
    ) -> None:
        self.buffer = bytearray()
        self.python_version = python_version
        self.is_pypy = is_pypy
        self.collection_order = collection_order
        self.reference_objects = reference_objects
        # Maps the id of an object to its reference number. The objects are kept
        # in a list too, so that an id cannot be used again while we are writing.
        self.ref_index: dict[int, int] = {}
        self.ref_objects: list = []

    def w_byte(self, value: int) -> None:
        self.buffer.append(value)

    def w_long(self, value: int) -> None:
        self.buffer += (value & 0xFFFFFFFF).to_bytes(4, "little")

    def w_type(self, type_code: str, flag_ref: int = 0) -> None:
        self.buffer.append(ord(type_code) | flag_ref)

    def w_sized(self, type_code: str, flag_ref: int, data: bytes) -> None:
        self.w_type(type_code, flag_ref)
        self.w_long(len(data))
        self.buffer += data

    def dump(self, x, interned: bool = False) -> None:
        """Write object `x`. `interned` is set for strings used as a name."""
        if x is None:
            self.w_type(TYPE_NONE)
        elif x is StopIteration:
            self.w_type(TYPE_STOPITER)
        elif x is Ellipsis:
            self.w_type(TYPE_ELLIPSIS)
        elif x is True:
            self.w_type(TYPE_TRUE)
        elif x is False:
            self.w_type(TYPE_FALSE)
        elif (ref := self.ref_index.get(id(x))) is not None:
            self.w_type(TYPE_REF)
            self.w_long(ref)
        else:
            self.dump_object(x, self.add_reference(x), interned)

    def add_reference(self, x) -> int:
        """Return FLAG_REF, and number `x`, unless `x` is known to have been
        read without that flag."""
        try:
            is_known = x in self.reference_objects
        except TypeError:
            # Unhashable. xdis.unmarshal keeps the objects that have FLAG_REF in
            # a set, so it cannot read these with that flag.
            return 0
        if self.ref_objects and self.reference_objects and not is_known:
            return 0
        self.ref_index[id(x)] = len(self.ref_objects)
        self.ref_objects.append(x)
        return FLAG_REF

    def dump_object(self, x, flag_ref: int, interned: bool) -> None:
        if isinstance(x, int):
            self.dump_int(x, flag_ref)
        elif isinstance(x, float):
            self.w_type(TYPE_BINARY_FLOAT, flag_ref)
            self.buffer += struct.pack("<d", x)
        elif isinstance(x, complex):
            self.w_type(TYPE_BINARY_COMPLEX, flag_ref)
            self.buffer += struct.pack("<dd", x.real, x.imag)
        elif isinstance(x, str):
            self.dump_str(x, flag_ref, interned)
        elif isinstance(x, (bytes, bytearray)):
            self.w_sized(TYPE_STRING, flag_ref, x)
        elif isinstance(x, tuple):
            self.dump_tuple(x, flag_ref)
        elif isinstance(x, list):
            self.w_type(TYPE_LIST, flag_ref)
            self.w_long(len(x))
            for item in x:
                self.dump(item)
        elif isinstance(x, (set, frozenset)):
            self.dump_set(x, flag_ref)
        elif isinstance(x, slice):
            self.w_type(TYPE_SLICE, flag_ref)
            self.dump(x.start)
            self.dump(x.stop)
            self.dump(x.step)
        elif isinstance(x, (Code3, types.CodeType)):
            self.dump_code(x, flag_ref)
        elif type(x).__name__ in ("frozendict", "FrozenDictPrePython315"):
            self.dump_items(TYPE_FROZENDICT, x, flag_ref)
        elif isinstance(x, dict):
            self.dump_items(TYPE_DICT, x, flag_ref)
        else:
            raise ValueError("unmarshallable object")

    def dump_int(self, x: int, flag_ref: int) -> None:
        if -(1 << 31) <= x < (1 << 31):
            self.w_type(TYPE_INT, flag_ref)
            self.w_long(x)
            return

        self.w_type(TYPE_LONG, flag_ref)
        digits = []
        rest = abs(int(x))
        while rest:
            digits.append(rest & 0x7FFF)
            rest >>= 15
        self.w_long(len(digits) if x > 0 else -len(digits))
        for digit in digits:
            self.buffer += digit.to_bytes(2, "little")

    def dump_str(self, x: str, flag_ref: int, interned: bool) -> None:
        if not x.isascii():
            type_code = TYPE_INTERNED if interned else TYPE_UNICODE
            self.w_sized(type_code, flag_ref, x.encode("utf-8", "surrogatepass"))
        elif len(x) < 256:
            type_code = TYPE_SHORT_ASCII_INTERNED if interned else TYPE_SHORT_ASCII
            self.w_type(type_code, flag_ref)
            self.w_byte(len(x))
            self.buffer += x.encode("ascii")
        else:
            type_code = TYPE_ASCII_INTERNED if interned else TYPE_ASCII
            self.w_sized(type_code, flag_ref, x.encode("ascii"))

    def dump_tuple(self, x: tuple, flag_ref: int, interned: bool = False) -> None:
        if len(x) < 256:
            self.w_type(TYPE_SMALL_TUPLE, flag_ref)
            self.w_byte(len(x))
        else:
            self.w_type(TYPE_TUPLE, flag_ref)
            self.w_long(len(x))
        for item in x:
            self.dump(item, interned)

    def dump_set(self, x: set | frozenset, flag_ref: int) -> None:
        self.w_type(TYPE_FROZENSET if isinstance(x, frozenset) else TYPE_SET, flag_ref)
        self.w_long(len(x))
        # Keep the order that the elements were read in. The elements themselves
        # come from `x`, because equal sets, like {1} and {True}, share one order.
        elements = {element: element for element in x}
        order = self.collection_order.get(x, x) if isinstance(x, frozenset) else x
        for element in order:
            self.dump(elements[element])

    def dump_items(self, type_code: str, x, flag_ref: int) -> None:
        self.w_type(type_code, flag_ref)
        for key, value in x.items():
            self.dump(key)
            self.dump(value)
        self.w_type(TYPE_NULL)

    def dump_names(self, names: tuple) -> None:
        if (ref := self.ref_index.get(id(names))) is not None:
            self.w_type(TYPE_REF)
            self.w_long(ref)
        else:
            self.dump_tuple(names, self.add_reference(names), interned=True)

    def dump_code(self, code, flag_ref: int) -> None:
        if (
            isinstance(code, types.CodeType)
            and PYTHON_VERSION_TRIPLE[:2] != self.python_version[:2]
        ):
            raise RuntimeError(
                f"code type passed for version {version_tuple_to_str()} but we are writing version {self.python_version}"
            )
        # PyPy kept the older layout in 3.11.
        has_localsplus = self.python_version >= (3, 11) and not self.is_pypy

        self.w_type(TYPE_CODE, flag_ref)
        self.w_long(code.co_argcount)
        if self.python_version >= (3, 8):
            self.w_long(code.co_posonlyargcount)
        self.w_long(code.co_kwonlyargcount)
        if not has_localsplus:
            self.w_long(code.co_nlocals)
        self.w_long(code.co_stacksize)
        self.w_long(code.co_flags)
        self.dump(code.co_code)
        self.dump(tuple(code.co_consts))
        self.dump_names(tuple(code.co_names))
        if has_localsplus:
            names, kinds = self.localsplus(code)
            self.dump_names(names)
            self.dump(kinds)
        else:
            self.dump_names(tuple(code.co_varnames))
            self.dump_names(tuple(code.co_freevars))
            self.dump_names(tuple(code.co_cellvars))
        self.dump(code.co_filename)
        self.dump(code.co_name, interned=True)
        if self.python_version >= (3, 11):
            self.dump(code.co_qualname, interned=True)
        self.w_long(code.co_firstlineno)
        # 3.10 and greater uses co_linetable.
        self.dump(
            code.co_linetable if self.python_version >= (3, 10) else code.co_lnotab
        )
        if has_localsplus:
            self.dump(code.co_exceptiontable)

    def localsplus(self, code) -> tuple[tuple, bytes]:
        """Return the names of all variables of `code`, and a byte with the
        CO_FAST_... flags for each of them. Python 3.11 and later store these
        instead of co_varnames, co_cellvars and co_freevars.
        """
        varnames = tuple(code.co_varnames)
        cells = tuple(name for name in code.co_cellvars if name not in varnames)
        freevars = tuple(code.co_freevars)

        positional = code.co_argcount
        args = positional + code.co_kwonlyargcount
        kinds = bytearray()
        for i, name in enumerate(varnames):
            kind = CO_FAST_LOCAL
            if name in code.co_cellvars:
                kind |= CO_FAST_CELL
            if not code.co_flags & CO_OPTIMIZED:
                # Outside of a function, only the variables of an inlined
                # comprehension are fast locals.
                kind |= CO_FAST_HIDDEN
            if self.python_version >= (3, 14):
                if i < code.co_posonlyargcount:
                    kind |= CO_FAST_ARG_POS
                elif i < positional:
                    kind |= CO_FAST_ARG_POS | CO_FAST_ARG_KW
                elif i < args:
                    kind |= CO_FAST_ARG_KW
                elif i == args and code.co_flags & CO_VARARGS:
                    kind |= CO_FAST_ARG_VAR | CO_FAST_ARG_POS
                elif (
                    i == args + bool(code.co_flags & CO_VARARGS)
                    and code.co_flags & CO_VARKEYWORDS
                ):
                    kind |= CO_FAST_ARG_VAR | CO_FAST_ARG_KW
            kinds.append(kind)
        kinds += bytes([CO_FAST_CELL]) * len(cells)
        kinds += bytes([CO_FAST_FREE]) * len(freevars)
        return varnames + cells + freevars, bytes(kinds)


class _NULL:
    pass


class _StringBuffer:
    def __init__(self, value) -> None:
        self.bufstr = value
        self.bufpos = 0

    def read(self, n):
        pos = self.bufpos
        newpos = pos + n
        ret = self.bufstr[pos:newpos]
        self.bufpos = newpos
        return ret


class _Unmarshaller:
    dispatch = {}

    def __init__(self, readfunc, python_version: bool, is_pypy: bool) -> None:
        self._read = readfunc
        self._stringtable = []
        self.is_pypy = is_pypy
        self.python_version = python_version

    def load(self):
        c = self._read(1)
        if not c:
            raise EOFError
        try:
            return self.dispatch[c](self)
        except KeyError:
            raise ValueError("bad marshal code: %s (%s)" % (c, c))

    def r_byte(self):
        return self._read(1)

    def r_long(self):
        s = self._read(4)
        a = s[0]
        b = s[1]
        c = s[2]
        d = s[3]
        x = a | (b << 8) | (c << 16) | (d << 24)
        if d & 0x80 and x > 0:
            x = -((1 << 32) - x)
            return int(x)
        else:
            return x

    dispatch[TYPE_INT] = r_long

    def r_long64(self):
        a = self._read(1)
        b = self._read(1)
        c = self._read(1)
        d = self._read(1)
        e = self._read(1)
        f = self._read(1)
        g = self._read(1)
        h = self._read(1)
        x = a | (b << 8) | (c << 16) | (d << 24)
        x = x | (e << 32) | (f << 40) | (g << 48) | (h << 56)
        if h & 0x80 and x > 0:
            x = -((1 << 64) - x)
        return x

    dispatch[TYPE_INT64] = r_long64

    def r_short(self):
        lo = self._read(1)
        hi = self._read(1)
        x = lo | (hi << 8)
        if x & 0x8000:
            x = x - 0x10000
        return x

    def load_null(self) -> type[_NULL]:
        return _NULL

    dispatch[TYPE_NULL] = load_null

    def load_ascii(self):
        return self.r_byte()

    dispatch[TYPE_ASCII] = load_ascii

    def load_binary_float(self) -> float:
        f = self._read(8)
        return float(struct.unpack("<d", f)[0])

    dispatch[TYPE_BINARY_FLOAT] = load_binary_float

    # FIXME: GO over fo PYPY
    def load_code(self) -> Code2 | Code3 | CodeType:
        argcount = self.r_long()
        if self.python_version and self.python_version >= (3, 0):
            is_python3 = True
            kwonlyargcount = self.r_long()
        else:
            is_python3 = False
        nlocals = self.r_long()
        stacksize = self.r_long()
        flags = self.r_long()
        code = self.load()
        consts = self.load()
        names = self.load()
        varnames = self.load()
        freevars = self.load()
        cellvars = self.load()
        filename = self.load()
        name = self.load()
        firstlineno = self.r_long()
        lnotab = self.load()
        if is_python3:
            return types.CodeType(
                argcount,
                kwonlyargcount,
                nlocals,
                stacksize,
                flags,
                code,
                consts,
                names,
                varnames,
                filename,
                name,
                firstlineno,
                lnotab,
                freevars,
                cellvars,
            )
        else:
            return Code2(
                argcount,
                nlocals,
                stacksize,
                flags,
                code,
                consts,
                names,
                varnames,
                filename,
                name,
                firstlineno,
                lnotab,
                freevars,
                cellvars,
            )

    dispatch[TYPE_CODE] = load_code

    def load_complex(self) -> complex:
        n = self._read(1)
        s = self._read(n)
        real = float(s)
        n = self._read(1)
        s = self._read(n)
        imag = float(s)
        return complex(real, imag)

    dispatch[TYPE_COMPLEX] = load_complex

    def load_dict(self):
        d = {}
        while 1:
            key = self.load()
            if key is _NULL:
                break
            value = self.load()
            d[key] = value
        return d

    dispatch[TYPE_DICT] = load_dict

    def load_ellipsis(self) -> EllipsisType:
        return Ellipsis

    dispatch[TYPE_ELLIPSIS] = load_ellipsis

    def load_false(self) -> bool:
        return False

    dispatch[TYPE_FALSE] = load_false

    def load_float(self) -> float:
        n = self._read(1)
        s = self._read(n)
        return float(s)

    dispatch[TYPE_FLOAT] = load_float

    def load_frozenset(self):
        n = self.r_long()
        args = [self.load() for i in range(n)]
        return frozenset(args)

    dispatch[TYPE_FROZENSET] = load_frozenset

    def load_interned(self) -> str:
        n = self.r_long()
        ret = intern(self._read(n))
        self._stringtable.append(ret)
        return ret

    dispatch[TYPE_INTERNED] = load_interned

    def load_list(self):
        n = self.r_long()
        list = [self.load() for i in range(n)]
        return list

    dispatch[TYPE_LIST] = load_list

    def load_long(self):
        size = self.r_long()
        sign = 1
        if size < 0:
            sign = -1
            size = -size
        x = 0
        for i in range(size):
            d = self.r_short()
            x = x | (d << (i * 15))
        return x * sign

    dispatch[TYPE_LONG] = load_long

    def load_none(self) -> None:
        return None

    dispatch[TYPE_NONE] = load_none

    def load_set(self):
        n = self.r_long()
        args = [self.load() for i in range(n)]
        return set(args)

    dispatch[TYPE_SET] = load_set

    def load_stopiter(self) -> type[StopIteration]:
        return StopIteration

    dispatch[TYPE_STOPITER] = load_stopiter

    def load_string(self):
        n = self.r_long()
        return self._read(n)

    dispatch[TYPE_STRING] = load_string

    def load_stringref(self):
        n = self.r_long()
        return self._stringtable[n]

    dispatch[TYPE_STRINGREF] = load_stringref

    def load_true(self) -> bool:
        return True

    dispatch[TYPE_TRUE] = load_true

    def load_tuple(self):
        return tuple(self.load_list())

    dispatch[TYPE_TUPLE] = load_tuple

    def load_unicode(self):
        n = self.r_long()
        s = self._read(n)
        ret = s.decode("utf8")
        return ret

    dispatch[TYPE_UNICODE] = load_unicode


# ________________________________________________________________


def _read(self, n):
    pos = self.bufpos
    newpos = pos + n
    if newpos > len(self.bufstr):
        raise EOFError
    ret = self.bufstr[pos:newpos]
    self.bufpos = newpos
    return ret


def _read1(self):
    ret = self.bufstr[self.bufpos]
    self.bufpos += 1
    return ret


def _r_short(self):
    lo = _read1(self)
    hi = _read1(self)
    x = lo | (hi << 8)
    if x & 0x8000:
        x = x - 0x10000
    return x


def _r_long(self):
    # inlined this most common case
    p = self.bufpos
    s = self.bufstr
    a = s[p]
    b = s[p + 1]
    c = s[p + 2]
    d = s[p + 3]
    self.bufpos += 4
    x = a | (b << 8) | (c << 16) | (d << 24)
    if d & 0x80 and x > 0:
        x = -((1 << 32) - x)
        return int(x)
    else:
        return x


def _r_long64(self):
    a = _read1(self)
    b = _read1(self)
    c = _read1(self)
    d = _read1(self)
    e = _read1(self)
    f = _read1(self)
    g = _read1(self)
    h = _read1(self)
    x = a | (b << 8) | (c << 16) | (d << 24)
    x = x | (e << 32) | (f << 40) | (g << 48) | (h << 56)
    if h & 0x80 and x > 0:
        x = -((1 << 64) - x)
    return x


_load_dispatch = {}


class _FastUnmarshaller:
    dispatch = {}

    def __init__(self, buffer, python_version=None) -> None:
        self.bufstr = buffer
        self.bufpos = 0
        self._stringtable = []
        self.python_version = python_version

    def load(self):
        # make flow space happy
        c = "?"
        try:
            c = self.bufstr[self.bufpos]
            c = chr(c)
            self.bufpos += 1
            return _load_dispatch[c](self)
        except KeyError:
            exception = ValueError(
                "bad marshal code at position %d: %c" % (self.bufpos - 1, c)
            )
        except IndexError:
            exception = EOFError
        raise exception

    def load_null(self) -> type[_NULL]:
        return _NULL

    dispatch[TYPE_NULL] = load_null

    def load_none(self) -> None:
        return None

    dispatch[TYPE_NONE] = load_none

    def load_true(self) -> bool:
        return True

    dispatch[TYPE_TRUE] = load_true

    def load_false(self) -> bool:
        return False

    dispatch[TYPE_FALSE] = load_false

    def load_stopiter(self) -> type[StopIteration]:
        return StopIteration

    dispatch[TYPE_STOPITER] = load_stopiter

    def load_ellipsis(self) -> EllipsisType:
        return Ellipsis

    dispatch[TYPE_ELLIPSIS] = load_ellipsis

    def load_int(self):
        return _r_long(self)

    dispatch[TYPE_INT] = load_int

    def load_int64(self):
        return _r_long64(self)

    dispatch[TYPE_INT64] = load_int64

    def load_long(self):
        size = _r_long(self)
        sign = 1
        if size < 0:
            sign = -1
            size = -size
        x = 0
        for i in range(size):
            d = _r_short(self)
            x = x | (d << (i * 15))
        return x * sign

    dispatch[TYPE_LONG] = load_long

    def load_float(self) -> float:
        n = _read1(self)
        s = _read(self, n)
        return float(s)

    dispatch[TYPE_FLOAT] = load_float

    def load_complex(self) -> complex:
        n = _read1(self)
        s = _read(self, n)
        real = float(s)
        n = _read1(self)
        s = _read(self, n)
        imag = float(s)
        return complex(real, imag)

    dispatch[TYPE_COMPLEX] = load_complex

    def load_string(self):
        n = _r_long(self)
        return _read(self, n)

    dispatch[TYPE_STRING] = load_string

    def load_interned(self) -> str:
        n = _r_long(self)
        s = _read(self, n)
        s = s.decode("utf8")
        ret = intern(s)
        self._stringtable.append(ret)
        return ret

    dispatch[TYPE_INTERNED] = load_interned

    def load_stringref(self):
        n = _r_long(self)
        return self._stringtable[n]

    dispatch[TYPE_STRINGREF] = load_stringref

    def load_unicode(self):
        n = _r_long(self)
        s = _read(self, n)
        ret = s.decode("utf8")
        return ret

    dispatch[TYPE_UNICODE] = load_unicode

    def load_tuple(self):
        return tuple(self.load_list())

    dispatch[TYPE_TUPLE] = load_tuple

    def load_list(self):
        n = _r_long(self)
        list = []
        for i in range(n):
            list.append(self.load())
        return list

    dispatch[TYPE_LIST] = load_list

    def load_dict(self):
        d = {}
        while 1:
            key = self.load()
            if key is _NULL:
                break
            value = self.load()
            d[key] = value
        return d

    dispatch[TYPE_DICT] = load_dict

    def load_code(self) -> Code2 | CodeType:
        argcount = _r_long(self)
        nlocals = _r_long(self)
        stacksize = _r_long(self)
        flags = _r_long(self)
        code = self.load()
        consts = self.load()
        names = self.load()
        varnames = self.load()
        freevars = self.load()
        cellvars = self.load()
        filename = self.load()
        name = self.load()
        firstlineno = _r_long(self)
        lnotab = self.load()
        if isinstance(name, bytes):
            name = name.decode()
        return Code2(
            argcount,
            nlocals,
            stacksize,
            flags,
            code,
            consts,
            names,
            varnames,
            filename.decode(),
            name,
            firstlineno,
            lnotab,
            freevars,
            cellvars,
        )

    dispatch[TYPE_CODE] = load_code

    def load_set(self):
        n = _r_long(self)
        args = [self.load() for i in range(n)]
        return set(args)

    dispatch[TYPE_SET] = load_set

    def load_frozenset(self):
        n = _r_long(self)
        args = [self.load() for i in range(n)]
        return frozenset(args)

    dispatch[TYPE_FROZENSET] = load_frozenset


_load_dispatch = _FastUnmarshaller.dispatch

# _________________________________________________________________
#
# user interface

version = 1


@builtinify
def dump(
    x,
    f,
    version: int = version,
    python_version: tuple = PYTHON_VERSION_TRIPLE,
    is_pypy: bool | None = None,
) -> None:
    # XXX 'version' is ignored, we always dump in a version-0-compatible format
    m = _Marshaller(f.write, python_version, is_pypy)
    m.dump(x)


@builtinify
def load(f, python_version: tuple = PYTHON_VERSION_TRIPLE, is_pypy=None):
    um = _Unmarshaller(f.read, python_version, is_pypy)
    return um.load()


@builtinify
def dumps(
    x,
    python_version: tuple[int, ...] = PYTHON_VERSION_TRIPLE,
    is_pypy: bool | None = None,
) -> bytes | str:
    collection_order = x.collection_order if hasattr(x, "collection_order") else {}
    reference_objects = (
        x.reference_objects if hasattr(x, "reference_objects") else set()
    )
    if python_version >= (3, 4):
        writer = _RefMarshaller(
            python_version, is_pypy, collection_order, reference_objects
        )
        writer.dump(x)
        return bytes(writer.buffer)

    buffer = []
    m = _Marshaller(
        buffer.append,
        python_version=python_version,
        is_pypy=is_pypy,
        collection_order=collection_order,
        reference_objects=reference_objects,
    )
    m.dump(x)
    if python_version:
        is_python3 = python_version >= (3, 0)
    else:
        is_python3 = True

    if is_python3:
        if PYTHON_VERSION_TRIPLE >= (3, 0):
            # Python 3.x handling  Python 3.x
            buf = []
            for b in buffer:
                if isinstance(b, str):
                    s2b = bytes(ord(b[j]) for j in range(len(b)))
                    buf.append(s2b)
                elif isinstance(b, bytearray):
                    buf.append(str(b))
                else:
                    buf.append(b)
            return b"".join(buf)
        else:
            # Python 2.x handling Python 3.x
            buf = b""
            for b in buffer:
                buf += b.decode(errors="ignore")
                pass
            return buf
    else:
        # Python 2 or 3 handling Python 2.x
        buf = []
        for b in buffer:
            if isinstance(b, str):
                if python_version < (2, 0):
                    # Python 1.x has no notion of Unicode. It uses strings.
                    buf.append(b)
                else:
                    try:
                        s2b = bytes(ord(b[j]) for j in range(len(b)))
                    except ValueError:
                        s2b = b.encode("utf-8")
                    buf.append(s2b)
            elif isinstance(b, bytearray):
                buf.append(str(b))
            else:
                buf.append(b)

        return b"".join(buf)


@builtinify
def loads(s, python_version=None):
    um = _FastUnmarshaller(s, python_version)
    return um.load()
