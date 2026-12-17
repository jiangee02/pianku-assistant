# -*- coding: utf-8 -*-
"""自绘弹窗模块：确认层 / 淡入动画，从 app.py 抽出来独立维护。"""
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

from .ui_theme import T, FONT


class DialogMixin:
    def _fade_in(self, win, step=0.14):
        """弹层淡入，避免“啪”地一下跳出来"""
        try:
            win.attributes('-alpha', 0.0)
        except Exception:
            return

        def tick(a=0.0):
            a = min(1.0, a + step)
            try:
                win.attributes('-alpha', a)
            except Exception:
                return
            if a < 1.0:
                win.after(16, tick, a)
        win.after(10, tick)

    def _confirm_sheet(self, title, lines, ok_text='确定', cancel_text='取消',
                       head=True, one_line=False):
        """自绘确认层：跟主界面同一套配色，不用系统那种灰色老弹窗。
        lines 里以「→」开头的行按强调色显示，空串当作分段；
        head=False 时不画顶部标题条（标题栏已经写了，不重复）。
        内容多了正文区域带滚动条（滚轮也能滚）。
        one_line=True：每行不折行（一条一行），宽度封顶后改用横向滚动条。"""
        win = tk.Toplevel(self)
        win.withdraw()
        win.title(title)
        win.transient(self)
        win.configure(bg=T['card'])
        win.resizable(False, False)
        # 宽度跟着实际文字走：短句就小窗；one_line 模式不折行，超宽交给横向滚动条
        font = tkfont.Font(family=FONT, size=9)
        text_w = max([font.measure(str(ln)) for ln in lines] or [0])
        if one_line:
            cap = min(860, max(380, self.winfo_screenwidth() - 260))
            content_w = max(240, min(cap, text_w + 34))
            wraplen = 0
            body_w = max(content_w, text_w + 14)
        else:
            content_w = max(240, min(400, text_w + 34))
            wraplen = content_w - 16
            body_w = content_w
        if head:
            hd = tk.Frame(win, bg=T['accent_dark'])
            hd.pack(fill='x')
            tk.Label(hd, text=title, bg=T['accent_dark'], fg='#FFFFFF',
                     font=(FONT, 11, 'bold')).pack(side='left', padx=18, pady=11)
        wrap = tk.Frame(win, bg=T['card'])
        wrap.pack(fill='both', expand=True, padx=20,
                  pady=(14, 4) if head else (20, 4))
        # 横向滚动条先占住底部一条，需要时才填进去
        hstrip = tk.Frame(wrap, bg=T['card'])
        hstrip.pack(side='bottom', fill='x')
        canvas = tk.Canvas(wrap, bg=T['card'], highlightthickness=0, bd=0,
                           width=content_w)
        canvas.pack(side='left', fill='both', expand=True)
        body = tk.Frame(canvas, bg=T['card'])
        bid = canvas.create_window((0, 0), window=body, anchor='nw')
        tk.Frame(body, bg=T['card'], width=max(1, content_w - 30), height=1).pack()
        for ln in lines:
            if not ln:
                tk.Frame(body, bg=T['card'], height=6).pack(fill='x')
                continue
            arrow = '→' in ln
            tk.Label(body, text=ln, bg=T['card'],
                     fg=T['accent_dark'] if arrow else T['text'],
                     font=(FONT, 9), anchor='w', justify='left',
                     wraplength=wraplen).pack(fill='x')
        body.update_idletasks()
        need = body.winfo_reqheight()
        maxh = 300
        canvas.configure(height=min(need, maxh),
                         scrollregion=(0, 0, body_w, need))
        canvas.itemconfigure(bid, width=body_w)
        vsb = None
        if need > maxh:
            vsb = ttk.Scrollbar(wrap, orient='vertical', command=canvas.yview)
            vsb.pack(side='right', fill='y', padx=(6, 0))
            canvas.configure(yscrollcommand=vsb.set)

            def on_wheel(e):
                canvas.yview_scroll(-1 if e.delta > 0 else 1, 'units')
            win.bind('<MouseWheel>', on_wheel)
        if body_w > content_w + 1:
            hsb = ttk.Scrollbar(hstrip, orient='horizontal',
                                command=canvas.xview)
            hsb.pack(fill='x', pady=(6, 0))
            canvas.configure(xscrollcommand=hsb.set)
        tk.Frame(win, bg=T['border'], height=1).pack(fill='x', padx=20, pady=(6, 0))
        foot = tk.Frame(win, bg=T['card'])
        foot.pack(fill='x', padx=20, pady=(12, 16))
        res = {'v': False}

        def close(v):
            res['v'] = v
            try:
                win.grab_release()
            except Exception:
                pass
            win.destroy()

        ttk.Button(foot, text=ok_text, style='Primary.TButton',
                   command=lambda: close(True)).pack(side='right')
        if cancel_text:
            ttk.Button(foot, text=cancel_text, style='Ghost.TButton',
                       command=lambda: close(False)).pack(side='right', padx=(0, 10))
        win.protocol('WM_DELETE_WINDOW', lambda: close(False))
        win.bind('<Escape>', lambda e: close(False))
        win.update_idletasks()
        if need > maxh and vsb is not None:
            canvas.configure(scrollregion=(0, 0, body_w, need))
            vsb.set(*canvas.yview())      # 让滑块一打开就显示正确位置
        w = win.winfo_reqwidth()
        h = win.winfo_reqheight()
        px, py = self.winfo_rootx(), self.winfo_rooty()
        pw, ph = self.winfo_width(), self.winfo_height()
        win.geometry(f'+{px + max(0, (pw - w) // 2)}+'
                     f'{py + max(50, (ph - h) // 3)}')
        win.deiconify()
        self._fade_in(win)
        win.grab_set()
        win.focus_set()
        self.wait_window(win)
        return res['v']

