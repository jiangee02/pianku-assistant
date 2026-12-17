# -*- coding: utf-8 -*-
"""整理归类页：来源/目标配置、预览清单、改名与执行。从 app.py 拆出的独立模块。"""
import os
import re
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, filedialog, simpledialog
from tkinter.scrolledtext import ScrolledText

from core import collate_zh
from core import organize
from core import nameparse
from core.nameparse import normalize_key
from core import winfolders
from core.config import save_config
from .ui_theme import T, FONT

from .ui_widgets import radio, format_report_brief, open_in_explorer


class OrganizeMixin:
    def _build_organize(self):
        f = self._flex_page(self.pages[0])
        panes = self._pane(f)
        self._org_panes = panes
        step1 = ttk.Labelframe(panes, text=' ① 选择来源与目标 ', style='Card.TLabelframe')
        panes.add(step1, minsize=176, stretch='never')
        inner = ttk.Frame(step1, style='Card.TFrame')
        inner.pack(fill='both', expand=True, padx=12, pady=(6, 8))

        lf = ttk.Frame(inner, style='Card.TFrame')
        lf.pack(side='left', fill='both', expand=True)
        ttk.Label(lf, text='来源文件夹', style='Field.TLabel').pack(anchor='w')
        mid = ttk.Frame(lf, style='Card.TFrame')
        mid.pack(fill='both', expand=True, pady=(6, 0))
        self.src_list = tk.Listbox(mid, height=3, exportselection=False,
                                   bg='#FFFFFF', fg=T['text'], relief='flat',
                                   highlightthickness=1,
                                   highlightbackground=T['border'],
                                   highlightcolor=T['accent'],
                                   selectbackground=T['sel'],
                                   selectforeground=T['text'],
                                   font=(FONT, 9))
        self.src_list.pack(side='left', fill='both', expand=True)
        sb = ttk.Scrollbar(mid, command=self.src_list.yview)
        sb.pack(side='left', fill='y')
        self.src_list.config(yscrollcommand=sb.set)
        bf = ttk.Frame(lf, style='Card.TFrame')
        bf.pack(anchor='w', pady=(8, 0))
        ttk.Button(bf, text='＋ 添加来源', command=self.add_source).pack(side='left')
        ttk.Button(bf, text='－ 移除选中', command=self.remove_source).pack(side='left', padx=(8, 0))
        self._enable_src_dnd(mid)

        rf = ttk.Frame(inner, style='Card.TFrame')
        rf.pack(side='left', fill='both', expand=True, padx=(30, 0))
        ttk.Label(rf, text='目标库', style='Field.TLabel').pack(anchor='w')
        rowt = ttk.Frame(rf, style='Card.TFrame')
        rowt.pack(fill='x', pady=(6, 0))
        self.target_var = tk.StringVar(value=self.cfg.get('last_target_root', ''))
        ttk.Entry(rowt, textvariable=self.target_var).pack(side='left', fill='x', expand=True)
        ttk.Button(rowt, text='浏览…', command=self.browse_target).pack(side='left', padx=(8, 0))

        ttk.Label(rf, text='归属方式', style='Field.TLabel').pack(anchor='w', pady=(12, 2))
        self.mode_var = tk.StringVar(value='drama')
        mr = ttk.Frame(rf, style='Card.TFrame')
        mr.pack(fill='x')
        radio(mr, '按剧名聚类', self.mode_var, 'drama').pack(side='left')
        radio(mr, '按文件类型', self.mode_var, 'type').pack(side='left', padx=(14, 0))
        radio(mr, '按关键词规则', self.mode_var, 'keyword').pack(side='left', padx=(14, 0))
        self.btn_scan = ttk.Button(mr, text='生成预览', command=self.do_scan,
                                   style='Primary.TButton')
        self.btn_scan.pack(side='right')
        self.busy_buttons.append(self.btn_scan)

        step2 = ttk.Labelframe(panes, text=' ② 预览清单 ', style='Card.TLabelframe')
        panes.add(step2, minsize=150, stretch='always')
        head = ttk.Frame(step2, style='Card.TFrame')
        head.pack(fill='x', padx=12, pady=(6, 4))
        self.org_count = tk.Label(head, text='共 0 项', bg=T['chip_bg'], fg=T['chip_fg'],
                                  font=(FONT, 9, 'bold'), padx=10, pady=2)
        self.org_count.pack(side='left')
        self.org_pick = tk.Label(head, text='已选择 0 项', bg=T['card'],
                                 fg=T['text'], font=(FONT, 9, 'bold'), anchor='w')
        self.org_pick.pack(side='left', padx=(12, 0))
        self.btn_undo = ttk.Button(head, text='历史整理记录', command=self.do_undo,
                                   style='Ghost.TButton')
        self.btn_undo.pack(side='left', padx=(10, 0))
        self.org_hint = tk.Label(head, text='', bg=T['card'], fg=T['muted'],
                                 font=(FONT, 9), anchor='e')
        self.org_hint.pack(side='right', padx=(10, 0))
        self._org_empty = None
        # 筛选：清单长了以后靠它按剧名/路径找那一行
        self.org_filter_var = tk.StringVar()
        self.org_filter = tk.Entry(head, textvariable=self.org_filter_var,
                                   font=(FONT, 9), relief='flat', bd=0, width=18,
                                   bg='#F7F9F9', fg=T['text'], insertbackground=T['text'],
                                   highlightthickness=1,
                                   highlightbackground='#D8E0E4',
                                   highlightcolor=T['accent'])
        self.org_filter.pack(side='right', ipady=3, ipadx=4)
        self.org_filter.bind('<KeyRelease>', self._apply_org_filter)
        self.org_filter.bind('<Escape>', lambda e: (self.org_filter_var.set(''),
                                                    self._apply_org_filter()))
        tk.Label(head, text='筛选', bg=T['card'], fg=T['muted'],
                 font=(FONT, 9)).pack(side='right', padx=(0, 6))
        self.org_prog = ttk.Progressbar(head, maximum=1, value=0, length=170)
        # 执行整理时才出现的一组：进度条 + 停止（停止后不丢已搬的东西）
        self.exec_box = tk.Frame(head, bg=T['card'])
        self.exec_prog = ttk.Progressbar(self.exec_box, maximum=1000, value=0,
                                         length=150)
        self.exec_prog.pack(side='left', padx=(0, 6))
        self.exec_stop = ttk.Button(self.exec_box, text='停止',
                                    style='Ghost.TButton', command=self._stop_exec)
        self.exec_stop.pack(side='left')

        cols = ('kind', 'label', 'src', 'dst', 'note')
        treef = ttk.Frame(step2, style='Card.TFrame')
        treef.pack(fill='both', expand=True, padx=14, pady=(0, 4))
        self._org_treef = treef
        self.org_tree = ttk.Treeview(treef, columns=cols, show='tree headings',
                                     height=4, selectmode='extended')
        heads = {'kind': '类型', 'label': '目标文件夹名称',
                 'src': '来源', 'dst': '最终位置', 'note': '说明'}
        widths = {'kind': 96, 'label': 190, 'src': 340, 'dst': 260, 'note': 110}
        self._org_heads = heads
        self._org_sort = ('label', False)
        for c in cols:
            self.org_tree.heading(c, text=heads[c], anchor='w')
            self.org_tree.column(c, width=widths[c], anchor='w',
                                 stretch=(c in ('src', 'dst')), minwidth=40)
        self.org_tree.heading('label', command=lambda: self.sort_org('label'))
        self.org_tree.heading('dst', command=lambda: self.sort_org('dst'))
        self._render_org_heads()
        # 勾选由树列承载：随层级缩进，整包行前面的三角可以展开包内视频
        self.org_tree.heading('#0', text='✓', anchor='w',
                              command=self.toggle_all_org)
        self.org_tree.column('#0', width=60, minwidth=12, stretch=False, anchor='w')
        osb = ttk.Scrollbar(treef, orient='vertical', command=self.org_tree.yview)
        self.org_tree.configure(yscrollcommand=osb.set)
        self.org_tree.pack(side='left', fill='both', expand=True)
        osb.pack(side='left', fill='y')
        self.org_tree.tag_configure('unassigned', foreground='#B45309')
        self.org_tree.tag_configure('child', foreground='#4B5563')
        self.org_tree.bind('<Button-1>', self.on_org_click)
        self.org_tree.bind('<Double-1>', self.on_org_double_click)
        self.org_tree.bind('<Button-3>', self.on_org_menu)
        self.org_tree.bind('<<TreeviewOpen>>', self._on_org_open)
        self.org_tree.bind('<Control-c>', lambda e: self._copy_rows(self.org_tree, self.status_lbl))
        self.org_tree.bind('<space>', self._on_org_key)
        self.org_tree.bind('<Return>', self._on_org_key)
        self.org_tree.bind('<Motion>', self._on_org_hover)
        # 没有横向滚动条：禁掉 Shift+滚轮的横向滚动，避免最左侧勾选列被推出视野
        self.org_tree.bind('<Shift-MouseWheel>', lambda e: 'break')

        repbar = ttk.Frame(f, style='Card.TFrame')
        repbar.pack(side='bottom', fill='x', padx=14, pady=(6, 10))
        self.rep_toggle = ttk.Button(repbar, text='执行日志', command=self._toggle_report,
                                     style='Ghost.TButton')
        self.rep_toggle.pack(side='left')
        self.rep_hint = tk.Label(repbar, text='', bg=T['card'], fg=T['ink3'],
                                 font=(FONT, 8))
        self.rep_hint.pack(side='left', padx=(10, 0))
        # 主操作固定在右下角：整个页面里唯一的强调色按钮
        self.btn_exec = ttk.Button(repbar, text='执行整理', command=self.do_execute,
                                   style='Primary.TButton')
        self.btn_exec.pack(side='right')
        self.busy_buttons.append(self.btn_exec)
        # 执行日志：独立子弹窗（向上弹），不在页面里占位、不会突然撑开
        self._report_open = False
        self._log_panel = None
        self.org_report = None
        self._report_text = ''

        for s in self.cfg.get('last_sources', []):
            if os.path.isdir(s):
                self.src_list.insert('end', s)
        self.refresh_assign_values()

    # ---------- 提示 ----------

    def hint(self, msg, kind='info'):
        """清单右上角的行内提示，几秒后自动消失"""
        lbl = getattr(self, 'org_hint', None)
        if lbl is None:
            return
        color = {'error': T['danger'], 'warn': '#B45309',
                 'ok': T['accent']}.get(kind, T['muted'])
        try:
            lbl.config(text=msg, fg=color)
        except Exception:
            return
        self._hint_seq = getattr(self, '_hint_seq', 0) + 1
        seq = self._hint_seq

        def clear():
            if seq == self._hint_seq:
                try:
                    lbl.config(text='')
                except Exception:
                    pass
        self.after(4500, clear)

    # ---------- 来源 / 目标 ----------

    def add_source(self):
        """Windows 原生文件夹选择对话框，支持一次多选多个文件夹。"""
        self.update_idletasks()
        try:
            paths = winfolders.pick_folders(
                int(self.winfo_id()), '选择来源文件夹')
        except Exception as e:
            self.toast(f'无法打开系统文件夹选择对话框：{e}', 'error')
            return
        if not paths:
            return
        self._add_src_paths(paths)

    def remove_source(self):
        for i in reversed(self.src_list.curselection()):
            self.src_list.delete(i)

    # ---------- 拖拽添加来源 ----------

    def _enable_src_dnd(self, *extra_targets):
        """把「来源文件夹」做成拖拽落点：从资源管理器拖文件夹进来就加进来源。
        tkdnd 没装上（或被系统拦了）就安静跳过，不影响点按钮添加。"""
        if not getattr(self, '_dnd_ok', False):
            return
        try:
            from tkinterdnd2 import DND_FILES
        except Exception:
            return
        for w in (self.src_list,) + tuple(extra_targets):
            try:
                w.drop_target_register(DND_FILES)
                w.dnd_bind('<<Drop>>', self._on_src_drop)
                w.dnd_bind('<<DropEnter>>', self._on_src_drag_in)
                w.dnd_bind('<<DropLeave>>', self._on_src_drag_out)
            except Exception:
                continue

    def _on_src_drag_in(self, _e=None):
        try:
            self.src_list.configure(bg=T['hover'])
        except Exception:
            pass

    def _on_src_drag_out(self, _e=None):
        try:
            self.src_list.configure(bg='#FFFFFF')
        except Exception:
            pass

    def _on_src_drop(self, event):
        """放下就被加入来源；拖的是文件就取它所在的文件夹"""
        self._on_src_drag_out()
        raw = getattr(event, 'data', '') or ''
        try:
            paths = list(self.tk.splitlist(raw))
        except Exception:
            paths = [raw]
        return self._add_src_paths(paths)

    def _add_src_paths(self, paths):
        """把一批路径加进来源列表：文件夹直接用，文件取上级；重复的跳过"""
        existing = set(self.src_list.get(0, 'end'))
        added = 0
        for p in paths:
            p = (p or '').strip().strip('{}').strip('"')
            if not p:
                continue
            p = os.path.normpath(p)
            if os.path.isfile(p):
                p = os.path.dirname(p)
            if not os.path.isdir(p) or p in existing:
                continue
            self.src_list.insert('end', p)
            existing.add(p)
            added += 1
        if added:
            self.hint(f'已添加 {added} 个来源，当前共 {self.src_list.size()} 个', 'ok')
        elif paths:
            self.hint('这些文件夹已经在来源里了', 'info')
        return 'copy'

    def browse_target(self):
        d = filedialog.askdirectory(title='选择目标库文件夹')
        if d:
            self.target_var.set(d)
            self.refresh_assign_values()

    def refresh_assign_values(self, values=None):
        if values is not None:
            self._drama_values = list(values)
            return
        vals = set()
        for it in self.plan_items:
            if it.get('label') and it['label'] != '—':
                vals.add(it['label'])
        target = self.target_var.get().strip()
        if target and os.path.isdir(target):
            vals.update(d for d in os.listdir(target)
                        if os.path.isdir(os.path.join(target, d)))
        self._drama_values = sorted(vals)

    def do_scan(self):
        self._close_undo_panel()
        self._close_src_text()
        sources = list(self.src_list.get(0, 'end'))
        target = self.target_var.get().strip()
        if not sources:
            self.toast('请先添加至少一个来源文件夹', 'warn')
            return
        if not target:
            self.toast('请设置目标库文件夹', 'warn')
            return
        # 已有预览时再预览会丢弃当前勾选与改过的名称，先确认
        old_items = getattr(self, 'plan_items', None) or []
        if old_items and self.org_tree.get_children():
            picked = sum(1 for iid in self.org_tree.get_children()
                         if self.org_tree.item(iid, 'text') in ('☑', '■'))
            lines = [f'重新预览会丢弃当前的勾选（{picked} 项）和改过的名称，继续吗？']
            if not self._confirm_sheet('重新生成预览', lines, '重新预览',
                                       head=False):
                return
        mode = self.mode_var.get()

        def work():
            if mode == 'drama':
                items = organize.plan_drama_mode(sources, target)
            elif mode == 'type':
                items = organize.plan_type_mode(
                    sources, target, self.cfg.get('type_categories'))
            else:
                items = organize.plan_keyword_mode(
                    sources, target, self.cfg.get('keyword_rules'))
            vals = set()
            for it in items:
                if it.get('label') and it['label'] != '—':
                    vals.add(it['label'])
            if os.path.isdir(target):
                try:
                    vals.update(d for d in os.listdir(target)
                                if os.path.isdir(os.path.join(target, d)))
                except OSError:
                    pass
            scan_errors = []
            for src in sources:
                for _r, _d, _f in os.walk(
                        src, onerror=lambda e: scan_errors.append(
                            getattr(e, 'filename', None) or str(e))):
                    pass
            return {'items': items, 'values': sorted(vals),
                    'scan_errors': scan_errors}

        self.org_prog.config(maximum=1, value=0)
        if not self.org_prog.winfo_manager():
            self.org_prog.pack(side='right', padx=(0, 10))
        self.set_busy(True, '正在扫描…')
        self.run_worker(work, self._on_scan_done)

    def _on_scan_done(self, res):
        self.populate_org_tree(res['items'], values=res['values'])
        if res.get('scan_errors'):
            self.toast(f"扫描完成，但有 {len(res['scan_errors'])} 个目录读不到，"
                       '结果可能不完整', 'warn')

    def _on_org_key(self, event):
        for iid in self.org_tree.selection():
            if self._is_child(iid):
                continue
            self._toggle_org_row(iid, shift=bool(event.state & 0x0001))
        return 'break' 

    # ---------- 预览清单 ----------

    def _multi_source(self):
        return self.src_list.size() > 1

    def _src_display(self, it):
        """来源显示相对来源文件夹的路径（保留 Windows 反斜杠）。
        单来源也带上来源根的最后一段，避免只剩最里层，看不出文件从哪来。"""
        src = it.get('src') or ''
        root = it.get('src_root') or ''
        rel = src
        if root:
            try:
                rel = os.path.relpath(src, root)
            except ValueError:
                rel = src
        if not root:
            return rel
        base = os.path.basename(root.rstrip('\\/'))
        if rel in ('.', '', base):
            rel = base
        if self._multi_source():
            return f'[{base}] {rel}'
        if rel != base and base and not rel.lower().startswith(base.lower() + '\\'):
            rel = f'{base}\\{rel}'
        return rel

    def _rel_src_path(self, path):
        """执行日志用：把绝对路径压成「相对来源文件夹」的短路径。
        日志里一条条重复一长串 C:\\Users\\... 只会把目标路径挤出屏幕。"""
        if not path:
            return path
        roots = [r for r in (self.src_list.get(0, 'end') or []) if r]
        best = ''
        try:
            ap = os.path.abspath(path)
        except (ValueError, OSError):
            return path
        for r in roots:
            try:
                ar = os.path.abspath(r)
                if os.path.commonpath([ar, ap]) == ar and len(ar) > len(best):
                    best = ar
            except (ValueError, OSError):
                continue
        if not best:
            return path
        try:
            rel = os.path.relpath(ap, best)
        except ValueError:
            return path
        if len(roots) > 1:
            return '[%s] %s' % (os.path.basename(best.rstrip('\\/')), rel)
        return rel

    def _container_base(self, i):
        """容器（flatten）的内容会落进哪个目标目录：取它所有子孙文件 dst 的公共上级。
        容器自己不在目标里建夹，所以只能从「子项落到哪」反推出它的落点。
        子孙都还没定归属时返回 None。"""
        items = self.plan_items or []
        if i is None or not (0 <= i < len(items)):
            return None
        dirs = []
        for k in self._desc_indexes(i):
            kit = items[k]
            if kit.get('kind') == 'file' and kit.get('dst'):
                dirs.append(os.path.abspath(os.path.dirname(kit['dst'].rstrip('\\/'))))
        if not dirs:
            return None
        try:
            return os.path.commonpath(dirs)
        except ValueError:          # 跨盘符取不到公共上级
            return None

    def _container_where(self, base):
        """容器落点 → (名称列文字, 最终位置列文字)。
        容器不在目标里建夹，所以「最终位置」写它内容真正进的目录。
        并到目标库最外层时，那一层没有文件夹名可写：名称列写「并入来源」
        （指向左边的来源列，表示这层不建夹、内容从来源并入），
        最终位置写目标库的真实文件夹名 + 反斜杠（如 目标库\\）。"""
        target = (self.target_var.get() or '').strip()
        name = os.path.basename(base.rstrip('\\/')) or base
        if target:
            try:
                rel = os.path.relpath(base, target)
            except ValueError:
                rel = base
            if rel == '.':
                root_name = os.path.basename(target.rstrip('\\/')) or target
                return '并入来源', root_name + '\\'
            return name, '并入 ' + rel + '\\'
        return name, '并入 ' + base + '\\'

    def _folder_display(self, it, i=None):
        """「目标文件夹名称」列：这一行最终会落进去的那个文件夹。
        跟「最终位置」同源（都从 dst 取），所以两列永远对得上。
        文件行不再是文件名——文件名已经在「最终位置」的后半段、
        源的文件夹名已经在「来源」列，这一列只留目标文件夹名。"""
        if it.get('kind') == 'info':
            return '—'
        if it.get('kind') == 'folder' and it.get('flatten'):
            base = self._container_base(i)
            if base:
                return self._container_where(base)[0]
            return '（不建夹）'
        dst = it.get('dst')
        if dst:
            p = dst.rstrip('\\/')
            if it.get('kind') != 'folder':
                p = os.path.dirname(p)      # 文件行：取它所在的文件夹
            name = os.path.basename(p.rstrip('\\/'))
            if name:
                return name
        if it.get('status') == 'unassigned':
            return '（待指定）'
        return it.get('label') or it.get('name') or '—'

    def _final_display(self, it, i=None):
        """「最终位置」列：相对目标库的完整路径，文件夹也显示。
        容器自己不建夹，所以显示「↳ 落点目录」——内容并到这里，而不是只写一句并入上级。"""
        if it.get('kind') == 'info':
            return '—'
        if it.get('kind') == 'folder' and it.get('flatten'):
            base = self._container_base(i)
            if base:
                return self._container_where(base)[1]
            return '—'
        dst = it.get('dst')
        if not dst:
            return '—'
        target = (self.target_var.get() or '').strip()
        if target:
            try:
                return os.path.relpath(dst, target)
            except ValueError:
                pass
        return dst

    @staticmethod

    def _note_short(text):
        """说明列窄：把完整说明压成短词，完整文案保留在条目里供悬停查看"""
        s = text or ''
        if s.startswith('目标同名，合并'):
            m = re.search(r'跳过\s*(\d+)\s*个', s)
            return f'合并跳{m.group(1)}' if m else '合并'
        if '多规则命中' in s:
            return '同名+多规则' if s.startswith('目标同名') else '多规则命中'
        return {
            '已存在文件夹': '已存在夹', '新建文件夹': '新建夹',
            '目标同名，跳过': '同名跳过', '目标库内部，跳过': '库内跳过',
            '待指定名称': '待指定', '容器（不单独占一层）': '不建夹',
            '和本批另一行同名（执行时会跳过）': '本批重名',
            '容器：本层不建文件夹，内容并入上一级': '不建夹',
            '随剧搬（保留目录结构）': '随剧搬',
            '同一部剧的分组（不单独占一层）': '同剧分组',
        }.get(s, s)

    @staticmethod

    def _safe_name(s):
        """去掉文件名里的非法字符，别让一个冒号把整次整理搞挂"""
        s = re.sub(r'[\\/:*?"<>|]', ' ', (s or '').strip())
        return re.sub(r'\s+', ' ', s).strip(' .')

    def _make_final_name(self, it, i=None):
        """目标文件夹名称 + 两位集号 → 剧A07.mp4；多集包 → 剧A01-03.mp4。
        前缀取这个文件落进去的那层文件夹的名字（和「目标文件夹名称」列同一层），
        所以把文件夹改成「现代都市丽人 第二季」再一键应用，文件名就跟着这层走；
        直接落在目标库外层、或没有文件夹行时退回剧名。解析不出集数返回 None。"""
        if it.get('kind') != 'file':
            return None
        base = os.path.basename(it.get('src') or '')
        if not base:
            return None
        label = ''
        container_label = ''
        if i is not None:
            p = self._parent_id(it)
            while p is not None:
                pit = self.plan_items[p]
                if pit.get('kind') == 'folder':
                    if pit.get('flatten'):
                        # 容器本身不建夹：先记下它的名字当兜底，
                        # 继续往上找真正的文件夹层，别让「新建文件夹」抢了剧名。
                        if not container_label:
                            disp = self._folder_display(pit, p)
                            if disp and disp not in ('（不建夹）', '并入来源'):
                                container_label = self._safe_name(disp)
                    elif pit.get('name'):
                        label = self._safe_name(pit['name'])
                        break
                p = self._parent_id(pit)
            if not label:
                label = self._safe_name(it.get('label') or '') or container_label
        if not label:
            label = self._safe_name(it.get('label') or '')
        if not label:
            return None
        ep, rng, end, _sure = nameparse.extract_episode_loose(base,
                                                             with_confidence=True)
        if ep is None:
            return None
        ext = os.path.splitext(base)[1]
        if rng and end and end > ep:
            return f'{label}{ep:02d}-{end:02d}{ext}'
        return f'{label}{ep:02d}{ext}'

    @staticmethod
    def _part_marker(name):
        """从原文件名里取「分段/分片」标记：①-⑳，其次尾部（1）(2)。
        EP1-4 ① ② ③ ④ 这种同一段被切开的文件，靠它区分，不然会算出同一个名字。"""
        base = os.path.basename(name or '')
        m = re.search(r'[\u2460-\u2473\u3251-\u325f\u32b1-\u32bf]', base)
        if m:
            return m.group(0)
        m = re.search(r'[（(]\s*(\d{1,2})\s*[)）]\s*$',
                      os.path.splitext(base)[0])
        if m:
            return m.group(1)
        return ''

    def _dedupe_final_names(self, changes):
        """一批改名里算出来重名的，补上原文件的分段标记（①-④ / (1)）；
        没有标记就用序号兜底。返回 (新 changes, 补过标记的个数)。"""
        from collections import defaultdict
        groups = defaultdict(list)
        for k, (_iid, _cur, nm) in enumerate(changes):
            groups[nm.lower()].append(k)
        taken = {nm.lower() for _i, _c, nm in changes}
        fixed = 0
        for nm, idxs in groups.items():
            if len(idxs) < 2:
                continue
            for seq, k in enumerate(idxs, 1):
                iid, cur, old_nm = changes[k]
                stem, ext = os.path.splitext(old_nm)
                tok = self._part_marker(cur) or str(seq)
                cand = f'{stem}-{tok}{ext}'
                n = 2
                while cand.lower() in taken:
                    cand = f'{stem}-{tok}-{n}{ext}'
                    n += 1
                taken.discard(old_nm.lower())
                taken.add(cand.lower())
                changes[k] = (iid, cur, cand)
                fixed += 1
        return changes, fixed

    def _set_final_name(self, iid, name):
        """改最终文件名（只对文件有效）"""
        self._set_file_name(iid, name)

    def _icon(self, it):
        """类型列：图标 + 文字"""
        if it['kind'] == 'folder':
            return '📂 容器' if it.get('flatten') else '📁 文件夹'
        if it['kind'] == 'info':
            return ''
        ext = os.path.splitext(it.get('src') or '')[1].lower()
        if ext in nameparse.VIDEO_EXTS:
            return '🎬 视频'
        if ext in ('.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp', '.heic',
                   '.tif', '.tiff', '.svg', '.ico'):
            return '🖼 图片'
        if ext in ('.mp3', '.wav', '.flac', '.aac', '.m4a', '.ogg', '.wma',
                   '.ape', '.m4r'):
            return '🎵 音频'
        return '📄 文件'

    def _build_log_panel(self):
        """执行日志子弹窗：白卡片 + 标题 + 可滚动文本，向上弹"""
        win = tk.Toplevel(self)
        win.withdraw()
        win.wm_overrideredirect(True)
        # 它是 overrideredirect 的浮动窗，不会自己跟着主窗收起来：
        # 声明从属关系，主窗最小化时由系统一起收掉（下面再加一道 Unmap 兜底）
        try:
            win.transient(self)
        except Exception:
            pass
        win.configure(bg=T['border'])
        card = tk.Frame(win, bg='#FFFFFF')
        card.pack(fill='both', expand=True, padx=1, pady=1)
        head = tk.Frame(card, bg='#FFFFFF')
        head.pack(fill='x', padx=12, pady=(10, 6))
        tk.Label(head, text='执行日志', bg='#FFFFFF', fg=T['text'],
                 font=(FONT, 11, 'bold')).pack(side='left')
        x = tk.Label(head, text='✕', bg='#FFFFFF', fg=T['muted'],
                     font=(FONT, 10), cursor='hand2')
        x.pack(side='right')
        x.bind('<Button-1>', lambda e: self._close_log_panel())
        tk.Frame(card, bg=T['head'], height=1).pack(fill='x')
        body = tk.Frame(card, bg='#FFFFFF')
        body.pack(fill='both', expand=True, padx=12, pady=(8, 10))
        # 一条一行（不折行）：路径长的时候横向滚，条目多的时候竖向滚，
        # 别把「来源 → 目标」拆成两截看不清
        holder = tk.Frame(body, bg='#FFFFFF')
        holder.pack(fill='both', expand=True)
        txt = tk.Text(holder, height=12, font=(FONT, 9), bg='#FFFFFF',
                      fg=T['text'], relief='flat', highlightthickness=0,
                      wrap='none')
        vsb = ttk.Scrollbar(holder, orient='vertical', command=txt.yview)
        hsb = ttk.Scrollbar(holder, orient='horizontal', command=txt.xview)
        txt.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        txt.grid(row=0, column=0, sticky='nsew')
        vsb.grid(row=0, column=1, sticky='ns')
        hsb.grid(row=1, column=0, sticky='ew')
        holder.rowconfigure(0, weight=1)
        holder.columnconfigure(0, weight=1)
        txt.bind('<Button-3>', lambda e: self._text_menu(txt, e))
        win.bind('<Escape>', lambda e: self._close_log_panel())
        # 主窗最小化（Unmap）就把这个浮层一起收掉，别让它在桌面上孤零零挂着
        try:
            self.bind('<Unmap>', self._on_root_unmap, add='+')
        except Exception:
            pass
        self._log_panel = win
        self.org_report = txt
        txt.insert('1.0', getattr(self, '_report_text', ''))
        return win

    def _place_log_panel(self):
        win = getattr(self, '_log_panel', None)
        btn = getattr(self, 'rep_toggle', None)
        if win is None or btn is None:
            return
        try:
            win.update_idletasks()
            w = 520
            h = min(380, max(200, win.winfo_reqheight()))
            bx, by = btn.winfo_rootx(), btn.winfo_rooty()
            bh = btn.winfo_height()
            x = min(bx, win.winfo_screenwidth() - w - 12)
            y = by - h - 8
            if y < 24:
                y = by + bh + 8
            win.geometry(f'{w}x{h}+{max(0, x)}+{max(0, y)}')
        except Exception:
            pass

    def _open_log_panel(self):
        win = getattr(self, '_log_panel', None) or self._build_log_panel()
        self._report_open = True
        self.rep_toggle.config(text='执行日志 ▴')
        win.deiconify()
        win.lift()
        self._place_log_panel()

    def _on_root_unmap(self, _e=None):
        """主窗被最小化 / 收起来时，浮动的日志窗跟着收掉"""
        if getattr(self, '_report_open', False):
            self._close_log_panel()

    def _close_log_panel(self):
        win = getattr(self, '_log_panel', None)
        self._report_open = False
        btn = getattr(self, 'rep_toggle', None)
        if btn is not None:
            try:
                btn.config(text='执行日志')
            except Exception:
                pass
        if win is not None:
            try:
                win.withdraw()
            except Exception:
                pass

    def _show_report(self, open_):
        """写入报告后只更新首行摘要，不自动弹窗打断操作"""
        first = (getattr(self, '_report_text', '') or '').splitlines()
        self.rep_hint.config(text=(first[0][:60] if first else ''))
        if not open_:
            self._close_log_panel()

    def _toggle_report(self):
        if getattr(self, '_report_open', False):
            self._close_log_panel()
        else:
            self._open_log_panel()

    def _update_org_empty(self):
        """提示文字已按用户要求删掉，保留空方法以免调用点报错"""
        return

    def populate_org_tree(self, items, quiet=False, checked=None, opened=None,
                          pack=None, values=None):
        """按来源目录结构渲染。items 是 DFS 扁平列表，parent/children 存 nid。"""
        self.plan_items = list(items or [])
        self.org_child = {}
        self._pack_files = {}
        if values is not None:
            self._scan_values = list(values)
        if checked is not None:
            self._checked = {i for i, it in enumerate(self.plan_items)
                             if it.get('status') == 'ready'
                             and it.get('src') in checked}
        else:
            self._checked = {i for i, it in enumerate(self.plan_items)
                             if it.get('status') == 'ready'}
        if not quiet:
            self._apply_org_sort()
        self._close_src_text()
        self._close_row_menu()
        try:
            self.org_prog.pack_forget()
        except Exception:
            pass
        self._render_tree(opened=opened)
        self.org_count.config(text=f'共 {len(self.plan_items)} 项')
        self._refresh_exec_btn()
        if (self.org_filter_var.get() or '').strip():
            self._apply_org_filter()
        self._update_org_pick()
        if not quiet:
            self.toast(f'预览已更新：共 {len(self.plan_items)} 项', 'ok')
        self.refresh_assign_values(getattr(self, "_scan_values", None))
        self._update_org_empty()

    # ---------- 树辅助 ----------

    def _idx(self, iid):
        try:
            return int(iid)
        except (TypeError, ValueError):
            return None

    def _node(self, iid):
        i = self._idx(iid)
        if i is None or not (0 <= i < len(self.plan_items or [])):
            return None
        return self.plan_items[i]

    def _parent_id(self, it):
        p = (it or {}).get('parent')
        if p is None:
            return None
        try:
            return int(str(p)[1:])
        except (TypeError, ValueError):
            return None

    def _desc_indexes(self, i):
        """i 的所有后代索引（DFS）"""
        items = self.plan_items or []
        if not (0 <= i < len(items)):
            return []
        out, stack = [], []
        for c in items[i].get('children') or []:
            k = self._idx(str(c)[1:])
            if k is not None:
                stack.append(k)
        while stack:
            k = stack.pop()
            if not (0 <= k < len(items)):
                continue
            out.append(k)
            for c in items[k].get('children') or []:
                m = self._idx(str(c)[1:])
                if m is not None:
                    stack.append(m)
        return out

    def _checked_set(self):
        if not hasattr(self, '_checked') or self._checked is None:
            self._checked = set()
        return self._checked

    def _row_state(self, i):
        """☑ 全勾 / ■ 部分勾 / ☐ 未勾"""
        ck = self._checked_set()
        items = self.plan_items or []
        if not (0 <= i < len(items)):
            return 'off'
        it = items[i]
        if it.get('status') != 'ready':
            return 'off'
        on = i in ck
        if it['kind'] == 'folder':
            kids = [k for k in self._desc_indexes(i)
                    if items[k].get('status') == 'ready']
            if kids:
                n_on = sum(1 for k in kids if k in ck)
                if on and n_on == len(kids):
                    return 'on'
                if n_on == 0 and not on:
                    return 'off'
                return 'part'
        return 'on' if on else 'off'

    def _set_checked(self, i, on):
        """勾选/取消一个节点，并联动子孙与祖先"""
        items = self.plan_items or []
        if not (0 <= i < len(items)):
            return
        it = items[i]
        if it.get('status') != 'ready':
            return
        ck = self._checked_set()
        if on:
            ck.add(i)
        else:
            ck.discard(i)
        if it['kind'] == 'folder':
            for k in self._desc_indexes(i):
                if items[k].get('status') != 'ready':
                    continue
                if on:
                    ck.add(k)
                else:
                    ck.discard(k)
        # 祖先：子项全勾才算勾，否则取消（半勾状态由 _row_state 算）
        p = self._parent_id(it)
        while p is not None:
            pit = items[p]
            kids = [k for k in self._desc_indexes(p)
                    if items[k].get('status') == 'ready']
            n_on = sum(1 for k in kids if k in ck)
            if kids and n_on == len(kids):
                ck.add(p)
            else:
                ck.discard(p)
            p = self._parent_id(pit)

    def _top_selected(self):
        """没有勾选祖先的勾选节点——真正会作为一次操作执行的项"""
        ck = self._checked_set()
        items = self.plan_items or []
        out = []
        for i in sorted(ck):
            if not (0 <= i < len(items)):
                continue
            p = self._parent_id(items[i])
            blocked = False
            while p is not None:
                if p in ck:
                    blocked = True
                    break
                p = self._parent_id(items[p])
            if not blocked:
                out.append(i)
        return out

    def _open_srcs(self):
        out = set()
        for i in range(len(self.plan_items or [])):
            iid = str(i)
            if self.org_tree.exists(iid) and self.org_tree.item(iid, 'open'):
                out.add(self.plan_items[i].get('src'))
        return out

    def _render_tree(self, opened=None, only=None):
        """按 parent/children 递归插入；only 给定时只渲染其中节点（搜索过滤）"""
        tree = self.org_tree
        # 顶层顺序缓存在 _root_order；清单换了（或多了/少了顶层）就按当前排序重算，
        # 否则会拿旧顺序去插新行，撞出 "Item 1 already exists"
        _roots = {i for i, it in enumerate(self.plan_items or [])
                  if self._parent_id(it) is None}
        if set(getattr(self, '_root_order', []) or []) != _roots:
            self._apply_org_sort()
        tree.delete(*tree.get_children())
        items = self.plan_items or []
        kids = {}
        for i, it in enumerate(items):
            p = self._parent_id(it)
            if p is not None:
                kids.setdefault(p, []).append(i)
        self.org_order = []
        state_txt = {'on': '☑', 'part': '■', 'off': '☐'}

        def add(i, parent_iid):
            if only is not None and i not in only:
                return
            it = items[i]
            tags = []
            if it.get('status') == 'unassigned':
                tags.append('unassigned')
            elif it.get('status') in ('skip', 'keep', 'done'):
                tags.append('skip')
            if it.get('flatten'):
                tags.append('flatten')
            tree.insert(parent_iid, 'end', iid=str(i),
                        text=state_txt.get(self._row_state(i), '☐'),
                        tags=tuple(tags),
                        values=(self._icon(it),
                                self._folder_display(it, i),
                                self._src_display(it),
                                self._final_display(it, i),
                                self._note_short(it.get('note') or '')))
            self.org_order.append(str(i))
            for c in kids.get(i, []):
                add(c, str(i))
            if opened and it.get('src') in opened:
                tree.item(str(i), open=True)

        for r in getattr(self, '_root_order', []) or []:
            add(r, '')
        self.org_visible = list(self.org_order)
        tree.xview_moveto(0)
        self._render_org_heads()

    def _render_org_heads(self):
        key, rev = getattr(self, '_org_sort', ('label', False))
        for c, txt in getattr(self, '_org_heads', {}).items():
            arrow = (' ▼' if rev else ' ▲') if c == key else ''
            self.org_tree.heading(c, text=txt + arrow)

    def _org_key(self, it, key, i=None):
        if key == 'label':
            lab = self._folder_display(it, i).strip()
            return (lab in ('', '—'), collate_zh.sort_key(lab),
                    collate_zh.sort_key(os.path.basename(it.get('src') or '')))
        base = os.path.basename(it.get('src') or '')
        return (collate_zh.sort_key(base),
                collate_zh.sort_key(self._folder_display(it, i)))

    def _apply_org_sort(self, items=None):
        """只排顶层：树内部保持源结构顺序"""
        items = self.plan_items or []
        key, rev = getattr(self, '_org_sort', ('label', False))
        roots = [i for i, it in enumerate(items)
                 if self._parent_id(it) is None]
        roots.sort(key=lambda i: self._org_key(items[i], key, i), reverse=rev)
        self._root_order = roots

    def sort_org(self, key='label'):
        """点表头：按目标文件夹名 / 文件名排顶层，再点一次反向"""
        if not self.plan_items:
            return
        cur_key, cur_rev = getattr(self, '_org_sort', ('label', False))
        rev = (cur_key == key) and (not cur_rev)
        self._org_sort = (key, rev)
        opened = self._open_srcs()
        self._apply_org_sort()
        self._render_tree(opened=opened)
        self._update_org_pick()

    def _is_child(self, iid):
        it = self._node(iid)
        return bool(it and it.get('parent') is not None)

    def _on_org_open(self, event=None):
        """展开/收起由控件自己处理，这里不再补填（子节点本来就在树里）"""

    def _fill_open_packs(self):
        """兼容旧调用：树里已经没有占位子行，无事可做"""

    def _build_pack_children(self, i):
        """兼容旧调用：每个节点都在树里了，不再虚拟展开"""

    def _child_final(self, ciid):
        it = self._node(ciid)
        return (it or {}).get('name') or ''

    def _set_child_final(self, ciid, name):
        self._set_file_name(ciid, name)

    def _toggle_open(self, iid):
        try:
            self.org_tree.item(iid, open=not self.org_tree.item(iid, 'open'))
        except Exception:
            pass

    def _on_org_hover(self, event):
        """鼠标悬停说明列时，在左下角状态栏显示完整说明（列已收窄）。"""
        if self.org_tree.identify_region(event.x, event.y) != 'cell':
            return
        if self.org_tree.identify_column(event.x) == '#5':
            iid = self.org_tree.identify_row(event.y)
            if iid:
                it, _child = self._row_item(iid)
                note = (it or {}).get('note') or ''
                if not note:
                    vals = self.org_tree.item(iid, 'values')
                    note = vals[4] if len(vals) > 4 else ''
                if note:
                    self.status_lbl.config(text=f'说明：{note}')
                    return
        self.status_lbl.config(text='就绪')

    def _slow_second_click(self, iid, col):
        """Windows 资源管理器式改名：先单击选中，再慢慢点一下同一格才进入修改。
        快速双击（间隔 < 0.45 秒）不算，仍然走双击的“打开”。"""
        now = time.time()
        last = getattr(self, '_last_cell', None)
        same = bool(last) and last[0] == iid and last[1] == col
        hit = same and (iid in self.org_tree.selection()) and (now - last[2]) >= 0.45
        self._last_cell = (iid, col, now)
        return hit

    def _toggle_open(self, iid):
        """展开/收起一行（程序里改 open 不会触发 <<TreeviewOpen>>，手动补一次填充）"""
        try:
            opened = not self.org_tree.item(iid, 'open')
            self.org_tree.item(iid, open=opened)
            if opened:
                self.after_idle(self._fill_open_packs)
        except Exception:
            pass

    def _refresh_states(self):
        """只刷新勾选框文字，不重建树"""
        txt = {'on': '☑', 'part': '■', 'off': '☐'}
        for i in range(len(self.plan_items or [])):
            iid = str(i)
            if not self.org_tree.exists(iid):
                continue
            want = txt.get(self._row_state(i), '☐')
            if self.org_tree.item(iid, 'text') != want:
                self.org_tree.item(iid, text=want)
        self._update_org_pick()

    def _toggle_org_row(self, iid, shift=False):
        it = self._node(iid)
        if it is None or it.get('status') != 'ready':
            return
        i = self._idx(iid)
        on = self._row_state(i) != 'on'
        targets = [i]
        last = getattr(self, '_last_check', None)
        if shift and last and last != iid:
            p1, p2 = self._org_pos(last), self._org_pos(iid)
            if p1 is not None and p2 is not None:
                lo, hi = sorted((p1, p2))
                order = getattr(self, 'org_visible', None) or self.org_order
                targets = [self._idx(r) for r in order[lo:hi + 1]
                           if self._node(r)
                           and self._node(r).get('status') == 'ready']
        for k in targets:
            if k is not None:
                self._set_checked(k, on)
        self._last_check = iid
        self._refresh_states()

    def on_org_click(self, event):
        iid = self.org_tree.identify_row(event.y)
        if not iid:
            return
        region = self.org_tree.identify_region(event.x, event.y)
        col = self.org_tree.identify_column(event.x)
        shift = bool(getattr(event, 'state', 0) & 0x0001)
        if region == 'tree':
            if self.org_tree.identify_element(event.x, event.y) == 'Treeitem.indicator':
                return          # 展开三角交给控件
            self._toggle_org_row(iid, shift)
            return 'break'
        if region != 'cell':
            return
        it = self._node(iid)
        if it is None:
            return
        is_folder = it.get('kind') == 'folder'
        if col in ('#2', '#3', '#4'):
            self._close_src_text()
            if self._slow_second_click(iid, col):
                if col == '#2':
                    self._inline_edit(iid)
                elif col == '#3':
                    self._show_src_text(iid)
                elif col == '#4':
                    self._edit_final(iid)
                return 'break'
            if col == '#3':
                self.hint('双击来源可打开；再慢点一下可复制路径', 'info')
            if col == '#4':
                self.hint('双击最终位置可改完整路径（含前面的文件夹）', 'info')
                if not is_folder:
                    return          # 文件行的最终文件名列不参与展开
        # 文件夹行：只有「类型」「说明」列单击展开/收起
        if is_folder and col in ('#1', '#5'):
            self._toggle_open(iid)

    def toggle_all_org(self):
        """点表头 ✓：全选 / 全不选（只影响可执行项）"""
        items = self.plan_items or []
        idx = [i for i, it in enumerate(items) if it.get('status') == 'ready']
        if not idx:
            self.hint('没有可勾选的条目，先「生成预览」', 'info')
            return
        ck = self._checked_set()
        on = not all(i in ck for i in idx)
        self._checked = set(idx) if on else set()
        self._refresh_states()

    def on_org_double_click(self, event):
        self._close_src_text()
        iid = self.org_tree.identify_row(event.y)
        if not iid:
            return
        col = self.org_tree.identify_column(event.x)
        it = self._node(iid)
        if not it or it.get('kind') not in ('folder', 'file'):
            return 'break'
        if col == '#3':
            self._open_src(it, select=os.path.isfile(it.get('src') or ''))
            return 'break'
        if col == '#4':
            self._open_dst(it)
            return 'break'
        # 文件夹行双击：收起/展开（单击已经负责展开，双击用来收）
        if it['kind'] == 'folder':
            self._toggle_open(iid)
        return 'break'

    def _close_src_text(self):
        box = getattr(self, '_src_box', None)
        if box is not None:
            try:
                box.destroy()
            except Exception:
                pass
            self._src_box = None

    def _show_src_text(self, iid):
        """来源格浮出只读文本框：可以直接拖动选中其中一段文字、Ctrl+C 复制"""
        self._close_src_text()
        if not self.org_tree.exists(iid):
            return
        bbox = self.org_tree.bbox(iid, '#3')
        if not bbox:
            return
        x, y, w, h = bbox
        text = self.org_tree.set(iid, 'src')
        holder = tk.Frame(self.org_tree, bg=T['card'],
                          highlightthickness=1, highlightbackground=T['accent'])
        holder.place(x=x, y=y, width=w, height=h)
        ent = tk.Entry(holder, relief='flat', bg='#FFFFFF', fg=T['text'],
                       readonlybackground='#FFFFFF', font=(FONT, 9),
                       highlightthickness=0)
        ent.pack(fill='both', expand=True, padx=3)
        ent.insert(0, text)
        ent.config(state='readonly')
        ent.focus_set()
        ent.bind('<Escape>', lambda e: self._close_src_text())
        ent.bind('<FocusOut>', lambda e: self._close_src_text())

        def menu(e):
            try:
                sel = ent.selection_get()
            except Exception:
                sel = ''
            whole = ent.get()
            tip = '复制' if sel else '复制全部'
            self._mini_menu(e.x_root, e.y_root,
                            [(tip, lambda: self._copy_text(sel or whole))])
            return 'break'

        ent.bind('<Button-3>', menu)
        self._src_box = holder

    # ---------- 自绘小菜单：右键复制 ----------

    def _copy_text(self, txt):
        if not txt:
            return
        self.clipboard_clear()
        self.clipboard_append(txt)
        try:
            self.update_idletasks()   # 推到系统剪贴板，外部程序也能粘贴
        except Exception:
            pass
        self.status_lbl.config(text=f'已复制 {len(txt)} 个字符')

    def _mark_moved(self, rep):
        """执行结束后把搬成功的行标「已搬迁」：父行搬走，子孙一起算"""
        done_src = {os.path.abspath(m.get('src') or '')
                    for m in (rep.get('moved') or [])}
        if not done_src:
            self._refresh_exec_btn()
            return
        items = self.plan_items or []
        hit_any = False
        for i, it in enumerate(items):
            if it.get('status') != 'ready':
                continue
            hit = os.path.abspath(it.get('src') or '') in done_src
            if not hit:
                p = self._parent_id(it)
                while p is not None:
                    if os.path.abspath(items[p].get('src') or '') in done_src:
                        hit = True
                        break
                    p = self._parent_id(items[p])
            if hit:
                it['status'] = 'done'
                it['note'] = '已搬迁'
                hit_any = True
        # 含容器的整包是逐文件搬的：父行本身不会出现在 moved 里，
        # 子孙都搬完了就把父行也标成已搬迁，否则会留下一行「还能再执行」的假象
        for i in range(len(items) - 1, -1, -1):
            it = items[i]
            if it.get('status') != 'ready' or it['kind'] != 'folder':
                continue
            kids = self._desc_indexes(i)
            if not kids:
                continue
            if any(items[k].get('status') == 'done' for k in kids) and \
                    not any(items[k].get('status') == 'ready' for k in kids):
                it['status'] = 'done'
                it['note'] = '已搬迁'
                hit_any = True
        if hit_any:
            self._render_tree(opened=self._open_srcs())
            self._update_org_pick()

    def _refresh_exec_btn(self):
        btn = getattr(self, 'btn_exec', None)
        if btn is None:
            return
        items = self.plan_items or []
        done = sum(1 for it in items if it.get('status') == 'done')
        left = len([i for i in self._top_selected()
                    if 0 <= i < len(items)
                    and items[i].get('status') == 'ready'])
        if done and not left:
            btn.config(text='已全部整理', state=['disabled'])
        elif done:
            btn.config(text=f'继续整理 {left} 项', state=['!disabled'])
        else:
            btn.config(text='执行整理', state=['!disabled'])

    def _update_org_pick(self):
        lbl = getattr(self, 'org_pick', None)
        if lbl is None:
            return
        items = self.plan_items or []
        n = len([i for i in self._top_selected()
                 if 0 <= i < len(items)
                 and items[i].get('status') == 'ready'])
        lbl.config(text=f'已选择 {n} 项')
        self._refresh_exec_btn()

    def _open_src(self, it, select=True):
        src = it.get('src') or ''
        try:
            if not src or not open_in_explorer(src, select):
                self.hint('来源已不存在，可能已被移动或删除', 'warn')
                return
            self.hint('已在资源管理器中打开', 'ok')
        except Exception as e:
            self.hint(f'打开失败：{e}', 'error')

    def _open_dst(self, it):
        """目标列：文件夹已存在→打开；还没建→在清单右上角提示"""
        dst = it.get('dst') or ''
        if not dst or dst == '—':
            self.status_hint('这一行还没有目标路径', 'info')
            return
        folder = dst if os.path.isdir(dst) else os.path.dirname(dst)
        if folder and os.path.isdir(folder):
            try:
                os.startfile(folder)
                self.status_hint('已打开目标文件夹', 'ok')
            except Exception as e:
                self.status_hint(f'打开失败：{e}', 'error')
        else:
            name = os.path.basename(os.path.dirname(dst) or '') or it.get('name') or ''
            self.status_hint(f'「{name}」未创建，执行整理后生成', 'warn')

    def _org_pos(self, iid):
        """行在「当前可见清单」里的位置（筛选后按可见行算，Shift 区间才不会跨过隐藏行）"""
        order = getattr(self, 'org_visible', None) or getattr(self, 'org_order', []) or []
        try:
            return order.index(iid)
        except ValueError:
            return None

    def _org_hit(self, iid, kw):
        vals = self.org_tree.item(iid, 'values')
        txt = ' '.join(str(v) for v in vals).lower()
        return kw in txt

    def _apply_org_filter(self, _ev=None):
        """按关键字过滤：命中行连同祖先、子孙一起留下，其余不渲染"""
        kw = (self.org_filter_var.get() or '').strip().lower()
        items = self.plan_items or []
        if not kw:
            self._render_tree(opened=self._open_srcs())
            self._update_org_pick()
            return
        keep = set()
        for i, it in enumerate(items):
            txt = ' '.join(str(v) for v in (
                it.get('name') or '', it.get('label') or '',
                self._src_display(it), self._final_display(it, i),
                it.get('note') or '')).lower()
            if kw in txt:
                keep.add(i)
                p = self._parent_id(it)
                while p is not None:
                    keep.add(p)
                    p = self._parent_id(items[p])
                keep.update(self._desc_indexes(i))
        self._render_tree(opened=self._open_srcs(), only=keep)
        for i in keep:
            if items[i].get('kind') == 'folder' and self.org_tree.exists(str(i)):
                self.org_tree.item(str(i), open=True)
        self._update_org_pick()

    def _inline_edit(self, iid):
        """名称列原地编辑：回车保存；右下角小把手可向下拖拽批量填充（Excel 填充柄）。"""
        if not self._can_rename_target(iid):
            it = self._node(iid) or {}
            if it.get('kind') == 'folder' and it.get('flatten'):
                self.hint('这一层是容器，不并入目标文件夹；要改请改它下面的那一层', 'info')
            return
        bbox = self.org_tree.bbox(iid, '#2')
        if not bbox:
            return
        x, y, w, h = bbox
        ew = max(w, 190)
        cur = self.org_tree.set(iid, 'label')
        cur = '' if cur == '—' else cur
        holder = tk.Frame(self.org_tree, bg=T['card'])
        holder.place(x=x, y=y, width=ew, height=h)
        entry = tk.Entry(holder, font=(FONT, 9), relief='flat',
                         highlightthickness=1, highlightcolor=T['accent'])
        entry.pack(fill='both', expand=True)
        entry.insert(0, cur)
        entry.focus_set()
        entry.icursor('end')
        handle = tk.Label(holder, text='▪', bg=T['accent_off'], fg=T['card'],
                          cursor='crosshair', font=(FONT, 8))
        handle.place(relx=1.0, rely=1.0, anchor='se', width=11, height=11)
        self._fill_preview = set()
        self._drag_active = False

        def clear_preview():
            for rid in getattr(self, '_fill_preview', ()):
                if self.org_tree.exists(rid):
                    tags = tuple(t for t in self.org_tree.item(rid, 'tags')
                                 if t != 'fillpreview')
                    self.org_tree.item(rid, tags=tags)
            self._fill_preview = set()

        def cleanup():
            clear_preview()
            try:
                holder.destroy()
            except Exception:
                pass

        def commit(event=None):
            if self._drag_active:
                return
            val = entry.get().strip()
            targets = [iid] + [r for r in getattr(self, '_fill_preview', ())
                               if r != iid and self.org_tree.exists(r)]
            cleanup()
            if val:
                for rid in targets:
                    self._set_row_name(rid, val)
                if len(targets) > 1:
                    self.hint(f'已将名称填充到 {len(targets)} 行', 'ok')

        def on_press(event):
            self._drag_active = True
            self._drag_from = self._org_pos(iid)
            self._fill_preview = set()

        def on_motion(event):
            try:
                row = self.org_tree.identify_row(event.y_root - self.org_tree.winfo_rooty())
            except Exception:
                return
            if not row:
                return
            p1, p2 = self._drag_from, self._org_pos(row)
            if p1 is None or p2 is None:
                return
            clear_preview()
            pv = set()
            lo, hi = sorted((p1, p2))
            for k in range(lo, hi + 1):
                r = self.org_order[k]
                if self.org_tree.exists(r) and self.plan_items[int(r)]['status'] in ('ready', 'unassigned'):
                    pv.add(r)
                    self.org_tree.item(r, tags=('fillpreview',))
            self._fill_preview = pv

        def on_release(event):
            self._drag_active = False
            commit()

        handle.bind('<ButtonPress-1>', on_press)
        handle.bind('<B1-Motion>', on_motion)
        handle.bind('<ButtonRelease-1>', on_release)
        entry.bind('<Return>', commit)
        entry.bind('<Escape>', lambda e: cleanup())
        entry.bind('<FocusOut>', commit)
        self.org_tree.tag_configure('fillpreview', background=T['sel'])

    def _rescan_after_edit(self):
        """改名后重算目标路径与状态，保留勾选和展开"""
        target = (self.target_var.get() or '').strip()
        if not target:
            return
        opened = self._open_srcs()
        keep = {self.plan_items[i].get('src')
                for i in self._checked_set()
                if 0 <= i < len(self.plan_items)}
        try:
            organize._recalc_dst(self.plan_items, target)
            organize._calc_status(self.plan_items, target)
        except Exception as e:
            self.hint(f'重算目标路径失败：{e}', 'error')
            return
        self._checked = {i for i, it in enumerate(self.plan_items)
                         if it.get('status') == 'ready'
                         and it.get('src') in keep}
        self._render_tree(opened=opened)
        self._update_org_pick()

    def _owner_folder_iid(self, i):
        """文件行「目标文件夹名称」列上显示的那个文件夹，对应树里的哪一行。
        显示值和 dst 同源，所以这里按 dst 反查：谁的 dst 正好是文件所在的目录。"""
        items = self.plan_items or []
        if not (0 <= i < len(items)):
            return None
        it = items[i]
        if it.get('kind') != 'file' or not it.get('dst'):
            return None
        want = os.path.abspath(os.path.dirname(it['dst'].rstrip('\\/')))
        p = self._parent_id(it)
        while p is not None:
            pit = items[p]
            if pit.get('kind') == 'folder' and pit.get('dst') and \
                    os.path.abspath(pit['dst'].rstrip('\\/')) == want:
                return str(p)
            p = self._parent_id(pit)
        return None

    def _can_rename_target(self, iid):
        """这一行能不能在「目标文件夹名称」列上改名（容器行不行）"""
        it = self._node(iid)
        if it is None or it.get('kind') not in ('folder', 'file'):
            return False
        if it['kind'] == 'folder' and it.get('flatten'):
            return False
        return True

    def _set_row_name(self, iid, disp):
        """改「目标文件夹名称」列：列里写的是哪个文件夹，改的就是哪个文件夹。
        文件行不自己造名字——它落在哪个文件夹里，就改那个文件夹（下面所有文件一起跟着变）。"""
        it = self._node(iid)
        if it is None or it['kind'] not in ('folder', 'file'):
            return
        if it['kind'] == 'folder' and it.get('flatten'):
            self.hint('这一层是容器，不并入目标文件夹；要改请改它下面的那一层', 'info')
            return
        new = self._safe_name(disp)
        if not new:
            return
        i = self._idx(iid)
        if it['kind'] == 'file':
            owner = self._owner_folder_iid(i)
            if owner is not None and owner != iid:
                # 这一格显示的就是那个文件夹的名字：改它 = 给它改名
                self._set_row_name(owner, new)
                return
            # 文件自己带一层文件夹（拍平的单文件行、散装文件）→ 改的就是这一层
            it['label'] = new
        else:
            old = it.get('name') or ''
            it['name'] = new
            if it.get('dst_override'):
                it['dst_override'] = os.path.join(
                    os.path.dirname(it['dst_override']), new)
            # 剧根这一层同时就是「归属剧名」，跟着改
            if normalize_key(old) == normalize_key(it.get('label') or ''):
                it['label'] = new
        self._rescan_after_edit()

    def _set_file_name(self, iid, name):
        """改「最终文件名」列：只动文件名"""
        it = self._node(iid)
        if it is None or it.get('kind') != 'file':
            return
        new = self._safe_name(name)
        if not new:
            return
        ext = os.path.splitext(os.path.basename(it.get('src') or ''))[1]
        if ext and not new.lower().endswith(ext.lower()):
            new += ext
        old_base = os.path.basename(it.get('src') or '')
        it['name'] = new
        it['rename'] = None if new == old_base else new
        if it.get('dst_override'):
            it['dst_override'] = os.path.join(
                os.path.dirname(it['dst_override']), new)
        self._rescan_after_edit()

    # ---------- 多行操作：目标文件夹名称 / 最终文件名 ----------

    def _row_item(self, iid):
        it = self._node(iid)
        return (it, None) if it is not None else (None, None)

    def _target_rows(self):
        """可以改「目标文件夹名称」的行：文件夹与文件，容器行除外"""
        return [iid for iid in self.org_tree.selection()
                if self._can_rename_target(iid)]

    def _menu_rows(self):
        """右键菜单能作用的行"""
        out = []
        for iid in self.org_tree.selection():
            it = self._node(iid)
            if it is not None and it.get('kind') in ('folder', 'file'):
                out.append(iid)
        return out

    def on_org_menu(self, event):
        iid = self.org_tree.identify_row(event.y)
        if not iid:
            return
        if iid not in self.org_tree.selection():
            self.org_tree.selection_set(iid)
        iids = self._menu_rows()
        if not iids:
            self.hint('选中的行里没有可修改的条目', 'info')
            return
        self._open_row_menu(iids, event.x_root, event.y_root)
        return 'break'

    def _close_row_menu(self):
        win = getattr(self, '_row_menu', None)
        self._row_menu = None
        if win is not None:
            try:
                win.destroy()
            except Exception:
                pass

    def _open_row_menu(self, iids, x_root, y_root):
        """右键面板：自绘小卡，输入条就长在面板里，跟主界面同一套配色。
        选中的是整包展开出来的子行时，只给「应用到最终文件名」。"""
        self._close_row_menu()
        iids = [i for i in iids if self.org_tree.exists(i)]
        if not iids:
            return
        parents = [i for i in iids if self._can_rename_target(i)]
        win = tk.Toplevel(self)
        win.withdraw()
        win.wm_overrideredirect(True)
        win.configure(bg='#D2DCE0')
        self._row_menu = win
        card = tk.Frame(win, bg='#FFFFFF')
        card.pack(fill='both', expand=True, padx=1, pady=1)
        entry = btn = tip = box = None
        if parents:
            top = tk.Frame(card, bg='#FFFFFF')
            top.pack(fill='x', padx=14, pady=(11, 0))
            tk.Label(top, text='目标文件夹名称', bg='#FFFFFF', fg=T['muted'],
                     font=(FONT, 9)).pack(side='left')
            tip = tk.Label(top, text=f'{len(parents)} 行', bg='#FFFFFF',
                           fg=T['muted'], font=(FONT, 9))
            tip.pack(side='right')

            row = tk.Frame(card, bg='#FFFFFF')
            row.pack(fill='x', padx=14, pady=(7, 11))
            btn = tk.Label(row, text='应用', bg=T['accent'], fg='#FFFFFF',
                           font=(FONT, 9, 'bold'), padx=16, pady=6, cursor='hand2')
            btn.pack(side='right', padx=(8, 0))
            box = tk.Frame(row, bg='#F7F9F9', highlightthickness=1,
                           highlightbackground='#D8E0E4')
            box.pack(side='left', fill='x', expand=True)
            entry = tk.Entry(box, font=(FONT, 10), relief='flat', bd=0, width=20,
                             bg='#F7F9F9', fg=T['text'], insertbackground=T['text'],
                             highlightthickness=0)
            entry.pack(fill='both', expand=True, padx=8, pady=5)
            labels = {self._folder_display(self._node(i) or {}, self._idx(i))
                      for i in parents}
            if len(labels) == 1:
                entry.insert(0, next(iter(labels)))

        tk.Frame(card, bg='#EDF1F3', height=1).pack(fill='x')
        act = tk.Frame(card, bg='#FFFFFF')
        act.pack(fill='x')
        a_lbl = tk.Label(act, text='应用到最终文件名', bg='#FFFFFF', fg=T['text'],
                         font=(FONT, 9), anchor='w')
        a_lbl.pack(side='left', padx=(14, 0), pady=10)
        a_arrow = tk.Label(act, text='›', bg='#FFFFFF', fg=T['muted'],
                           font=(FONT, 11))
        a_arrow.pack(side='right', padx=(0, 14))

        def hover(on):
            c = T['hover'] if on else '#FFFFFF'
            for w in (act, a_lbl, a_arrow):
                try:
                    w.config(bg=c)
                except Exception:
                    pass

        def border(color):
            try:
                box.config(highlightbackground=color)
            except Exception:
                pass

        def reset(_=None):
            tip.config(text=f'{len(parents)} 行', fg=T['muted'])
            border(T['accent'])

        def apply_name(_=None):
            name = self._safe_name(entry.get())
            if not name:
                tip.config(text='名称不能为空', fg=T['danger'])
                border(T['danger'])
                entry.focus_set()
                return
            self._close_row_menu()
            self._apply_folder_name(parents, name)

        def do_final(_=None):
            self._close_row_menu()
            self._apply_final_names(iids)

        for w in (act, a_lbl, a_arrow):
            w.bind('<Enter>', lambda e: hover(True))
            w.bind('<Leave>', lambda e: hover(False))
            w.bind('<Button-1>', do_final)
        act2 = a2_lbl = a2_arrow = None
        if len(iids) == 1:
            tk.Frame(card, bg='#EDF1F3', height=1).pack(fill='x')
            act2 = tk.Frame(card, bg='#FFFFFF')
            act2.pack(fill='x')
            a2_lbl = tk.Label(act2, text='编辑最终位置…', bg='#FFFFFF',
                              fg=T['text'], font=(FONT, 9), anchor='w')
            a2_lbl.pack(side='left', padx=(14, 0), pady=10)
            a2_arrow = tk.Label(act2, text='›', bg='#FFFFFF', fg=T['muted'],
                                font=(FONT, 11))
            a2_arrow.pack(side='right', padx=(0, 14))

            def hover2(on):
                c = T['hover'] if on else '#FFFFFF'
                for w in (act2, a2_lbl, a2_arrow):
                    try:
                        w.config(bg=c)
                    except Exception:
                        pass

            def do_edit_path(_=None):
                self._close_row_menu()
                self._edit_final_path(iids[0])

            for w in (act2, a2_lbl, a2_arrow):
                w.bind('<Enter>', lambda e: hover2(True))
                w.bind('<Leave>', lambda e: hover2(False))
                w.bind('<Button-1>', do_edit_path)
        if parents:
            btn.bind('<Enter>', lambda e: btn.config(bg=T['accent_dark']))
            btn.bind('<Leave>', lambda e: btn.config(bg=T['accent']))
            btn.bind('<Button-1>', apply_name)
            entry.bind('<Return>', apply_name)
            entry.bind('<Key>', reset)
            entry.bind('<Escape>', lambda e: self._close_row_menu())
            entry.bind('<FocusIn>', lambda e: border(T['accent']))
            entry.bind('<FocusOut>', lambda e: border('#D8E0E4'))

        win.update_idletasks()
        w, h = win.winfo_reqwidth(), win.winfo_reqheight()
        x = min(x_root, win.winfo_screenwidth() - w - 16)
        y = min(y_root, win.winfo_screenheight() - h - 56)
        win.geometry(f'+{max(0, x)}+{max(0, y)}')
        win.deiconify()
        win.lift()
        if entry is not None:
            entry.focus_force()
            entry.select_range(0, 'end')
        else:
            win.focus_force()

        # 点到别处就收起（不抢 grab，避免把主界面的点击吞掉）
        miss = {'n': 0}

        def watch():
            if getattr(self, '_row_menu', None) is not win:
                return
            try:
                f = self.focus_get()
                inside = f is not None and str(f).startswith(str(win))
            except Exception:
                inside = True
            miss['n'] = 0 if inside else miss['n'] + 1
            if miss['n'] >= 2:
                self._close_row_menu()
                return
            self.after(160, watch)
        self.after(320, watch)

    def _apply_folder_name(self, iids, name):
        name = self._safe_name(name)
        if not name:
            return 0
        n = 0
        for iid in list(iids):
            if self.org_tree.exists(iid):
                self._set_row_name(iid, name)
                n += 1
        if n:
            self.hint(f'{n} 行的目标文件夹名称已改成「{name}」', 'ok')
        return n

    def _apply_final_names(self, iids):
        """把「目标文件夹名称 + 集号」应用到最终文件名。
        选中文件夹（含整包、容器）时，连带它下面的所有视频一起改——
        改完文件夹名再一键应用，里面的文件名就都跟着这层走。"""
        targets, seen = [], set()
        for iid in iids:
            it = self._node(iid)
            if it is None:
                continue
            if it.get('kind') == 'file':
                if iid not in seen:
                    seen.add(iid)
                    targets.append(iid)
                continue
            if it.get('kind') == 'folder':
                for k in self._desc_indexes(self._idx(iid)):
                    kit = self.plan_items[k]
                    if kit.get('kind') != 'file':
                        continue
                    kid = str(k)
                    if kid not in seen:
                        seen.add(kid)
                        targets.append(kid)
        try:
            targets.sort(key=lambda x: int(x))     # 按清单里的先后顺序提示，别跳着排
        except (TypeError, ValueError):
            pass
        changes, skipped = [], 0
        for iid in targets:
            it = self._node(iid)
            if it is None:
                continue
            nm = self._make_final_name(it, self._idx(iid))
            cur = it.get('name') or os.path.basename(it.get('src') or '')
            if not nm:
                skipped += 1
                continue
            if nm != cur:
                changes.append((iid, cur, nm))
        if not changes:
            if not targets:
                why = ['选中的行里没有视频文件。']
            elif skipped >= len(targets):
                why = [f'选中的 {skipped} 个文件解析不出集数，没改名。']
            else:
                why = ['文件名已经和「目标文件夹名称 + 集号」一致，不用改。']
            self._confirm_sheet('应用到最终文件名', why, '知道了',
                                cancel_text=None, head=False)
            return
        changes, fixed = self._dedupe_final_names(changes)
        lines = [f'将把 {len(changes)} 个文件改成：', '']
        for _iid, cur, nm in changes:
            lines.append(f'{cur}  →  {nm}')
        if fixed:
            lines += ['', f'其中 {fixed} 个原本会重名（EP1-4 ①-④ 这种同一段被切开的），'
                          '已在名字后面补上原分段标记。']
        if skipped:
            lines += ['', f'有 {skipped} 个文件解析不出集数，保持原名不动。']
        if not self._confirm_sheet('应用到最终文件名', lines, '应用', head=False):
            return
        for iid, _cur, nm in changes:
            self._set_file_name(iid, nm)
        self.hint(f'已更新 {len(changes)} 个最终文件名', 'ok')

    def _edit_final(self, iid):
        """缓慢双击「最终文件名」→ 文件原地改名；文件夹则编辑完整最终位置。"""
        if not self.org_tree.exists(iid):
            return
        it = self._node(iid)
        if it is None or it.get('kind') not in ('folder', 'file'):
            return
        if it.get('kind') == 'folder':
            self._edit_final_path(iid)
            return
        bbox = self.org_tree.bbox(iid, '#4')
        if not bbox:
            return
        x, y, w, h = bbox
        cur = it.get('name') or os.path.basename(it.get('src') or '')
        stem, ext = os.path.splitext(cur)
        holder = tk.Frame(self.org_tree, bg=T['card'], highlightthickness=1,
                          highlightbackground=T['accent'])
        holder.place(x=x, y=y, width=max(w, 230), height=h)
        if ext:
            tk.Label(holder, text=ext, bg=T['card'], fg=T['muted'],
                     font=(FONT, 9)).pack(side='right', padx=(0, 6))
        entry = tk.Entry(holder, font=(FONT, 9), relief='flat', bd=0,
                         bg='#FFFFFF', fg=T['text'], highlightthickness=0)
        entry.pack(side='left', fill='both', expand=True, padx=(5, 0))
        entry.insert(0, stem)
        entry.focus_set()
        entry.select_range(0, 'end')
        done = {'v': False}

        def close(save):
            if done['v']:
                return
            done['v'] = True
            val = entry.get()
            try:
                holder.destroy()
            except Exception:
                pass
            if save:
                v = self._safe_name(val)
                if v and v != stem:
                    self._set_file_name(iid, v)

        entry.bind('<Return>', lambda e: close(True))
        entry.bind('<Escape>', lambda e: close(False))
        entry.bind('<FocusOut>', lambda e: close(True))

    def _edit_final_path(self, iid):
        """编辑完整最终位置：可以改前面的文件夹层，不再只改最后一层。"""
        it = self._node(iid)
        if it is None:
            return
        if it.get('kind') == 'folder' and it.get('flatten'):
            self.hint('容器不建夹，不能直接编辑最终位置；请编辑它下面的文件夹。')
            return
        cur = self._final_display(it, self._idx(iid))
        if cur in ('—', '（待指定）'):
            cur = ''
        new = simpledialog.askstring(
            '编辑最终位置',
            '输入目标库内的相对路径（文件夹行=文件夹，文件行=完整文件名）：',
            initialvalue=cur, parent=self)
        if new is None:
            return
        self._apply_dst_override(iid, new)

    def _apply_dst_override(self, iid, raw):
        """把用户输入的目标位置写到 dst_override；文件夹会带着子项一起走。"""
        it = self._node(iid)
        if it is None:
            return
        target = (self.target_var.get() or '').strip()
        if not target:
            self.hint('还没选目标文件夹。')
            return
        target = os.path.abspath(target)
        raw = (raw or '').strip().replace('/', '\\')
        if not raw:
            self.hint('路径不能为空。')
            return
        # 允许直接粘贴目标库里的绝对路径
        if os.path.isabs(raw):
            try:
                raw = os.path.relpath(raw, target)
            except ValueError:
                self.hint('路径必须在目标文件夹内。')
                return
        if raw in ('.', ''):
            abs_path = target
        else:
            norm = os.path.normpath(raw)
            if norm.startswith('..') or os.path.isabs(norm):
                self.hint('路径不能跑到目标文件夹外面。')
                return
            abs_path = os.path.abspath(os.path.join(target, norm))
        try:
            if os.path.commonpath([target, abs_path]).lower() != target.lower():
                self.hint('路径必须在目标文件夹内。')
                return
        except ValueError:
            self.hint('路径不合法。')
            return
        is_folder = it.get('kind') == 'folder'
        if not is_folder:
            base = os.path.basename(abs_path)
            if not base or not os.path.splitext(base)[1]:
                abs_path = os.path.join(abs_path, it.get('name') or '')
            new_base = os.path.basename(abs_path)
            old_base = os.path.basename(it.get('src') or '')
            it['name'] = new_base
            it['rename'] = None if new_base == old_base else new_base
        else:
            it['dst_override'] = abs_path
            it['name'] = os.path.basename(abs_path) or it.get('name')
            # 父层改了位置，子项原来的独立位置就不再生效，避免路径打架
            for k in self._desc_indexes(self._idx(iid)):
                if str(k) != str(self._idx(iid)):
                    self.plan_items[k].pop('dst_override', None)
        it['dst_override'] = abs_path
        self._rescan_after_edit()
        self.hint('最终位置已更新，点「执行整理」时按新位置走。', 'ok')

    def _exec_preview_lines(self, sel):
        """执行前的预览：一行一条「来源 → 落点」，不额外加说明文字"""
        target = (self.target_var.get() or '').strip()
        items = self.plan_items or []
        tops = [i for i in sel if 0 <= i < len(items)]
        lines = [f'将移动 {len(tops)} 项 → {target}']
        n_skip = sum(1 for it in items if it.get('status') == 'skip')
        if n_skip:
            lines.append(f'另有 {n_skip} 项已就位或目标同名，不会动')
        lines.append('')
        for i in tops[:300]:
            it = items[i]
            src = it.get('src') or ''
            base = os.path.basename(src.rstrip('\\/'))
            if it.get('kind') == 'folder' and it.get('flatten'):
                cb = self._container_base(i)
                dst = self._container_where(cb)[1] if cb else '—'
            else:
                dst = it.get('dst') or '—'
            lines.append(f'{base} → {dst}')
        if len(tops) > 300:
            lines.append(f'…等共 {len(tops)} 项')
        return lines

    def _no_exec_note(self):
        """点执行却没事可做时，别只闪一行小字：说清为什么"""
        items = self.plan_items
        if not items:
            self._confirm_sheet('还没有可整理的项', ['先点「生成预览」扫描来源文件夹。'],
                                '知道了', cancel_text=None, head=False)
            return
        ready = [i for i, it in enumerate(items)
                 if it['status'] == 'ready' and self.org_tree.exists(str(i))]
        if ready:
            self._confirm_sheet(
                '还没勾选', [f'清单里有 {len(ready)} 项可以移动，但一个都没勾。',
                         '在左侧勾选框里选要整理的项，再点「执行整理」。'],
                '知道了', cancel_text=None, head=False)
            return
        cnt = {}
        for it in items:
            note = it.get('note') or ''
            if it['status'] == 'done':
                note = '已搬迁'
            elif it['status'] == 'unassigned':
                note = '待指定名称'
            elif it['status'] == 'keep':
                note = '留原地'
            cnt[note or '跳过'] = cnt.get(note or '跳过', 0) + 1
        lines = [f'清单 {len(items)} 项里没有可移动的项。']
        if cnt:
            lines.append(' · '.join(f'{k} {v} 项' for k, v in cnt.items()))
        if all(it['status'] == 'done' for it in items):
            lines.append('都已经搬完了，要重做可以先在「历史整理记录」里回退。')
        else:
            lines.append('改一下目标文件夹名称或在来源里补文件，重新生成预览。')
        self._confirm_sheet('没有可整理的项', lines, '知道了',
                            cancel_text=None, head=False)

    def do_execute(self):
        self._close_undo_panel()
        tops = [i for i in self._top_selected()
                if 0 <= i < len(self.plan_items)
                and self.plan_items[i].get('status') == 'ready']
        if not tops:
            self._no_exec_note()
            return
        # 执行时要把整棵勾选树交给引擎：勾了文件夹，子孙也在 _checked 里，
        # 只传顶层会让「整包是否全勾」判成否，结果一层层递归下去什么都不搬（还报 0 失败）。
        sel = [i for i, it in enumerate(self.plan_items)
               if it.get('status') == 'ready' and i in self._checked_set()]
        if not self._confirm_sheet('开始整理', self._exec_preview_lines(tops),
                                   '开始整理', head=False, one_line=True):
            return
        sources = list(self.src_list.get(0, 'end'))
        target = self.target_var.get().strip()
        total = len(tops)
        self._exec_stop = threading.Event()
        self._show_exec_ui(total)

        def prog(text, frac):
            self.q.put(('progress', {'stage': '执行整理', 'text': text,
                                     'frac': frac}, None))

        def work():
            blocked = organize.check_space(self.plan_items, tops, target)
            if blocked:
                return {'blocked': blocked}
            rep = organize.execute_plan(self.plan_items, sel, '整理',
                                        progress=prog,
                                        should_stop=self._exec_stop.is_set)
            if not rep.get('cancelled') and self.cfg.get('cleanup_empty_dirs', True):
                rep['removed_dirs'] = organize.cleanup_empty_dirs(
                    sources, keep=list(sources) + [target])
            return rep

        self.set_busy(True, f'正在整理：共 {total} 项…')
        self.run_worker(work, self.after_execute)

    def _show_exec_ui(self, total):
        self.exec_prog.config(maximum=1000, value=0)
        self.exec_stop.config(text='停止')
        self.exec_stop.state(['!disabled'])
        if not self.exec_box.winfo_manager():
            self.exec_box.pack(side='right', padx=(0, 12))
        self.org_count.config(text=f'正在整理 0/{total}')
        self.status_lbl.config(text='正在检查目标盘空间…', fg=T['accent_dark'])

    def _hide_exec_ui(self):
        for w in (self.exec_box, self.org_prog):
            try:
                w.pack_forget()
            except Exception:
                pass

    def _stop_exec(self):
        ev = getattr(self, '_exec_stop', None)
        if ev is None or ev.is_set():
            return
        ev.set()
        try:
            self.exec_stop.config(text='正在停止…')
            self.exec_stop.state(['disabled'])
        except Exception:
            pass
        self.status_lbl.config(text='正在停止，当前文件处理完就结束…', fg=T['danger'])

    def after_execute(self, rep):
        self._hide_exec_ui()
        if rep.get('blocked'):
            self.org_count.config(text='未执行：目标盘空间不足')
            self._confirm_sheet('空间不足，没有开始整理', rep['blocked'],
                                '知道了', cancel_text=None, head=False)
            return
        if rep.get('error'):
            self.org_count.config(text='未执行：撤销清单不可写')
            self._confirm_sheet('没有开始整理', rep['error'],
                                '知道了', cancel_text=None, head=False)
            return
        if not rep['moved'] and not rep['skipped'] and not rep['failed'] \
                and not rep.get('cancelled'):
            # 一项都没动，又没报错：以前只留一个「成功 0，跳过 0，失败 0」，用户看不出发生了什么
            self.org_count.config(text='完成：0 项可搬（没有移动任何文件）')
            self._confirm_sheet('这次没有移动任何文件', [
                '勾选的内容都没有可落地的目标位置，所以什么都没动。',
                '',
                '常见原因：',
                '· 这些内容已经在目标位置了（说明列会写「已就位」）',
                '· 勾的是容器行（📂），它本身不建文件夹，里面也没有可搬的文件',
                '· 改过名称或目标库之后没重新生成预览',
                '',
                '点「生成预览」重新算一遍，看清「最终位置」列再执行。',
            ], '知道了', cancel_text=None, head=False)
            return
        extra = ''
        if rep.get('manifest_warning'):
            extra += '\n注意：' + rep['manifest_warning']
        if rep.get('cancelled'):
            extra += f'\n已按你的要求停止，还有 {rep.get("remaining", 0)} 项没处理。'
        if rep.get('manifest'):
            self.cfg['last_undo_manifest'] = rep['manifest']
            if not save_config(self.cfg):
                extra += '\n注意：回退入口未能写入配置，下次启动可能不记住。'
        self._mark_moved(rep)
        # 勾了 4 项、但其中一整包被拆成 6 个文件搬：用户视角就是「成功 4 项」
        ok_n = rep.get('items_done', len(rep['moved']))
        # 目标路径按「相对目标库」显示：绝对路径跟你放在哪台机器、哪个盘无关，
        # 一条条重复一长串盘符只会更难读
        _tgt = (self.target_var.get() or '').strip()
        moved_view = []
        for m in rep['moved']:
            m2 = dict(m)
            d = m2.get('dst') or ''
            if _tgt and d:
                try:
                    m2['dst'] = os.path.relpath(d, _tgt)
                except ValueError:
                    pass
            m2['src'] = self._rel_src_path(m2.get('src') or '')
            moved_view.append(m2)
        skip_view = [{'src': self._rel_src_path(s.get('src') or ''),
                      'reason': s.get('reason') or ''} for s in rep['skipped']]
        fail_view = [{'src': self._rel_src_path(s.get('src') or ''),
                      'reason': s.get('reason') or ''} for s in rep['failed']]
        text = format_report_brief('整理结果', moved_view, skip_view,
                                   fail_view, success_label='成功', extra=extra,
                                   success_n=ok_n)
        self._report_text = text
        if getattr(self, 'org_report', None) is not None:
            self.org_report.delete('1.0', 'end')
            self.org_report.insert('1.0', text)
        self._show_report(True)
        head = '已停止' if rep.get('cancelled') else '完成'
        self.org_count.config(text=f"{head}：成功 {ok_n}，跳过 {len(rep['skipped'])}，失败 {len(rep['failed'])}")
        self.toast(f"整理{head}：成功 {ok_n}，跳过 {len(rep['skipped'])}，失败 {len(rep['failed'])}", 'ok')

    def _restore_done_rows(self):
        """撤销后文件回来了，清单里「已搬迁」的行也回到可执行"""
        target = self.target_var.get().strip()
        items = self.plan_items or []
        changed = False
        for i, it in enumerate(items):
            if it.get('status') != 'done':
                continue
            if not os.path.exists(it.get('src') or ''):
                continue
            it['status'] = 'ready'
            it['note'] = '回退后待整理'
            changed = True
        if changed:
            self._checked = {i for i, it in enumerate(items)
                             if it.get('status') == 'ready'}
            self._render_tree(opened=self._open_srcs())
            self._update_org_pick()

    def after_undo(self, rep):
        self._restore_done_rows()
        extra = ''
        if rep.get('back'):
            self.cfg['last_undo_manifest'] = rep['back']
            if not save_config(self.cfg):
                extra += '\n注意：回退入口未能写入配置，下次启动可能不记住。'
        text = format_report_brief('回退结果', rep['restored'], rep['skipped'],
                                   rep['failed'], success_label='已还原', extra=extra)
        self._report_text = text
        if getattr(self, 'org_report', None) is not None:
            self.org_report.delete('1.0', 'end')
            self.org_report.insert('1.0', text)
        self._show_report(True)
        self.toast(f"回退完成：已还原 {len(rep['restored'])} 项", 'ok')
