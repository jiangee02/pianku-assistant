# -*- coding: utf-8 -*-
"""通用 UI 辅助：勾选框/单选框、体积时长格式化、结果简报。"""
import os
import subprocess
import time
import tkinter as tk

from .ui_theme import T, FONT


def box(on):
    return '☑' if on else '☐'


def open_in_explorer(path, select=True):
    """在资源管理器中打开目录；文件则定位选中。返回路径是否存在。

    注意：explorer 的 `/select,` 必须用**一整条命令字符串**传，且只给路径加引号。
    若用参数列表 `['explorer', '/select,' + 路径]`，路径含空格时 Python 会把整个
    `/select,...` 参数包上引号，Explorer 解析失败就退到「文档」目录。"""
    p = os.path.abspath(path)
    if not os.path.exists(p):
        return False
    if os.path.isdir(p):
        os.startfile(p)
    elif select:
        subprocess.Popen('explorer /select,"%s"' % p)
    else:
        os.startfile(os.path.dirname(p))
    return True



def fmt_size(n):
    n = float(n or 0)
    for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
        if n < 1024 or unit == 'TB':
            return f'{int(n)}{unit}' if unit == 'B' else f'{n:.1f}{unit}'
        n /= 1024


def fmt_dur(s):
    if not s:
        return '—'
    s = int(round(s))
    return f'{s}秒' if s < 60 else f'{s // 60}分{s % 60:02d}秒'


def fmt_fps(fps):
    if not fps:
        return '—'
    return f'{fps:g}'


def format_report_brief(op_name, success, skipped, failed, success_label='成功',
                        extra='', success_n=None):
    """界面结果区：先一行统计，再逐条列**实际执行结果**（来源 → 目标）。

    success_n：成功项的「用户视角条数」（勾了几项就报几项），
    整包被拆成几十个文件逐个搬时，内部的 move 记录数会远多于勾选数。
    跳过/失败单独成段并写明原因。
    """
    n_ok = len(success) if success_n is None else success_n
    lines = [f'== {op_name} ==',
             f'时间：{time.strftime("%Y-%m-%d %H:%M:%S")}',
             f'{success_label} {n_ok} 项 / 跳过 {len(skipped)} 项 / 失败 {len(failed)} 项']
    if success:
        lines.append(f'\n-- 明细 {n_ok} 项 --')
        for m in success[:2000]:
            src = m.get('src') or ''
            dst = m.get('dst') or ''
            lines.append(f'  • {src} → {dst}' if dst else f'  • {src}')
    if skipped:
        lines.append(f'\n-- 跳过 {len(skipped)} 项 --')
        lines += [f"  • {s['src']} {s['reason']}" for s in skipped]
    if failed:
        lines.append(f'\n-- 失败 {len(failed)} 项 --')
        lines += [f"  • {s['src']}：{s['reason']}" for s in failed]
    if extra:
        lines.append(extra)
    return '\n'.join(lines)


def chk(parent, text, variable):
    return tk.Checkbutton(parent, text=text, variable=variable,
                          bg=T['card'], fg=T['text'],
                          activebackground=T['card'], activeforeground=T['text'],
                          font=(FONT, 9), anchor='w', highlightthickness=0,
                          bd=0, padx=2, pady=2, cursor='hand2')


def radio(parent, text, variable, value):
    return tk.Radiobutton(parent, text=text, variable=variable, value=value,
                          bg=T['card'], fg=T['text'],
                          activebackground=T['card'], activeforeground=T['text'],
                          font=(FONT, 9), anchor='w', highlightthickness=0,
                          bd=0, padx=2, pady=2, cursor='hand2')


