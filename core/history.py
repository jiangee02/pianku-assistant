# -*- coding: utf-8 -*-
"""历史日志/撤销清单的清理策略：只预览，不自动删。

保留规则：undo 清单留最近 N 条；运行日志留最近 M 天。
crash.log（异常排查用）永远保留，配置与缓存也不碰。
"""
import ctypes
import os
import time
from ctypes import wintypes

from .config import LOG_DIR, UNDO_DIR

KEEP_UNDO = 40
KEEP_LOG_DAYS = 90


def _files(folder, pattern):
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    out = []
    for name in names:
        if not pattern(name):
            continue
        p = os.path.join(folder, name)
        if os.path.isfile(p):
            out.append(p)
    return out


def preview(keep_undo=KEEP_UNDO, keep_days=KEEP_LOG_DAYS, now=None):
    """返回 {'undo': [...], 'logs': [...]}：按规则将要删掉的旧文件"""
    now = time.time() if now is None else now
    undos = _files(UNDO_DIR, lambda n: n.startswith('manifest_')
                   and n.endswith('.json'))
    undos.sort(key=lambda p: (os.path.getmtime(p), p), reverse=True)
    cutoff = now - max(0, keep_days) * 86400
    logs = _files(LOG_DIR, lambda n: n.endswith('.log') and n != 'crash.log')
    logs = [p for p in logs if os.path.getmtime(p) < cutoff]
    logs.sort(key=os.path.getmtime)
    return {'undo': undos[max(0, keep_undo):], 'logs': logs}


def counts():
    """界面上显示当前历史数量"""
    return {
        'undo': len(_files(UNDO_DIR, lambda n: n.startswith('manifest_')
                           and n.endswith('.json'))),
        'logs': len(_files(LOG_DIR, lambda n: n.endswith('.log'))),
    }


def _to_recycle_bin(paths):
    """Windows 回收站；失败时保留文件，绝不降级为永久删除。
    返回仍留在原处、未能移入回收站的路径（撤销清单丢了就没有回退能力）。"""
    if not paths:
        return []
    if os.name == 'nt':
        class SHFILEOPSTRUCTW(ctypes.Structure):
            _fields_ = [
                ('hwnd', wintypes.HWND),
                ('wFunc', wintypes.UINT),
                ('pFrom', wintypes.LPCWSTR),
                ('pTo', wintypes.LPCWSTR),
                ('fFlags', ctypes.c_ushort),
                ('fAnyOperationsAborted', wintypes.BOOL),
                ('hNameMappings', ctypes.c_void_p),
                ('lpszProgressTitle', wintypes.LPCWSTR),
            ]

        try:
            op = SHFILEOPSTRUCTW()
            op.hwnd = None
            op.wFunc = 3           # FO_DELETE
            op.pFrom = '\0'.join(paths) + '\0\0'
            op.pTo = None
            op.fFlags = 0x0004 | 0x0010 | 0x0040   # SILENT | NOCONFIRMATION | ALLOWUNDO
            res = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        except Exception:
            pass
    # 不论 API 失败、用户取消、还是回收站不可用：只报告「没能移走」，文件一律留着
    return [p for p in paths if os.path.exists(p)]


def cleanup(plan, recycle=True):
    """按 preview() 的结果删除；recycle=False 仅供测试用（会真正永久删除）"""
    paths = list(plan.get('undo') or []) + list(plan.get('logs') or [])
    if recycle:
        failed = _to_recycle_bin(paths)
    else:
        failed = []
        for p in paths:
            try:
                os.remove(p)
            except OSError:
                failed.append(p)
    return {'deleted': len(paths) - len(failed), 'failed': failed}
