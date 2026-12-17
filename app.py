# -*- coding: utf-8 -*-
"""片库整理助手 GUI（tkinter）· v2.67
通用文件整理工具 · product/workflow 准则：
下划线式标签页 + 白色内容面板 + 发丝边框卡片 + 深青绿主色。"""
import os
import re
import subprocess
import sys
import queue
import threading
import traceback
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from tkinter.scrolledtext import ScrolledText
import tkinter.font as tkfont

from core import collate_zh
from core.errlog import write_crash
from ui.ui_records import RecordsPanelMixin
from ui.ui_dialogs import DialogMixin
from ui.ui_history import HistoryMixin
from ui.ui_motion import MotionMixin
from ui.ui_organize import OrganizeMixin
from ui.ui_dedup import DedupMixin
from ui.ui_settings import SettingsMixin
from core import history
from core import nameparse
from core import organize
from core import dedup
from core import winfolders
from core.config import load_config, load_issue, save_config, CONFIG_PATH, LOG_DIR, UNDO_DIR

from ui.ui_theme import T, FONT, PROGRESS_SPAN
from ui.ui_widgets import (box, fmt_size, fmt_dur, fmt_fps,
                        format_report_brief, chk, radio)
VERSION = 'v2.67'


def _enable_dpi_awareness():
    """Windows 缩放 125%/150% 下不让系统把界面位图拉伸（否则字发虚）"""
    if sys.platform != 'win32':
        return
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)   # 系统级 DPI 感知
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


