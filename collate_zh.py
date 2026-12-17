# -*- coding: utf-8 -*-
"""按 Windows 中文排序规则比名字：汉字走拼音序，数字按大小（第2集排在第10集前）。
   只用系统 API，打包不用带额外的库；取不到就退回普通比较。"""
import ctypes
import functools

_IGNORE_CASE = 0x00000001
_DIGITS_AS_NUMBERS = 0x00000008

try:
    _cmp_ex = ctypes.windll.kernel32.CompareStringEx
    _cmp_ex.restype = ctypes.c_int
    _cmp_ex.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32,
                        ctypes.c_wchar_p, ctypes.c_int,
                        ctypes.c_wchar_p, ctypes.c_int,
                        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ssize_t]
except Exception:       # 非 Windows 或老系统
    _cmp_ex = None


def _cmp(a, b):
    a = a or ''
    b = b or ''
    if _cmp_ex is not None:
        try:
            r = _cmp_ex('zh-CN', _IGNORE_CASE | _DIGITS_AS_NUMBERS,
                        a, -1, b, -1, None, None, 0)
            if r == 1:          # CSTR_LESS_THAN
                return -1
            if r == 3:          # CSTR_GREATER_THAN
                return 1
            if r == 2:          # CSTR_EQUAL
                return 0
        except Exception:
            pass
    a, b = a.lower(), b.lower()
    return (a > b) - (a < b)


sort_key = functools.cmp_to_key(_cmp)
