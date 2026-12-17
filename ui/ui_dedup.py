# -*- coding: utf-8 -*-
"""查重清理页：扫描、结果树、勾选与删除。从 app.py 拆出的独立模块。"""
import os
import threading
import tkinter as tk
from tkinter import ttk, filedialog

from core import collate_zh
from core import dedup
from core import organize
from core.config import save_config
from .ui_theme import T, FONT, PROGRESS_SPAN

from .ui_widgets import box, fmt_size, fmt_dur, fmt_fps, open_in_explorer


class DedupMixin:
    def _build_dedup(self):
        f = self._flex_page(self.pages[1])
        panes = self._pane(f)
        self._ded_panes = panes
        step1 = ttk.Labelframe(panes, text=' ① 目标文件夹 ', style='Card.TLabelframe')
        panes.add(step1, minsize=88, stretch='never')
        inner = ttk.Frame(step1, style='Card.TFrame')
        inner.pack(fill='x', padx=14, pady=(8, 10))
        row1 = ttk.Frame(inner, style='Card.TFrame')
        row1.pack(fill='x')
        ttk.Label(row1, text='目标文件夹', style='Field.TLabel').pack(side='left')
        self.scope_var = tk.StringVar(
            value=self.cfg.get('last_scope') or self.cfg.get('last_target_root', ''))
        ttk.Entry(row1, textvariable=self.scope_var).pack(side='left', fill='x',
                                                          expand=True, padx=8)
        ttk.Button(row1, text='浏览…', command=self.browse_scope).pack(side='left')
        self.btn_dedscan = ttk.Button(row1, text='开始查重', command=self.do_dedup_scan,
                                      style='Primary.TButton')
        self.btn_dedscan.pack(side='left', padx=(10, 0))
        self.busy_buttons += [self.btn_dedscan]
        self.btn_dedstop = ttk.Button(row1, text='停止', command=self._stop_ded_scan,
                                      style='Ghost.TButton')
        self.btn_dedstop.pack(side='left', padx=(6, 0))
        self.btn_dedstop.state(['disabled'])

        step2 = ttk.Labelframe(panes, text=' ② 查重结果 ', style='Card.TLabelframe')
        panes.add(step2, minsize=150, stretch='always')
        tools = ttk.Frame(step2, style='Card.TFrame')
        tools.pack(fill='x', padx=12, pady=(6, 4))
        ttk.Label(tools, text='筛选', style='Muted.TLabel').pack(side='left')
        self.filter_var = tk.StringVar()
        ttk.Entry(tools, textvariable=self.filter_var, width=18).pack(side='left', padx=(6, 0))
        self.filter_var.trace_add('write', lambda *a: self._render_dedup_tree())
        self.ded_status = ttk.Label(tools, text='', style='Muted.TLabel')
        self.ded_status.pack(side='left', padx=(14, 0))
        self.ded_pick_lbl = tk.Label(tools, text='未勾选任何项', bg=T['chip_bg'],
                                     fg=T['chip_fg'], font=(FONT, 9, 'bold'),
                                     padx=10, pady=2)
        self.ded_pick_lbl.pack(side='right', padx=(0, 12))

        cols = ('path', 'size', 'res', 'fps', 'dur', 'note')
        treef = ttk.Frame(step2, style='Card.TFrame')
        treef.pack(fill='both', expand=True, padx=14, pady=4)
        self.dedup_tree = ttk.Treeview(treef, columns=cols, show='tree headings',
                                       height=4)
        heads = {'path': '剧名 / 文件夹 / 文件', 'size': '大小', 'res': '分辨率',
                 'fps': '帧率', 'dur': '时长', 'note': '说明'}
        widths = {'path': 370, 'size': 76, 'res': 74, 'fps': 56, 'dur': 72, 'note': 250}
        self._ded_heads = heads
        self._ded_sort = ('name', False)
        for c in cols:
            self.dedup_tree.heading(c, text=heads[c], anchor='w')
            self.dedup_tree.column(c, width=widths[c], anchor='w',
                                   stretch=(c in ('path', 'note')), minwidth=12)
        self.dedup_tree.heading('path', command=lambda: self.sort_dedup('name'))
        self.dedup_tree.heading('size', command=lambda: self.sort_dedup('size'))
        self._render_ded_heads()
        # 树列承载勾选：缩进由控件原生处理（已收到 14px/级），列可以拖到很窄
        self.dedup_tree.heading('#0', text='删除', anchor='w',
                                command=self.toggle_all_dedup)
        self.dedup_tree.column('#0', width=60, minwidth=12, stretch=False, anchor='w')
        sb = ttk.Scrollbar(treef, orient='vertical', command=self.dedup_tree.yview)
        self.dedup_tree.configure(yscrollcommand=sb.set)
        self.dedup_tree.pack(side='left', fill='both', expand=True)
        sb.pack(side='left', fill='y')
        self.dedup_tree.tag_configure('drama', background=T['warn_bg'],
                                      foreground=T['warn_fg'],
                                      font=(FONT, 10, 'bold'))
        self.dedup_tree.tag_configure('loc', foreground=T['text'])
        self.dedup_tree.tag_configure('file', foreground='#4B5563')
        self.dedup_tree.tag_configure('spacer', background='#FFFFFF',
                                      foreground='#FFFFFF')
        # 勾选列（#0）不参与隐藏，否则隐藏后没法再勾选；需要时直接把它拖窄
        self.ded_cols = [('path', '剧名 / 文件夹 / 文件'),
                         ('size', '大小'), ('res', '分辨率'), ('fps', '帧率'),
                         ('dur', '时长'), ('note', '说明')]
        saved = self.cfg.get('ded_cols')
        self.ded_col_vars = {}
        for cid, name in self.ded_cols:
            on = True if not saved else (cid in saved)
            self.ded_col_vars[cid] = tk.BooleanVar(value=on)
        self._apply_ded_cols()
        self.dedup_tree.bind('<Button-3>', self.on_dedup_header_menu)
        self.dedup_tree.bind('<Button-1>', self.on_dedup_click)
        self.dedup_tree.bind('<Double-1>', self.on_dedup_open)
        self.dedup_tree.bind('<Control-c>', lambda e: self._copy_rows(self.dedup_tree, self.ded_status))
        self.dedup_tree.bind('<space>', self._on_dedup_key)
        self.dedup_tree.bind('<Return>', self._on_dedup_key)
        # 没有横向滚动条：禁掉 Shift+滚轮的横向滚动，避免最左侧勾选列被推出视野
        self.dedup_tree.bind('<Shift-MouseWheel>', lambda e: 'break')
        dedbar = ttk.Frame(f, style='Card.TFrame')
        dedbar.pack(side='bottom', fill='x', padx=14, pady=(6, 10))
        self.ded_empty = None
        self.btn_cleanup = ttk.Button(dedbar, text='执行删除', command=self.do_cleanup,
                                      style='Danger.TButton')
        self.btn_cleanup.pack(side='right')
        self.busy_buttons += [self.btn_cleanup]
        self.prog_row = ttk.Frame(step2, style='Card.TFrame')
        self.prog_bar = ttk.Progressbar(self.prog_row, maximum=1, value=0)
        self.prog_bar.pack(side='left', fill='x', expand=True)
        self.prog_lbl = ttk.Label(self.prog_row, text='', width=32, style='Muted.TLabel')
        self.prog_lbl.pack(side='left', padx=10)

    def browse_scope(self):
        d = filedialog.askdirectory(title='选择要查重的文件夹')
        if d:
            self.scope_var.set(d)

    def do_dedup_scan(self):
        scope = self.scope_var.get().strip()
        if not scope or not os.path.isdir(scope):
            self.toast('请设置要查重的文件夹', 'warn')
            return
        # 开关统一在设置页；这里只读一次，避免跨线程访问 Tk 变量
        frame_on = bool(self.cfg.get('enable_frame_check', True))
        cross_on = bool(self.cfg.get('enable_cross_check', True))
        self.cfg.update({'enable_frame_check': frame_on,
                         'enable_cross_check': cross_on, 'last_scope': scope})
        if not save_config(self.cfg):
            self.toast('配置保存失败（不影响本次扫描）', 'warn')
        self.dedup_tree.delete(*self.dedup_tree.get_children())
        self.ded_rows = []
        self.ded_plan = None
        self._ded_frac = None
        self._update_pick_label()
        self.prog_row.pack(fill='x', padx=14, pady=(4, 0))
        self._ded_stop = threading.Event()
        try:
            self.btn_dedstop.config(text='停止')
            self.btn_dedstop.state(['!disabled'])
        except Exception:
            pass

        def work():
            return dedup.build_dedup_plan(
                scope, '清晰度最高', frame_on,
                bool(self.cfg.get('enable_pack_check', True)),
                self.post_progress, self._ded_stop.is_set, cross_on,
                enable_same=bool(self.cfg.get('enable_same_check', True)),
                enable_global=bool(self.cfg.get('enable_global_check', True)))

        self.set_busy(True, '正在查重扫描…')
        self.run_worker(work, self.populate_dedup_tree)

    def _stop_ded_scan(self):
        ev = getattr(self, '_ded_stop', None)
        if ev is None or ev.is_set():
            return
        ev.set()
        try:
            self.btn_dedstop.config(text='正在停止…')
            self.btn_dedstop.state(['disabled'])
        except Exception:
            pass
        self.toast('正在停止查重…', 'warn')

    def _on_dedup_key(self, event):
        iids = self.dedup_tree.selection()
        for iid in iids:
            if iid.startswith('sp'):
                continue
            row = next((r for r in self.ded_rows if r['iid'] == iid), None)
            if row and row['kind'] != 'drama':
                self._toggle_row(row)
        return 'break' 

    def populate_dedup_tree(self, plan):
        self._ded_stop = None
        try:
            self.btn_dedstop.config(text='停止')
            self.btn_dedstop.state(['disabled'])
        except Exception:
            pass
        if plan.get('cancelled'):
            self.ded_plan = None
            self.ded_rows = []
            self.dedup_tree.delete(*self.dedup_tree.get_children())
            self._update_pick_label()
            self.prog_row.pack_forget()
            self.toast('已停止查重，没有生成结果', 'warn')
            return
        self.ded_plan = plan
        self._ded_open_names = set()
        self._ded_sort = ('name', False)
        for d in plan.get('dramas') or []:
            d['sel'] = False
            for loc in d['locs']:
                loc['sel'] = False
                for f in loc['files']:
                    f['sel'] = False
            for f in d.get('loose') or []:
                f['sel'] = False
        self._sort_ded_plan('name', False)
        self._render_ded_heads()
        self.prog_row.pack_forget()
        if self.ded_empty is not None:
            self.ded_empty.pack_forget()
        self._render_dedup_tree()
        warns = []
        if plan.get('ffmpeg_ok') is False:
            warns.append('未检测到 ffprobe/ffmpeg，时长与画面比对不可用')
        if plan.get('scan_errors'):
            warns.append(f"{len(plan['scan_errors'])} 个目录或文件读不到，结果可能不完整")
        if warns:
            self.toast('查重完成，但：' + '；'.join(warns), 'warn')
        else:
            self.toast(f"查重完成：{len(plan.get('dramas') or [])} 部剧有重复", 'ok')

    def _render_dedup_tree(self):
        tree = self.dedup_tree
        tree.xview_moveto(0)
        tree.delete(*tree.get_children())
        self.ded_rows = []
        plan = self.ded_plan
        if not plan:
            self._update_pick_label()
            return
        kw = self.filter_var.get().strip().lower()

        def hit(*ss):
            return (not kw) or any(kw in (s or '').lower() for s in ss)

        for di, d in enumerate(plan.get('dramas') or []):
            all_hit = hit(d['name'])
            locs = [(li, loc) for li, loc in enumerate(d['locs'])
                    if all_hit or hit(loc['short'], loc['note'])
                    or any(hit(f['name']) for f in loc['files'])]
            loose = [(fi, f) for fi, f in enumerate(d.get('loose') or [])
                     if all_hit or hit(f['name'])]
            if not locs and not loose:
                continue
            diid = f'd{di}'
            open_now = bool(kw) or d['name'] in getattr(self, '_ded_open_names', set())
            tree.insert('', 'end', iid=diid, text='', open=open_now, tags=('drama',),
                        values=(d['name'], fmt_size(d['size']), '', '', '', d['note']))
            self.ded_rows.append({'iid': diid, 'kind': 'drama', 'di': di,
                                  'path': '', 'size': 0})
            for li, loc in locs:
                liid = f'{diid}l{li}'
                tree.insert(diid, 'end', iid=liid, text=box(loc['sel']), open=False,
                            tags=('loc',),
                            values=('\U0001F4C1 ' + loc['short'], fmt_size(loc['size']),
                                    '', '', '', loc['note']))
                self.ded_rows.append({'iid': liid, 'kind': 'loc', 'di': di, 'li': li,
                                      'path': loc['path'], 'size': loc['size'],
                                      'paths': loc['paths'], 'full': loc['full'],
                                      'count': loc.get('count', len(loc['files'])),
                                      'parent': diid})
                for fi, fr in enumerate(loc['files']):
                    fiid = f'{liid}f{fi}'
                    tree.insert(liid, 'end', iid=fiid, text=box(fr['sel']),
                                tags=('file',),
                                values=('          ' + fr['name'], fmt_size(fr['size']),
                                        fr['res'], fmt_fps(fr.get('fps')),
                                        fmt_dur(fr['duration']), fr['note']))
                    self.ded_rows.append({'iid': fiid, 'kind': 'file', 'di': di,
                                          'li': li, 'fi': fi, 'loose': False,
                                          'path': fr['path'], 'size': fr['size'],
                                          'parent': liid})
            for fi, fr in loose:
                xiid = f'{diid}x{fi}'
                tree.insert(diid, 'end', iid=xiid, text=box(fr['sel']), tags=('file',),
                            values=('\U0001F3AC ' + fr['name'], fmt_size(fr['size']),
                                    fr['res'], fmt_fps(fr.get('fps')),
                                    fmt_dur(fr['duration']), fr['note']))
                self.ded_rows.append({'iid': xiid, 'kind': 'file', 'di': di,
                                      'li': None, 'fi': fi, 'loose': True,
                                      'path': fr['path'], 'size': fr['size'],
                                      'parent': diid})
            # 剧与剧之间留一行空白：文件夹挨着展示，但不同剧仍要能一眼分开
            tree.insert('', 'end', iid=f'sp{di}', text='', tags=('spacer',),
                        values=('',) * 6)
        n_drama = len(plan.get('dramas') or [])
        txt = f"扫描 {plan['files_scanned']} 个视频 · {n_drama} 部剧有重复"
        if plan.get('ffmpeg_ok') is False:
            # 缺 ffmpeg 时跨剧/画面比对整段跳过，结果会少很多——
            # 不能只靠一闪而过的提示条，状态栏必须写明这次没查画面
            txt += ' · 未找到 ffmpeg/ffprobe，画面比对与跨剧比对未执行'
        if kw:
            txt += f' · 已按「{kw}」筛选'
        self.ded_status.config(text=txt)
        self._update_pick_label()

    def _cell(self, iid, on):
        if self.dedup_tree.exists(iid):
            self.dedup_tree.item(iid, text=box(on))

    def _file_of(self, row):
        d = self.ded_plan['dramas'][row['di']]
        if row.get('loose'):
            return d['loose'][row['fi']]
        return d['locs'][row['li']]['files'][row['fi']]

    def _set_loc_sel(self, row, on):
        """文件夹行：一次勾上/取消它下面列出的所有文件"""
        loc = self.ded_plan['dramas'][row['di']]['locs'][row['li']]
        loc['sel'] = on
        self._cell(row['iid'], on)
        for fi, fr in enumerate(loc['files']):
            fr['sel'] = on
            self._cell(f"{row['iid']}f{fi}", on)

    def _set_file_sel(self, row, on):
        fr = self._file_of(row)
        fr['sel'] = on
        self._cell(row['iid'], on)
        if row['li'] is None:
            return
        loc = self.ded_plan['dramas'][row['di']]['locs'][row['li']]
        all_on = bool(loc['files']) and all(f['sel'] for f in loc['files'])
        loc['sel'] = all_on
        self._cell(row['parent'], all_on)

    def _toggle_row(self, row):
        if row['kind'] == 'drama':
            iid = row['iid']
            self.dedup_tree.item(iid, open=not self.dedup_tree.item(iid, 'open'))
            return
        if row['kind'] == 'loc':
            loc = self.ded_plan['dramas'][row['di']]['locs'][row['li']]
            on = not (bool(loc['files']) and all(f['sel'] for f in loc['files']))
            self._set_loc_sel(row, on)
        else:
            fr = self._file_of(row)
            self._set_file_sel(row, not fr['sel'])
        self._update_pick_label()

    def on_dedup_click(self, event):
        tree = self.dedup_tree
        iid = tree.identify_row(event.y)
        if not iid or iid.startswith('sp'):
            return
        row = next((r for r in self.ded_rows if r['iid'] == iid), None)
        if not row:
            return
        region = tree.identify_region(event.x, event.y)
        if region != 'tree':
            return
        # 展开只认三角和双击：单击 = 选中 / 勾选，免得手一抖就开合
        if tree.identify_element(event.x, event.y) in ('Treeitem.indicator',
                                                       'Treeitem.disclosure'):
            return
        if row['kind'] == 'drama':
            return
        self._toggle_row(row)
        return 'break'

    def toggle_all_dedup(self):
        """表头「删除」：全部勾上 / 全部取消。
        文件夹行只有在「夹内所有视频都在重复列表里」时才整夹勾选，
        避免把夹里没列出来的视频一起删掉；其余情况只勾列出来的文件。"""
        plan = self.ded_plan
        if not plan:
            self.toast('还没有查重结果，先「开始查重」', 'info')
            return
        dirs0, files0, _ = self._ded_selection()
        on = (not dirs0) and (not files0)
        opened = self._open_ids()
        for d in plan['dramas']:
            for loc in d['locs']:
                loc['sel'] = bool(on) and loc.get('count', len(loc['files'])) <= len(loc['files'])
                for fr in loc['files']:
                    fr['sel'] = bool(on)
            for fr in d.get('loose') or []:
                fr['sel'] = bool(on)
        self._render_dedup_tree()
        # 全选/全不选不该把展开状态收起来
        for iid in opened:
            if self.dedup_tree.exists(iid):
                self.dedup_tree.item(iid, open=True)

    def _apply_ded_cols(self):
        """按勾选结果显示列；全都不选时至少留下勾选列，否则没法再操作"""
        cols = [c for c, _ in self.ded_cols if self.ded_col_vars[c].get()]
        if not cols:
            # 一列都不留会只剩勾选列，看不清内容；至少保留第一列
            cols = [self.ded_cols[0][0]]
            self.ded_col_vars[cols[0]].set(True)
        self.dedup_tree.configure(displaycolumns=tuple(cols))
        self.cfg['ded_cols'] = list(cols)

    def _show_all_ded_cols(self):
        for v in self.ded_col_vars.values():
            v.set(True)
        self._apply_ded_cols()

    def on_dedup_header_menu(self, event):
        """表头右键：选择要显示哪些列"""
        if self.dedup_tree.identify_region(event.x, event.y) != 'heading':
            return
        m = tk.Menu(self, tearoff=0)
        for cid, name in self.ded_cols:
            m.add_checkbutton(label=name, variable=self.ded_col_vars[cid],
                              command=self._apply_ded_cols)
        m.add_separator()
        m.add_command(label='全部显示', command=self._show_all_ded_cols)
        try:
            m.tk_popup(event.x_root, event.y_root)
        finally:
            m.grab_release()
        return 'break'

    def _render_ded_heads(self):
        key, rev = getattr(self, '_ded_sort', ('name', False))
        active = 'path' if key == 'name' else 'size'
        for c, txt in getattr(self, '_ded_heads', {}).items():
            arrow = (' ▼' if rev else ' ▲') if c == active else ''
            self.dedup_tree.heading(c, text=txt + arrow)

    def _drama_group(self, d):
        """黄色剧夹的“同一父目录”分组键：让同父目录下的重复剧夹挨着展示。"""
        parents = []
        for loc in (d.get('locs') or []):
            rel = (loc.get('rel') or '').strip()
            if not rel or rel == '(根目录)':
                parents.append('')
            else:
                parents.append(os.path.dirname(rel))
        return min(parents) if parents else ''

    def _dedup_link_roots(self, plan):
        """剧名 → 重复关系连通块代表：互为重复的剧（说明里写着“与某剧重复”）
        归到同一个代表名，排序时就能挨在一起展示。"""
        parent = {}

        def find(x):
            parent.setdefault(x, x)
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        for g in plan.get('groups') or []:
            names = []
            for m in g.get('members') or []:
                nm = (m.get('item') or {}).get('drama') or '(根目录)'
                if nm not in names:
                    names.append(nm)
            for nm in names[1:]:
                union(names[0], nm)

        comps = {}
        for nm in list(parent):
            comps.setdefault(find(nm), []).append(nm)
        root_of = {}
        for members in comps.values():
            rep = min(members, key=lambda s: collate_zh.sort_key(s))
            for nm in members:
                root_of[nm] = rep
        return root_of

    def _sort_ded_plan(self, key, rev):
        plan = self.ded_plan or {}

        def drama_folder_key(d):
            """按重复项所在文件夹的父目录排，让同一父目录下的黄色文件夹挨着。"""
            return collate_zh.sort_key(self._drama_group(d))

        if key == 'size':
            fkey = lambda f: (f.get('size') or 0)
            lkey = lambda l: (l.get('size') or 0)
            dkey = lambda d: (d.get('size') or 0)
        else:
            fkey = lambda f: (collate_zh.sort_key(f.get('name') or ''),
                              collate_zh.sort_key(f.get('path') or ''))
            lkey = lambda l: (collate_zh.sort_key(l.get('rel') or l.get('short') or ''),
                              collate_zh.sort_key(l.get('short') or ''))
            # 互为重复的剧先归成同一簇，簇内再按父目录/剧名排；
            # 这样「A 剧」和说明里指向的「B 剧」两个文件夹会紧挨着。
            links = self._dedup_link_roots(plan)
            cluster_min = {}
            for d in plan.get('dramas') or []:
                nm = d.get('name') or ''
                root = links.get(nm, nm)
                gk = drama_folder_key(d)
                cur = cluster_min.get(root)
                if cur is None or gk < cur:
                    cluster_min[root] = gk

            def dkey(d):
                nm = d.get('name') or ''
                root = links.get(nm, nm)
                return (cluster_min.get(root, drama_folder_key(d)),
                        collate_zh.sort_key(root),
                        drama_folder_key(d),
                        collate_zh.sort_key(nm))
        for d in plan.get('dramas') or []:
            for loc in d.get('locs') or []:
                loc['files'].sort(key=fkey, reverse=rev)
            (d.get('locs') or []).sort(key=lkey, reverse=rev)
            if d.get('loose'):
                d['loose'].sort(key=fkey, reverse=rev)
        (plan.get('dramas') or []).sort(key=dkey, reverse=rev)

    def sort_dedup(self, key='name'):
        """点表头排序：path=按文件名，size=按大小；再点同一列反向"""
        plan = self.ded_plan
        if not plan:
            return
        cur_key, cur_rev = getattr(self, '_ded_sort', (None, False)) or (None, False)
        rev = (cur_key == key) and (not cur_rev)
        self._ded_sort = (key, rev)
        # 记住哪些剧名是展开的，重建后原样恢复
        opened = set()
        for iid in self._open_ids():
            for row in self.ded_rows:
                if row['iid'] == iid and row['kind'] == 'drama':
                    opened.add(plan['dramas'][row['di']]['name'])
        self._ded_open_names = opened

        self._sort_ded_plan(key, rev)
        self._render_ded_heads()
        self._render_dedup_tree()

    def _open_ids(self):
        out, stack = set(), list(self.dedup_tree.get_children(''))
        while stack:
            iid = stack.pop()
            if self.dedup_tree.item(iid, 'open'):
                out.add(iid)
            stack.extend(self.dedup_tree.get_children(iid))
        return out

    def _ded_selection(self):
        """返回 (要删的文件夹, 要删的文件, 合计大小)；父夹已选中时子项不再重复计入"""
        plan = self.ded_plan or {}
        dirs, files, size = [], [], 0
        for d in plan.get('dramas') or []:
            for loc in d['locs']:
                if loc['sel']:
                    dirs.append(loc['path'])
                    size += loc['size']
                else:
                    for fr in loc['files']:
                        if fr['sel']:
                            files.append(fr['path'])
                            size += fr['size']
            for fr in d.get('loose') or []:
                if fr['sel']:
                    files.append(fr['path'])
                    size += fr['size']
        dirs = [p for p in dirs
                if not any(q != p and organize.is_within(q, p) for q in dirs)]
        files = [p for p in files
                 if not any(organize.is_within(q, p) for q in dirs)]
        return dirs, files, size

    def _update_pick_label(self):
        lbl = getattr(self, 'ded_pick_lbl', None)
        if lbl is None:
            return
        dirs, files, size = self._ded_selection()
        if not dirs and not files:
            lbl.config(text='未勾选任何项')
            return
        parts = []
        if dirs:
            parts.append(f'{len(dirs)} 个文件夹')
        if files:
            parts.append(f'{len(files)} 个文件')
        lbl.config(text='已勾选 ' + ' + '.join(parts) + f' · 约 {fmt_size(size)}')

    def on_dedup_open(self, event):
        """双击：剧名行展开/收起；文件夹行打开文件夹；文件行在文件夹中定位"""
        iid = self.dedup_tree.identify_row(event.y)
        if not iid or iid.startswith('sp'):
            return
        row = next((r for r in self.ded_rows if r['iid'] == iid), None)
        if not row:
            return
        if self.dedup_tree.identify_region(event.x, event.y) == 'tree' \
                and self.dedup_tree.identify_element(event.x, event.y) in (
                    'Treeitem.indicator', 'Treeitem.disclosure'):
            return          # 三角交给控件自己开合
        if row['kind'] == 'drama':
            # 双击剧名（黄条）：展开/收起都行，别只能开不能关
            self.dedup_tree.item(iid, open=not self.dedup_tree.item(iid, 'open'))
            return 'break'
        if self.dedup_tree.identify_region(event.x, event.y) == 'tree':
            return
        col = self.dedup_tree.identify_column(event.x)
        # 双击「说明」格：跳到说明里提到的那一份（可能隔着好几层文件夹，很难找）
        if col == '#6' and row['kind'] == 'file':
            fr = self._file_of(row)
            pp = fr.get('partner_path') or ''
            try:
                if not pp or not open_in_explorer(pp, select=True):
                    self.toast('这一行的说明里没有指向另一个仍存在的文件', 'info')
                    return 'break'
                self.toast('已定位到说明里提到的那一份', 'ok')
            except Exception as e:
                self.toast(f'打开失败：{e}', 'error')
            return 'break'
        try:
            if not open_in_explorer(row['path'], select=(row['kind'] == 'file')):
                self.toast('路径已不存在，可能已被移动或删除', 'warn')
                return 'break'
        except Exception as e:
            self.toast(f'打开失败：{e}', 'error')
        return 'break'

    def do_cleanup(self):
        self._close_undo_panel()
        plan = self.ded_plan or {}
        dirs, files, size = self._ded_selection()
        if not dirs and not files:
            self.toast('请先勾选要删除的文件夹或文件', 'info')
            return
        delete_set = set(files)
        for d in plan.get('dramas') or []:
            for loc in d['locs']:
                if loc['sel']:
                    delete_set.update(loc['paths'])
        lost_eps = []
        for g in plan.get('groups') or []:
            ms = [m['item']['path'] for m in g['members']]
            if ms and all(p in delete_set for p in ms):
                ep = g['members'][0]['item'].get('ep')
                if ep is not None and g.get('kind') == 'ep':
                    lost_eps.append(ep)
        lines = [f'将删除 {len(dirs)} 个文件夹、{len(files)} 个文件，共约 {fmt_size(size)}。', '']
        if dirs:
            lines.append('整个文件夹移入回收站：')
            for p in dirs[:6]:
                lines.append('  · ' + os.path.basename(p.rstrip('\\/')))
            if len(dirs) > 6:
                lines.append(f'  …等共 {len(dirs)} 个')
            lines.append('')
        if files:
            lines.append('文件：')
            for p in files[:6]:
                lines.append('  · ' + os.path.basename(p))
            if len(files) > 6:
                lines.append(f'  …等共 {len(files)} 个')
            lines.append('')
        if lost_eps:
            lines.append('⚠ 这些集的每一份都被勾选，删除后该集会完全消失：')
            lines.append('  ' + dedup._ep_text(lost_eps))
            lines.append('')
        lines.append('全部可在回收站还原。')
        if not self._confirm_sheet('移入回收站', lines, '移入回收站'):
            return
        paths = dirs + files
        self.set_busy(True, '正在移入回收站…')
        self.run_worker(lambda: dedup.execute_cleanup(paths, '查重清理'), self.after_cleanup)

    def after_cleanup(self, res):
        deleted, failed, log_ok = res
        if not log_ok:
            lines = ['文件已移入回收站，但清理日志没能写入。', '',
                     '原路径没有留存，建议现在复制保存：', '']
            lines += ['  · ' + p for p in deleted[:20]]
            if len(deleted) > 20:
                lines.append(f'  …等共 {len(deleted)} 项')
            self._confirm_sheet('清理日志写入失败', lines, '知道了',
                                cancel_text=None, head=False)
        if failed:
            self.toast(f'已删除 {len(deleted)} 项，失败 {len(failed)} 项', 'warn')
        else:
            self.toast(f'已移入回收站 {len(deleted)} 项，正在重新扫描…', 'ok')
        self.do_dedup_scan()

    # ================= 设置页 =================