class App(HistoryMixin, MotionMixin, DialogMixin, RecordsPanelMixin,
          OrganizeMixin, DedupMixin, SettingsMixin, tk.Tk):
    def __init__(self):
        _enable_dpi_awareness()
        super().__init__()
        self.title('片库整理助手 · 本地视频库整理与查重')
        try:
            self._dpi_scale = max(1.0, self.winfo_fpixels('1i') / 96.0)
        except Exception:
            self._dpi_scale = 1.0
        s = self._dpi_scale
        w, h = int(1160 * s), int(780 * s)
        try:
            # 高缩放下别让初始窗口大过屏幕
            sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
            w, h = min(w, int(sw * 0.94)), min(h, int(sh * 0.92))
            self.minsize(min(int(1000 * s), w), min(int(680 * s), h))
        except Exception:
            self.minsize(int(1000 * s), int(680 * s))
        self.geometry(f'{w}x{h}')
        self.configure(bg=T['bg'])
        self.q = queue.Queue()
        self.cfg = load_config()
        nameparse.apply_noise_config(self.cfg.get('noise_cn_override'),
                                     self.cfg.get('noise_en_override'))
        self.plan_items = []
        self.ded_rows = []
        self.ded_plan = None
        self._hint_seq = 0
        self._src_box = None
        self._last_cell = None
        self.busy_buttons = []
        self._selected_tab = 0
        # 原生拖拽：资源管理器里把文件夹直接拖进「来源文件夹」
        self._dnd_ok = False
        try:
            import tkinterdnd2
            tkinterdnd2.TkinterDnD.require(self)
            self._dnd_ok = True
        except Exception:
            self._dnd_ok = False
        self._setup_style()
        self._build_shell()
        self.APP_VERSION = VERSION
        self._build_organize()
        self._build_dedup()
        self._build_settings()
        self.select_tab(0)
        self.protocol('WM_DELETE_WINDOW', self.on_close)
        # 所有输入框统一右键菜单（剪切/复制/粘贴/全选）
        self.bind_all('<Button-3>', self._entry_right_menu, add='+')
        self.after(120, self.poll_queue)
        # 配置读坏时提示一次（已自动备份，不会覆盖原文件）；自检模式跳过
        issue = load_issue()
        if issue and '--selftest' not in sys.argv:
            self.after(600, lambda: self.toast(issue, 'warn'))

    # ================= 主题 =================


    def _setup_style(self):
        style = ttk.Style(self)
        sc = getattr(self, '_dpi_scale', 1.0)

        def px(n):
            return max(1, int(round(n * sc)))
        try:
            style.theme_use('clam')
        except Exception:
            pass
        style.configure('.', background=T['card'], foreground=T['text'],
                        font=(FONT, 9))
        style.configure('TFrame', background=T['card'])
        style.configure('Field.TFrame', background=T['field'])
        style.configure('Card.TFrame', background=T['card'])
        style.configure('TLabel', background=T['card'], foreground=T['text'])
        style.configure('Card.TLabel', background=T['card'], foreground=T['text'],
                        font=(FONT, 9))
        style.configure('Field.TLabel', background=T['card'], foreground=T['accent_dark'],
                        font=(FONT, 10, 'bold'))
        style.configure('Muted.TLabel', background=T['card'], foreground=T['muted'],
                        font=(FONT, 8))
        style.configure('Section.TLabel', background=T['card'],
                        foreground=T['accent_dark'], font=(FONT, 13, 'bold'))
        style.configure('SectionHint.TLabel', background=T['card'],
                        foreground=T['muted'], font=(FONT, 9))
        style.configure('Hint.TLabel', background=T['card'], foreground=T['muted'],
                        font=(FONT, 8))
        style.configure('TCheckbutton', background=T['card'], foreground=T['text'],
                        font=(FONT, 9), padding=(0, 2))
        style.map('TCheckbutton', background=[('active', T['card'])],
                  foreground=[('disabled', T['ink3'])])
        style.configure('Card.TLabelframe', background=T['card'],
                        bordercolor=T['border'], relief='solid', borderwidth=1)
        style.configure('Card.TLabelframe.Label', background=T['card'],
                        foreground=T['accent_dark'], font=(FONT, 10, 'bold'))
        style.configure('TButton', background=T['card'], foreground=T['text'],
                        bordercolor=T['border'], relief='solid', borderwidth=1,
                        padding=(14, 6), font=(FONT, 9), anchor='center')
        style.map('TButton', background=[('active', T['hover']), ('disabled', T['card'])],
                  foreground=[('disabled', '#B9BEC7')],
                  bordercolor=[('active', '#CBD0D7')])
        style.configure('Primary.TButton', background=T['accent'], foreground='#FFFFFF',
                        font=(FONT, 10, 'bold'), padding=(28, 10), borderwidth=0)
        style.map('Primary.TButton',
                  background=[('disabled', T['accent_off']), ('pressed', T['accent_dark']),
                              ('active', T['accent_dark'])],
                  foreground=[('disabled', '#FFFFFF')])
        style.configure('Danger.TButton', background=T['danger'], foreground='#FFFFFF',
                        font=(FONT, 10, 'bold'), padding=(28, 10), borderwidth=0)
        style.map('Danger.TButton',
                  background=[('disabled', T['danger_off']), ('pressed', T['danger_dark']),
                              ('active', T['danger_dark'])],
                  foreground=[('disabled', '#FFFFFF')])
        style.configure('Ghost.TButton', background=T['card'], foreground=T['muted'],
                        borderwidth=0, padding=(10, 5), font=(FONT, 9))
        style.map('Ghost.TButton',
                  background=[('active', T['hover']), ('disabled', T['card'])],
                  foreground=[('active', T['text']), ('disabled', '#C3C8D0')])
        style.configure('TEntry', fieldbackground=T['field'], foreground=T['text'],
                        bordercolor=T['border'], lightcolor=T['border'],
                        padding=(4, 3))
        style.map('TEntry', bordercolor=[('focus', T['accent'])],
                  lightcolor=[('focus', T['accent'])])
        style.configure('TCombobox', fieldbackground=T['field'], foreground=T['text'],
                        bordercolor=T['border'], padding=(4, 3))
        style.configure('TScrollbar', background=T['head'], troughcolor=T['card'],
                        bordercolor=T['card'], arrowcolor=T['muted'])
        style.configure('Treeview', background='#FFFFFF', fieldbackground='#FFFFFF',
                        foreground=T['text'], rowheight=px(28), borderwidth=0,
                        indent=px(14), font=(FONT, 9))
        style.configure('Treeview.Heading', background=T['head'], foreground='#111827',
                        font=(FONT, 9, 'bold'), relief='flat',
                        padding=(px(6), px(7)))
        style.map('Treeview.Heading', background=[('active', '#E2E8ED')])
        style.map('Treeview',
                  background=[('selected', T['sel'])],
                  foreground=[('selected', T['text'])])
        style.configure('Horizontal.TProgressbar', troughcolor=T['head'],
                        background=T['accent'], borderwidth=0, thickness=8)

    # ================= 外壳 =================

    def _scroll(self, page):
        """把页面改成可滚动面板：保证小窗口/高缩放下所有内容可达"""
        canvas = tk.Canvas(page, bg=T['card'], highlightthickness=0)
        vs = ttk.Scrollbar(page, orient='vertical', command=canvas.yview)
        canvas.configure(yscrollcommand=vs.set)
        vs.pack(side='right', fill='y')
        canvas.pack(side='left', fill='both', expand=True)
        inner = tk.Frame(canvas, bg=T['card'])
        win = canvas.create_window((0, 0), window=inner, anchor='nw')
        inner.bind('<Configure>', lambda e: canvas.configure(scrollregion=canvas.bbox('all')))

        def on_canvas_cfg(e):
            canvas.itemconfigure(win, width=e.width)
            # 内容不足一屏时把 inner 撑到视口高度，内部 expand 才生效
            if e.height > inner.winfo_reqheight():
                canvas.itemconfigure(win, height=e.height)

        canvas.bind('<Configure>', on_canvas_cfg)
        self._page_canvas = canvas
        return inner

    def _pane(self, parent):
        """可拖拽的垂直分区：板块之间一条可拖的分隔线"""
        pw = tk.PanedWindow(parent, orient='vertical', sashwidth=7,
                            sashrelief='flat', bg=T['border'], bd=0,
                            showhandle=False)
        pw.pack(fill='both', expand=True)
        return pw

    def _flex_page(self, page):
        """自适应页面：不用外层滚动条，内容按窗口高度分配，底部操作条始终可见"""
        self._page_canvas = None
        return page

    def _bind_wheel(self, widget, canvas):
        """鼠标滚轮滚动页面（跳过 Treeview/文本框等自带滚动的控件）"""
        if isinstance(widget, (ttk.Treeview, tk.Text, ttk.Combobox, ttk.Scrollbar,
                               tk.Listbox, tk.Entry)):
            return
        widget.bind('<MouseWheel>', lambda e: canvas.yview_scroll(
            int(-1 * (e.delta / 120)), 'units'))
        for child in widget.winfo_children():
            self._bind_wheel(child, canvas)

    def open_logs(self):
        try:
            os.makedirs(LOG_DIR, exist_ok=True)
            os.startfile(LOG_DIR)
        except Exception as e:
            self.toast(f'打开失败：{e}', 'error')

    def _build_shell(self):
        header = tk.Frame(self, bg=T['card'], height=44)
        header.pack(fill='x')
        header.pack_propagate(False)
        tk.Label(header, text='片库整理助手', bg=T['card'], fg=T['accent_dark'],
                 font=(FONT, 12, 'bold')).pack(side='left', padx=(16, 8))
        tk.Label(header, text=VERSION, bg=T['card'], fg=T['ink3'],
                 font=(FONT, 8)).pack(side='left')
        tk.Frame(self, bg=T['line'], height=1).pack(fill='x')

        self.tabbar = tk.Frame(self, bg=T['track'], height=34)
        self.tabbar.pack(fill='x', padx=16, pady=(4, 0))
        self.tabbar.pack_propagate(False)
        self.sheet = tk.Frame(self, bg=T['card'], highlightthickness=1,
                              highlightbackground=T['line'])
        self.sheet.pack(fill='both', expand=True, padx=16, pady=(0, 8))
        self.tab_defs = ['整理归类', '查重清理', '设置']
        self.pages = []
        self.tab_items = []
        for idx, label in enumerate(self.tab_defs):
            page = tk.Frame(self.sheet, bg=T['card'])
            self.pages.append(page)
            item = tk.Frame(self.tabbar, bg=T['track'])
            item.pack(side='left', padx=(0, 4))
            lbl = tk.Label(item, text=label, bg=T['track'], fg=T['muted'],
                           font=(FONT, 10), padx=20, pady=6, cursor='hand2')
            lbl.pack(side='left')
            lbl.bind('<Button-1>', lambda e, i=idx: self.select_tab(i))
            lbl.bind('<Enter>', lambda e, i=idx: self._tab_hover(i, True))
            lbl.bind('<Leave>', lambda e, i=idx: self._tab_hover(i, False))
            self.tab_items.append((item, lbl, None))
        # 所有页签共用一条下划线，切换时滑动过去
        self._tab_ul = tk.Frame(self.tabbar, bg=T['accent'], height=3)
        self._tab_ul_geom = None

        self.status_frame = tk.Frame(self, bg=T['card'], height=30)
        tk.Frame(self, bg=T['line'], height=1).pack(side='bottom', fill='x')
        self.status_frame.pack(side='bottom', fill='x')
        self.status_frame.pack_propagate(False)
        self._status_dot = tk.Label(self.status_frame, text='●', bg=T['card'],
                                    fg=T['accent'], font=(FONT, 8))
        self._status_dot.pack(side='left', padx=(16, 4))
        self.status_lbl = tk.Label(self.status_frame, text='就绪', bg=T['card'],
                                   fg=T['muted'], font=(FONT, 8))
        self.status_lbl.pack(side='left')
        # 右下角轻提示：几秒自动消失，无需点击（替代大部分 messagebox）
        self._toast_lbl = tk.Label(self.status_frame, text='', bg=T['card'],
                                   fg=T['muted'], font=(FONT, 9), anchor='e')
        self._toast_lbl.pack(side='right', padx=16)
        self._toast_seq = 0

    def status_hint(self, msg, kind='info', hold=5000):
        """左下角「就绪」位置显示临时信息，几秒后恢复就绪"""
        lbl = getattr(self, 'status_lbl', None)
        if lbl is None:
            return
        color = {'error': T['danger'], 'warn': '#B45309',
                 'ok': T['accent'], 'info': T['muted']}.get(kind, T['muted'])
        lbl.config(text=msg, fg=color)
        self._status_seq = getattr(self, '_status_seq', 0) + 1
        seq = self._status_seq

        def clear():
            if seq == self._status_seq and lbl.winfo_exists():
                lbl.config(text='就绪', fg=T['muted'])

        self.after(hold, clear)

    def toast(self, msg, kind='info'):
        """右下角轻提示：出现后渐变淡出，不打断操作。"""
        lbl = getattr(self, '_toast_lbl', None)
        if lbl is None:
            return
        color = {'error': T['danger'], 'warn': '#B45309', 'ok': T['accent']}.get(kind, T['muted'])
        self._fade_label(lbl, msg, color)

    def select_tab(self, idx):
        # 面板是整理页的临时浮层，切走就收掉，别跟着到查重页
        self._close_undo_panel()
        try:
            self._close_log_panel()       # 执行日志也是整理页的浮层，切页就收
        except Exception:
            pass
        self._selected_tab = idx
        if idx == 2 and hasattr(self, '_refresh_data_info'):
            self._refresh_data_info()
        for i, page in enumerate(self.pages):
            if i == idx:
                page.pack(fill='both', expand=True)
            else:
                page.pack_forget()
        for i, (item, lbl, _ul) in enumerate(self.tab_items):
            sel = i == idx
            lbl.config(bg=T['track'],
                       fg=T['accent_dark'] if sel else T['muted'],
                       font=(FONT, 10, 'bold') if sel else (FONT, 10))
            item.config(bg=T['track'])
        self.after_idle(self._slide_tab_ul, idx)

    def _tab_hover(self, idx, entering):
        if self._selected_tab == idx:
            return
        _, lbl, _ = self.tab_items[idx]
        lbl.config(fg=T['text'] if entering else T['muted'])

    # ================= 后台任务调度 =================

    def run_worker(self, fn, on_done):
        def wrap():
            try:
                res = fn()
                self.q.put(('done', res, on_done))
            except Exception:
                err = traceback.format_exc()
                write_crash(err, '后台任务')
                self.q.put(('error', err, None))
        threading.Thread(target=wrap, daemon=True).start()

    def poll_queue(self):
        # 进度事件可能一秒钟涌进来几百条（两千个文件逐个报），
        # 一条条画会让界面看起来「一下跳到底」；这里每个 120ms 周期只画最新那条。
        latest = {'p': None}

        def flush_progress():
            if latest['p'] is not None:
                payload, latest['p'] = latest['p'], None
                self.on_progress(payload)

        try:
            while True:
                kind, payload, cb = self.q.get_nowait()
                if kind == 'progress':
                    latest['p'] = payload
                    continue
                flush_progress()
                if kind == 'done':
                    self.set_busy(False)
                    if cb:
                        try:
                            cb(payload)
                        except Exception:
                            err = traceback.format_exc()
                            traceback.print_exc()
                            write_crash(err, '任务回调')
                            self.show_error(err)
                elif kind == 'error':
                    self.set_busy(False)
                    try:
                        self._hide_exec_ui()
                    except Exception:
                        pass
                    self.show_error(str(payload))
        except queue.Empty:
            pass
        except Exception:
            err = traceback.format_exc()
            traceback.print_exc()
            write_crash(err, '事件轮询')
            self.show_error(err)
        finally:
            flush_progress()
            # 无论回调是否出错都要继续轮询，否则界面会像“卡死”一样没反应
            self.after(120, self.poll_queue)

    def show_error(self, text):
        """后台任务出错必须让人看见，不能静默"""
        self.status_lbl.config(text='出错了', fg=T['danger'])
        messagebox.showerror('出错', f'本次操作失败：\n\n{text[-800:]}')

    def set_busy(self, busy, text=''):
        self.status_lbl.config(text=text or '就绪',
                               fg=T['accent_dark'] if busy else T['muted'])
        try:
            self._status_dot.config(fg=T['accent'] if busy else T['line'])
        except Exception:
            pass
        for b in self.busy_buttons:
            try:
                b.state(['disabled'] if busy else ['!disabled'])
            except Exception:
                pass

    def on_progress(self, p):
        stage = p.get('stage', '')
        done, total = p.get('done', 0), p.get('total', 0)
        if isinstance(done, float) and done.is_integer():
            done = int(done)
        text = (p.get('detail') or p.get('text')
                or (f'{stage}：{done}/{total}' if total else stage))
        # 查重：按各阶段权重换成 0-1 的总进度，只增不减
        span = PROGRESS_SPAN.get(stage)
        frac = p.get('frac')
        if frac is None and span and total:
            frac = span[0] + (span[1] - span[0]) * min(1.0, done / total)
            if getattr(self, '_ded_frac', None) is not None:
                frac = max(frac, self._ded_frac)
            self._ded_frac = frac
        pct = '' if frac is None else f' · {int(frac * 100)}%'
        # 已经点了停止：别让后续进度把「正在停止」顶掉
        ded_stop = getattr(self, '_ded_stop', None)
        stopping = ((stage == '执行整理'
                     and getattr(self, '_exec_stop', None) is not None
                     and self._exec_stop.is_set())
                    or (ded_stop is not None and ded_stop.is_set()))
        if stopping:
            self.status_lbl.config(text='正在停止，当前文件处理完就结束…', fg=T['danger'])
        else:
            self.status_lbl.config(text=text + pct, fg=T['accent_dark'])
        # 执行整理时左侧计数跟着走，不要一直停在 0/N
        if stage == '执行整理':
            try:
                self.org_count.config(text=text.split(' · ')[0])
            except Exception:
                pass
        for name in ('prog_bar', 'org_prog', 'exec_prog'):
            bar = getattr(self, name, None)
            if bar is None:
                continue
            try:
                if frac is not None:
                    bar.config(maximum=1000, value=int(frac * 1000))
                elif total:
                    bar.config(maximum=total, value=done)
                else:
                    bar.config(maximum=1, value=0)
            except Exception:
                pass
        lbl = getattr(self, 'prog_lbl', None)
        if lbl is not None:
            try:
                lbl.config(text=text + pct)
            except Exception:
                pass

    def post_progress(self, stage, done, total, detail=''):
        self.q.put(('progress', {'stage': stage, 'done': done, 'total': total,
                                 'detail': detail}, None))

    # ================= 整理归类页 =================


































    def _copy_rows(self, tree, status_lbl):
        """Ctrl+C：把选中行的所有列复制到剪贴板（Tab 分隔，可粘进 Excel）"""
        iids = tree.selection()
        if not iids:
            return
        rows = []
        for iid in iids:
            vals = tree.set(iid)
            rows.append('\t'.join(str(v) for v in vals.values()))
        self.clipboard_clear()
        self.clipboard_append('\n'.join(rows))
        try:
            self.update_idletasks()
        except Exception:
            pass
        status_lbl.config(text=f'已复制 {len(rows)} 行到剪贴板')









    def _close_mini_menu(self):
        win = getattr(self, '_mini_menu_win', None)
        self._mini_menu_win = None
        if win is not None:
            try:
                win.grab_release()
            except Exception:
                pass
            try:
                win.destroy()
            except Exception:
                pass


    def _mini_menu(self, x_root, y_root, items):
        """右键小菜单（复制用）：白卡 + 1px 描边，跟改名面板同一套样式。
        用 grab 而不是抢焦点，免得旁边的只读文本框因为失焦被收掉。"""
        self._close_mini_menu()
        win = tk.Toplevel(self)
        win.withdraw()
        win.wm_overrideredirect(True)
        win.configure(bg='#D2DCE0')
        card = tk.Frame(win, bg='#FFFFFF')
        card.pack(fill='both', expand=True, padx=1, pady=1)

        def pick(cb):
            self._close_mini_menu()
            try:
                cb()
            except Exception:
                pass

        for label, cb in items:
            r = tk.Label(card, text=label, bg='#FFFFFF', fg=T['text'],
                         font=(FONT, 9), anchor='w', padx=18, pady=6,
                         cursor='hand2')
            r.pack(fill='x')
            r.bind('<Enter>', lambda e, w=r: w.config(bg=T['hover']))
            r.bind('<Leave>', lambda e, w=r: w.config(bg='#FFFFFF'))
            r.bind('<Button-1>', lambda e, f=cb: pick(f))
        win.update_idletasks()
        w, h = win.winfo_reqwidth(), win.winfo_reqheight()
        x = min(x_root, win.winfo_screenwidth() - w - 16)
        y = min(y_root, win.winfo_screenheight() - h - 56)
        win.geometry(f'+{max(0, x)}+{max(0, y)}')
        win.deiconify()
        win.lift()
        win.bind('<Button-1>', lambda e: self._close_mini_menu())
        win.bind('<Escape>', lambda e: self._close_mini_menu())
        try:
            win.grab_set()
        except Exception:
            pass
        self._mini_menu_win = win

    def _entry_right_menu(self, event):
        """输入框右键：能改的给剪切/复制/粘贴/全选，只读的只给复制/全选"""
        w = event.widget
        try:
            cls = w.winfo_class()
        except Exception:
            return
        if cls not in ('Entry', 'TEntry'):
            return
        try:
            st = ' '.join(w.state())
        except Exception:
            st = ''
        readonly = ('readonly' in st) or ('disabled' in st)
        try:
            sel = w.selection_get()
        except Exception:
            sel = ''

        def do_copy():
            self._copy_text(sel or w.get())

        def do_cut():
            if not sel:
                return
            self._copy_text(sel)
            try:
                w.delete('sel.first', 'sel.last')
            except Exception:
                pass

        def do_paste():
            # 先让系统剪贴板同步进来，再按多种格式直读（Windows 上默认格式就能读中文）；
            # 都读不到时才交给控件自己的粘贴绑定，和 Ctrl+V 同一条路径
            try:
                self.update_idletasks()
            except Exception:
                pass
            txt = None
            for fmt in ('STRING', 'UTF8_STRING'):
                try:
                    txt = self.clipboard_get(type=fmt)
                    break
                except Exception:
                    continue
            if txt is None:
                try:
                    txt = self.clipboard_get()
                except Exception:
                    txt = None
            if txt is None:
                try:
                    w.focus_set()
                    w.event_generate('<<Paste>>')
                except Exception:
                    pass
                return
            try:
                if w.selection_present():
                    w.delete('sel.first', 'sel.last')
            except Exception:
                pass
            try:
                w.insert('insert', txt)
                w.focus_set()
            except Exception:
                pass

        def do_all():
            try:
                w.selection_range(0, 'end')
                w.icursor('end')
                w.focus_set()
            except Exception:
                pass

        items = []
        if not readonly:
            items.append(('剪切', do_cut))
        items.append(('复制', do_copy))
        if not readonly:
            items.append(('粘贴', do_paste))
        items.append(('全选', do_all))
        self._mini_menu(event.x_root, event.y_root, items)
        return 'break'

    def _text_menu(self, widget, event):
        """报告/日志这类文本框的右键：有选中就复制选中，否则复制全部"""
        try:
            sel = widget.get('sel.first', 'sel.last')
        except Exception:
            sel = ''
        whole = widget.get('1.0', 'end-1c')
        tip = '复制' if sel else '复制全部'
        self._mini_menu(event.x_root, event.y_root,
                        [(tip, lambda: self._copy_text(sel or whole))])
        return 'break'





























    def _tip(self, widget, text):
        """悬停提示：停 0.6 秒浮出一行浅色说明，移开即消失"""
        st = {'win': None, 'after': None}

        def close(_=None):
            if st['after']:
                try:
                    self.after_cancel(st['after'])
                except Exception:
                    pass
                st['after'] = None
            if st['win'] is not None:
                try:
                    st['win'].destroy()
                except Exception:
                    pass
                st['win'] = None

        def show():
            st['after'] = None
            if st['win'] is not None or not widget.winfo_exists():
                return
            win = tk.Toplevel(self)
            win.wm_overrideredirect(True)
            win.attributes('-topmost', True)
            tk.Label(win, text=text, bg='#FFFBEA', fg=T['text'],
                     font=(FONT, 9), padx=9, pady=5, wraplength=300,
                     justify='left', highlightthickness=1,
                     highlightbackground='#E3D7AE').pack()
            win.wm_geometry(
                f'+{widget.winfo_rootx() + 8}+'
                f'{widget.winfo_rooty() + widget.winfo_height() + 4}')
            st['win'] = win

        def enter(_=None):
            close()
            st['after'] = self.after(600, show)

        widget.bind('<Enter>', enter, add='+')
        widget.bind('<Leave>', close, add='+')
        widget.bind('<Button-1>', close, add='+')
        return widget

    # ================= 查重清理页 =================





























    def on_close(self):
        try:
            self.cfg['last_sources'] = list(self.src_list.get(0, 'end'))
            self.cfg['last_target_root'] = self.target_var.get().strip()
            self.cfg['last_scope'] = self.scope_var.get().strip()
            save_config(self.cfg)
        finally:
            self.destroy()


def main():
    if '--selftest' in sys.argv:
        app = App()
        print('DND', 'on' if getattr(app, '_dnd_ok', False) else 'off')
        app.after(1500, app.destroy)
        app.mainloop()
        print('SELFTEST OK')
        return
    App().mainloop()


if __name__ == '__main__':
    main()
