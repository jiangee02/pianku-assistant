# -*- coding: utf-8 -*-
"""Windows 原生文件夹多选对话框（IFileOpenDialog，基于 comtypes）。

接口声明严格按 Windows SDK shobjidl_core.h / Wine shobjidl.idl 的方法顺序，
虚表由 comtypes 自动处理。方法顺序（完整 vtable 索引）：
  IShellItemArray: BindToHandler(3) GetPropertyStore(4) GetPropertyDescriptionList(5)
                   GetAttributes(6) GetCount(7) GetItemAt(8) EnumItems(9)
  IShellItem:      BindToHandler(3) GetParent(4) GetDisplayName(5) GetAttributes(6) Compare(7)
  IFileDialog:     Show(3) ... SetOptions(9) GetOptions(10) ... SetTitle(17) ... SetFilter(26)
  IFileOpenDialog: GetResults(27) GetSelectedItems(28)

- 确定：返回选中的文件夹路径列表（可多选）
- 取消：返回 None
- 异常：向上抛出，由调用方提示

必须在 GUI 主线程直接调用（模态对话框需要主线程消息循环）。
"""
import ctypes
import comtypes
import comtypes.client
from comtypes import (GUID, HRESULT, STDMETHOD, IUnknown, c_void_p, c_ulong,
                      c_wchar_p, POINTER, CoInitialize)

_SIGDN_FILESYSPATH = 0x80058000
_FOS_PICKFOLDERS = 0x20
_FOS_ALLOWMULTISELECT = 0x200


# ---- COM 接口声明（顺序严格对齐官方 IDL；占位用无参 STDMETHOD）----
class IShellItem(IUnknown):
    _iid_ = GUID('{43826D1E-E718-42EE-BC55-A1E261C37BFE}')
    _methods_ = [
        STDMETHOD(HRESULT, 'BindToHandler'),
        STDMETHOD(HRESULT, 'GetParent'),
        STDMETHOD(HRESULT, 'GetDisplayName', (c_ulong, POINTER(c_void_p))),
        STDMETHOD(HRESULT, 'GetAttributes'),
        STDMETHOD(HRESULT, 'Compare'),
    ]


class IShellItemArray(IUnknown):
    _iid_ = GUID('{B63EA76D-1F85-456F-A19C-48159EFA858B}')
    _methods_ = [
        STDMETHOD(HRESULT, 'BindToHandler'),
        STDMETHOD(HRESULT, 'GetPropertyStore'),
        STDMETHOD(HRESULT, 'GetPropertyDescriptionList'),
        STDMETHOD(HRESULT, 'GetAttributes'),
        STDMETHOD(HRESULT, 'GetCount', (POINTER(c_ulong),)),
        STDMETHOD(HRESULT, 'GetItemAt', (c_ulong, POINTER(POINTER(IShellItem)))),
        STDMETHOD(HRESULT, 'EnumItems'),
    ]


class IModalWindow(IUnknown):
    _iid_ = GUID('{B4DB1657-70D7-485E-8E3E-6FCB5A5C1802}')
    _methods_ = [
        STDMETHOD(HRESULT, 'Show', (c_void_p,)),
    ]


class IFileDialog(IModalWindow):
    _iid_ = GUID('{42F85136-DB7E-439C-85F1-E4075D135FC8}')
    _methods_ = [
        STDMETHOD(HRESULT, 'SetFileTypes'),
        STDMETHOD(HRESULT, 'SetFileTypeIndex'),
        STDMETHOD(HRESULT, 'GetFileTypeIndex'),
        STDMETHOD(HRESULT, 'Advise'),
        STDMETHOD(HRESULT, 'Unadvise'),
        STDMETHOD(HRESULT, 'SetOptions', (c_ulong,)),
        STDMETHOD(HRESULT, 'GetOptions', (POINTER(c_ulong),)),
        STDMETHOD(HRESULT, 'SetDefaultFolder'),
        STDMETHOD(HRESULT, 'SetFolder'),
        STDMETHOD(HRESULT, 'GetFolder'),
        STDMETHOD(HRESULT, 'GetCurrentSelection'),
        STDMETHOD(HRESULT, 'SetFileName', (c_wchar_p,)),
        STDMETHOD(HRESULT, 'GetFileName'),
        STDMETHOD(HRESULT, 'SetTitle', (c_wchar_p,)),
        STDMETHOD(HRESULT, 'SetOkButtonLabel'),
        STDMETHOD(HRESULT, 'SetFileNameLabel'),
        STDMETHOD(HRESULT, 'GetResult'),
        STDMETHOD(HRESULT, 'AddPlace'),
        STDMETHOD(HRESULT, 'SetDefaultExtension'),
        STDMETHOD(HRESULT, 'Close'),
        STDMETHOD(HRESULT, 'SetClientGuid'),
        STDMETHOD(HRESULT, 'ClearClientData'),
        STDMETHOD(HRESULT, 'SetFilter'),
    ]


class IFileOpenDialog(IFileDialog):
    _iid_ = GUID('{D57C7288-D4AD-4768-BE02-9D969532D960}')
    _methods_ = [
        STDMETHOD(HRESULT, 'GetResults', (POINTER(POINTER(IShellItemArray)),)),
        STDMETHOD(HRESULT, 'GetSelectedItems'),
    ]


_CLSID_FILE_OPEN_DIALOG = GUID('{DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7}')


def pick_folders(parent_hwnd=0, title='选择来源文件夹（可按住 Ctrl / Shift 多选）'):
    """打开系统原生文件夹多选对话框（必须在 GUI 主线程调用）。

    确定 -> 文件夹路径列表；取消 -> None；异常 -> 向上抛出。
    """
    CoInitialize()
    dlg = comtypes.client.CreateObject(_CLSID_FILE_OPEN_DIALOG,
                                       interface=IFileOpenDialog)
    try:
        opts = c_ulong()
        dlg.GetOptions(comtypes.byref(opts))
        # FOS_PICKFOLDERS + FOS_ALLOWMULTISELECT；按微软文档清除 FOS_FORCEFILESYSTEM
        new_opts = (opts.value | _FOS_PICKFOLDERS | _FOS_ALLOWMULTISELECT) & ~0x40
        dlg.SetOptions(new_opts)
        if title:
            dlg.SetTitle(title)

        # comtypes 对失败的 HRESULT 会抛 COMError；用户取消(0x800704C7)须识别为正常取消
        try:
            hr = dlg.Show(c_void_p(int(parent_hwnd or 0)))
        except comtypes.COMError as e:
            if e.args and e.args[0] == -2147023673:  # HRESULT_FROM_WIN32(ERROR_CANCELLED)
                return None
            raise
        if int(hr) < 0:
            return None

        # out 参数显式 byref（comtypes 不会自动返回这些）
        arr = POINTER(IShellItemArray)()
        dlg.GetResults(comtypes.byref(arr))
        if not arr:
            return None
        count = c_ulong()
        arr.GetCount(comtypes.byref(count))
        paths = []
        for i in range(count.value):
            item = POINTER(IShellItem)()
            arr.GetItemAt(i, comtypes.byref(item))
            if not item:
                continue
            name_ptr = c_void_p()
            item.GetDisplayName(_SIGDN_FILESYSPATH, comtypes.byref(name_ptr))
            if name_ptr.value:
                path = ctypes.wstring_at(name_ptr)
                ctypes.windll.ole32.CoTaskMemFree(name_ptr)
                if path not in paths:
                    paths.append(path)
        return paths or None
    finally:
        try:
            dlg.Close(0)
        except Exception:
            pass
