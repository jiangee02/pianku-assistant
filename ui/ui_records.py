# -*- coding: utf-8 -*-
"""整理记录面板：从 app.py 抽出来的独立 UI 模块。
只依赖 ui_theme 的颜色/字体和 organize 的清单读写，回调都走 self。"""
import os
import time
import tkinter as tk
from tkinter import ttk

from core import organize
from .ui_theme import T, FONT


class RecordsPanelMixin:
    def do_undo(self):
        # 再点一次按钮就收起，而不是重新弹一个
        if getattr(self, '_undo_panel', None) is not None:
            self._close_undo_panel()
        else:
            self._open_undo_panel()

    # ---------- 整理记录面板 ----------

    def _close_undo_panel(self):
        w = getattr(self, '_undo_panel', None)
        self._undo_panel = None
        self._undo_recs = None
        if w is not None:
            try:
                w.destroy()
            except Exception:
                pass

    def _undo_kind(self, rec):
        """'整理' 还是 '回退'：回退记录是回退本身写下的反向清单"""
        return '回退' if (rec.get('tag') or '') in ('撤销', '回退') else '整理'

    def _open_undo_panel(self):
        self._close_undo_panel()
        recs = organize.list_manifests(40)
        if not recs:
            self.toast('还没有整理记录', 'info')
            return
        win = tk.Toplevel(self)
        win.withdraw()
        win.wm_overrideredirect(True)
        win.configure(bg='#D5DEE2')
        self._undo_panel = win
        self._undo_recs = recs
        card = tk.Frame(win, bg='#FFFFFF')
        card.pack(fill='both', expand=True, padx=1, pady=1)
        self._undo_card = card
        self._render_undo_list()
        self._place_undo_panel()
        win.deiconify()
        win.lift()
        win.focus_set()
        try:
            self._rise_window(win, win.winfo_rooty())
        except Exception:
            pass
        win.bind('<Escape>', lambda e: self._close_undo_panel())
        # 不用模态 grab：否则点主窗口的关闭按钮会被面板吞掉，软件关不了。
        # 焦点离开面板就自动收起；但焦点落到「历史整理记录」按钮时是用户
        # 再点一次开关，必须留给 do_undo 的 toggle 处理，否则关掉后立刻重弹。
        def _on_focus_out(_e=None):
            self.after_idle(lambda: self._maybe_close_undo_panel(win))

        win.bind('<FocusOut>', _on_focus_out)

    def _maybe_close_undo_panel(self, win):
        cur = getattr(self, '_undo_panel', None)
        if cur is None or cur is not win:
            return
        try:
            focus = self.focus_get()
        except Exception:
            focus = None
        btn = getattr(self, 'btn_undo', None)
        if focus is not None and btn is not None and (
                focus is btn or str(focus).startswith(str(btn) + '.')):
            return
        self._close_undo_panel()

    def _place_undo_panel(self):
        """面板钉在按钮下方：优先向下弹，下方空间不够才向上"""
        win = getattr(self, '_undo_panel', None)
        card = getattr(self, '_undo_card', None)
        if win is None or card is None:
            return
        try:
            win.update_idletasks()
            w = 260
            by = self.btn_undo.winfo_rooty()
            bx = self.btn_undo.winfo_rootx()
            bh = self.btn_undo.winfo_height()
            need = card.winfo_reqheight()
            # 按钮已在清单标题栏，面板改为向下弹；下方空间不够才向上
            below = win.winfo_screenheight() - (by + bh)
            if below >= need + 12:
                h = min(need, 320)
                y = by + bh + 8
            else:
                h = min(need, 320, max(160, by - 32))
                y = by - h - 8
            # 右边缘对齐按钮右边缘，向左展开；贴到屏幕左边界就收住
            x = bx + self.btn_undo.winfo_width() - w
            x = max(8, min(x, win.winfo_screenwidth() - w - 8))
            win.geometry(f'{w}x{h}+{x}+{max(0, y)}')
        except Exception:
            pass

    def _undo_clear_card(self):
        card = getattr(self, '_undo_card', None)
        if card is None:
            return None
        for c in card.winfo_children():
            c.destroy()
        return card

    def _undo_head(self, card, title, on_back=None):
        head = tk.Frame(card, bg='#FFFFFF')
        head.pack(fill='x', padx=14, pady=(10, 8))
        if on_back:
            b = tk.Label(head, text='‹', bg='#FFFFFF', fg=T['accent_dark'],
                         font=(FONT, 12), cursor='hand2')
            b.pack(side='left', padx=(0, 6))
            b.bind('<Button-1>', lambda e: on_back())
        tk.Label(head, text=title, bg='#FFFFFF', fg=T['text'],
                 font=(FONT, 10, 'bold')).pack(side='left')
        x = tk.Label(head, text='✕', bg='#FFFFFF', fg=T['muted'],
                     font=(FONT, 10), cursor='hand2')
        x.pack(side='right')
        x.bind('<Button-1>', lambda e: self._close_undo_panel())
        tk.Frame(card, bg='#EDF1F3', height=1).pack(fill='x')

    def _wheel_all(self, widget, canvas):
        """弹层里滚轮一律滚内层列表，别漏到后面的页面上"""
        def on_wheel(e):
            canvas.yview_scroll(-1 if e.delta > 0 else 1, 'units')
            return 'break'
        stack = [widget]
        while stack:
            w = stack.pop()
            w.bind('<MouseWheel>', on_wheel)
            stack.extend(w.winfo_children())

    def _render_undo_list(self):
        card = self._undo_clear_card()
        if card is None:
            return
        recs = self._undo_recs or []
        n_org = sum(1 for r in recs if self._undo_kind(r) == '整理')
        head = tk.Frame(card, bg='#FFFFFF')
        head.pack(fill='x', padx=14, pady=(10, 8))
        tk.Label(head, text='历史整理记录', bg='#FFFFFF', fg=T['text'],
                 font=(FONT, 11, 'bold')).pack(side='left')
        tk.Label(head, text=f'{n_org} 次整理 · {len(recs) - n_org} 次回退',
                 bg='#FFFFFF', fg=T['muted'], font=(FONT, 8)).pack(
            side='left', padx=(8, 0))
        x = tk.Label(head, text='✕', bg='#FFFFFF', fg=T['muted'],
                     font=(FONT, 10), cursor='hand2')
        x.pack(side='right')
        x.bind('<Button-1>', lambda e: self._close_undo_panel())
        tk.Frame(card, bg='#EDF1F3', height=1).pack(fill='x')

        wrap = tk.Frame(card, bg='#FFFFFF')
        wrap.pack(fill='both', expand=True)
        canvas = tk.Canvas(wrap, bg='#FFFFFF', highlightthickness=0)
        inner = tk.Frame(canvas, bg='#FFFFFF')
        canvas.create_window((0, 0), window=inner, anchor='nw')
        # 最近的在最上面，越往下越旧
        for idx in range(len(recs)):
            self._undo_row(inner, idx)
        # 逐行淡入（只改背景色，不碰无边框窗口的 alpha）
        try:
            rows = [w for w in inner.winfo_children() if isinstance(w, tk.Frame)]
            for i, row in enumerate(rows[:12]):
                self._reveal_row(row, i * 18)
        except Exception:
            pass
        # 条数少就只占内容那么高；多了才给滚动条，不硬撑一个空框
        inner.update_idletasks()
        need = inner.winfo_reqheight()
        h = min(240, max(44, need))
        canvas.configure(height=h)
        sb = ttk.Scrollbar(wrap, orient='vertical', command=canvas.yview)
        if need > h:
            sb.pack(side='right', fill='y')
            canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side='left', fill='both', expand=True)
        if need > h:
            canvas.configure(scrollregion=(0, 0, canvas.winfo_width(), need))
            sb.set(*canvas.yview())
        inner.bind('<Configure>',
                   lambda e: canvas.configure(scrollregion=canvas.bbox('all')))
        self._wheel_all(card, canvas)
        self.after(20, self._place_undo_panel)

    def _undo_row(self, parent, idx):
        r = self._undo_recs[idx]
        t = r.get('time') or ''
        when = f'{t[5:10]} {t[11:16]}'.strip() or '--'
        kind = self._undo_kind(r)
        reverted = bool(r.get('reverted'))
        main_fg = T['muted'] if reverted else T['text']
        sub_fg = T['muted']
        if reverted:
            kind = '已回退'
            tint = ('#EEF1F3', T['muted'])
        else:
            tint = (('#E8F2F0', T['accent_dark']) if kind == '整理'
                    else ('#FBEFDF', '#A35B12'))
        row = tk.Frame(parent, bg='#FFFFFF')
        row.pack(fill='x')
        body = tk.Frame(row, bg='#FFFFFF')
        body.pack(fill='x', padx=14, pady=9)
        tk.Label(body, text=when, bg='#FFFFFF', fg=main_fg,
                 font=(FONT, 9, 'bold')).pack(side='left')
        badge = tk.Label(body, text=kind, bg=tint[0], fg=tint[1],
                         font=(FONT, 8, 'bold'), padx=6, pady=1)
        badge.pack(side='left', padx=(10, 8))
        summary = f"{r.get('n') or 0} 项"
        tk.Label(body, text=summary, bg='#FFFFFF', fg=sub_fg,
                 font=(FONT, 9)).pack(side='left')
        right = tk.Label(body, text='›', bg='#FFFFFF', fg=T['muted'],
                         font=(FONT, 11))
        right.pack(side='right')

        ws = [row, body] + list(body.winfo_children())
        base = {w: w.cget('bg') for w in ws}

        def enter(_=None):
            for w in ws:
                try:
                    w.config(bg=T['hover'])
                except Exception:
                    pass

        def leave(_=None):
            for w, c in base.items():
                try:
                    w.config(bg=c)
                except Exception:
                    pass

        for w in ws:
            w.bind('<Enter>', enter)
            w.bind('<Leave>', leave)
            if not reverted:
                w.configure(cursor='hand2')
                w.bind('<Button-1>', lambda e, i=idx: self._show_undo_detail(i))
        tk.Frame(parent, bg='#F1F4F6', height=1).pack(fill='x', padx=14)

    def _fit_text(self, s, n=34):
        """面板窄：太长的路径掐中间，留头留尾（尾是文件名）"""
        s = s or ''
        if len(s) <= n:
            return s
        return s[:8] + '…' + s[-(n - 9):]

    def _short_path(self, path):
        """只留最后两级：目标夹\\文件名"""
        p = (path or '').rstrip('\\/')
        parts = p.replace('/', '\\').split('\\')
        return '\\'.join(parts[-2:]) if len(parts) >= 2 else p

    def _show_undo_detail(self, idx):
        recs = self._undo_recs or []
        if not (0 <= idx < len(recs)):
            return
        r = recs[idx]
        if r.get('reverted'):
            return
        is_undo = self._undo_kind(r) == '回退'
        targets = [r] if is_undo else [x for x in recs[:idx + 1]
                                       if not x.get('reverted')]
        if not targets:
            return
        card = self._undo_clear_card()
        if card is None:
            return
        # 先把要动的文件都读出来：份数、涉及的文件夹都从这里数，免得重复计
        moves = []
        for item in targets:
            mf = organize.load_manifest(item['path']) or {}
            moves.extend(mf.get('moves') or [])
        n_files = len(moves)
        dirs = []
        for mv in moves:
            d = os.path.basename(os.path.dirname((mv.get('dst') or '').rstrip('\\/')))
            if d and d not in dirs:
                dirs.append(d)

        t = r.get('time') or ''
        self._undo_head(card, ('回退 · ' if is_undo else '整理 · ') + t[5:16],
                        on_back=self._render_undo_list)

        body = tk.Frame(card, bg='#FFFFFF')
        body.pack(fill='both', expand=True, padx=14, pady=(10, 0))
        if is_undo:
            head_line = f'取消回退 · 把 {n_files} 个文件搬回目标文件夹'
            sub_line = ''
        else:
            times = [x.get('time') for x in targets if x.get('time')]
            span = ''
            if times:
                lo, hi = min(times)[5:16], max(times)[5:16]
                span = f'{lo} → {hi}' if lo != hi else lo
            head_line = f'回退 {len(targets)} 次整理 · {n_files} 个文件'
            sub_line = ' · '.join(x for x in (span, f'{len(dirs)} 个文件夹' if dirs else '') if x)
        tk.Label(body, text=head_line, bg='#FFFFFF', fg=T['text'],
                 font=(FONT, 10, 'bold'), anchor='w').pack(fill='x')
        if sub_line:
            tk.Label(body, text=sub_line, bg='#FFFFFF', fg=T['muted'],
                     font=(FONT, 8), anchor='w').pack(fill='x', pady=(3, 0))

        wrap = tk.Frame(body, bg='#FFFFFF')
        wrap.pack(fill='both', expand=True, pady=(8, 0))
        list_h = max(44, min(232, n_files * 18 + 6))
        canvas = tk.Canvas(wrap, bg='#FFFFFF', highlightthickness=0,
                           height=list_h)
        sb = ttk.Scrollbar(wrap, orient='vertical', command=canvas.yview)
        if list_h >= 232:
            sb.pack(side='right', fill='y')
            canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side='left', fill='both', expand=True)
        inner = tk.Frame(canvas, bg='#FFFFFF')
        canvas.create_window((0, 0), window=inner, anchor='nw')
        inner.bind('<Configure>',
                   lambda e: canvas.configure(scrollregion=canvas.bbox('all')))

        for n, mv in enumerate(moves, 1):
            line = tk.Frame(inner, bg='#FFFFFF')
            line.pack(fill='x', pady=1)
            tk.Label(line, text=f'{n:02d}', bg='#FFFFFF', fg='#C3C8D0',
                     font=(FONT, 8), width=3, anchor='w').pack(side='left')
            tk.Label(line, text=self._fit_text(self._short_path(mv.get('dst'))),
                     bg='#FFFFFF', fg=T['text'], font=(FONT, 8),
                     anchor='w').pack(side='left')
        if not moves:
            tk.Label(inner, text='这条记录里没有文件', bg='#FFFFFF',
                     fg=T['muted'], font=(FONT, 8), anchor='w').pack(fill='x')
        if list_h >= 232:
            inner.update_idletasks()
            canvas.configure(scrollregion=(0, 0, canvas.winfo_width(),
                                           inner.winfo_reqheight()))
            sb.set(*canvas.yview())

        tk.Frame(card, bg='#EDF1F3', height=1).pack(fill='x')
        foot = tk.Frame(card, bg='#FFFFFF')
        foot.pack(fill='x', padx=14, pady=10)
        btn = tk.Label(foot, text='取消回退' if is_undo else '回退到此',
                       bg=T['accent'], fg='#FFFFFF', font=(FONT, 9, 'bold'),
                       padx=16, pady=6, cursor='hand2')
        btn.pack(side='right')
        btn.bind('<Enter>', lambda e: btn.config(bg=T['accent_dark']))
        btn.bind('<Leave>', lambda e: btn.config(bg=T['accent']))
        btn.bind('<Button-1>',
                 lambda e, ts=targets, u=is_undo: self._ask_rollback(ts, u))
        cancel = tk.Label(foot, text='取消', bg='#FFFFFF', fg=T['muted'],
                          font=(FONT, 9), padx=10, pady=6, cursor='hand2')
        cancel.pack(side='right', padx=(0, 6))
        cancel.bind('<Button-1>', lambda e: self._render_undo_list())
        self._wheel_all(card, canvas)
        self.after(20, self._place_undo_panel)

    def _fit_undo_height(self):
        self._place_undo_panel()

    def _ask_rollback(self, targets, is_undo=False):
        n_files = sum(t.get('n') or 0 for t in targets)
        paths = [t['path'] for t in targets]
        if is_undo:
            lines = [f'把 {n_files} 个文件搬回目标文件夹。']
            title = ok = '取消回退'
        else:
            times = [t.get('time') for t in targets if t.get('time')]
            span = ''
            if times:
                lo, hi = min(times)[5:16], max(times)[5:16]
                span = f'{lo} → {hi}' if lo != hi else str(lo)
            lines = [f'回退 {len(targets)} 次整理{span}，共 {n_files} 个文件。',
                     '文件搬回原位置，整理时新建的空文件夹会一并删掉。']
            title, ok = '确认回退', '回退到此'
        self._close_undo_panel()
        if not self._confirm_sheet(title, lines, ok, head=False):
            return
        self.set_busy(True, '正在回退…')
        self.run_worker(lambda: organize.undo_many(paths), self.after_undo)

