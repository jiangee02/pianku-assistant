# -*- coding: utf-8 -*-
"""设置页：左侧分区导航 + 单区编辑 + 规则示例 + 缓存/历史入口。"""
import os
import re
import tkinter as tk
from tkinter import ttk, filedialog
from tkinter.scrolledtext import ScrolledText

from core import nameparse
from core import history
from core import fftools
from core import organize
from core.config import (save_config, CONFIG_PATH, LOG_DIR, UNDO_DIR,
                    read_config_file, write_config_file, PORTABLE_KEYS)
from .ui_theme import T, FONT
from .ui_widgets import fmt_size


class SettingsMixin:
    _SECTIONS = (
        ('general', '常规'),
        ('dedup', '查重选项'),
        ('types', '文件类型'),
        ('keywords', '关键词规则'),
        ('noise', '干扰词'),
        ('data', '数据与缓存'),
        ('about', '关于'),
    )

    def _build_settings(self):
        root = self._flex_page(self.pages[2])
        # 底部操作条先占位，保证「保存设置」永远可见
        bar = ttk.Frame(root, style='Card.TFrame')
        bar.pack(side='bottom', fill='x', padx=14, pady=(8, 8))
        tk.Frame(root, bg=T['line'], height=1).pack(side='bottom', fill='x',
                                                   padx=14)
        ttk.Button(bar, text='恢复默认', command=self.reset_settings,
                   style='Ghost.TButton').pack(side='left')
        ttk.Button(bar, text='导出配置', command=self.export_settings,
                   style='Ghost.TButton').pack(side='left', padx=(8, 0))
        ttk.Button(bar, text='导入配置', command=self.import_settings,
                   style='Ghost.TButton').pack(side='left', padx=(8, 0))
        ttk.Button(bar, text='保存设置', command=self.save_settings,
                   style='Primary.TButton').pack(side='right')

        body = ttk.Frame(root, style='Card.TFrame')
        body.pack(fill='both', expand=True, padx=14, pady=(10, 4))

        # ---- 左侧分区菜单 ----
        nav = tk.Frame(body, bg=T['card'], width=148)
        nav.pack(side='left', fill='y')
        nav.pack_propagate(False)
        ttk.Label(nav, text='设置', style='Section.TLabel').pack(
            anchor='w', padx=14, pady=(2, 10))
        self._nav_btns = {}
        for key, label in self._SECTIONS:
            btn = tk.Button(
                nav, text=label, command=lambda k=key: self._show_settings_section(k),
                bg=T['card'], fg=T['muted'], activebackground=T['hover'],
                activeforeground=T['text'], relief='flat', bd=0, anchor='w',
                padx=14, pady=7, font=(FONT, 10), cursor='hand2',
                highlightthickness=0)
            btn.pack(fill='x')
            btn.bind('<Enter>', lambda e, k=key: self._nav_hover(k, True))
            btn.bind('<Leave>', lambda e, k=key: self._nav_hover(k, False))
            self._nav_btns[key] = btn

        tk.Frame(body, bg=T['line'], width=1).pack(side='left', fill='y',
                                                   padx=(0, 16))
        self._settings_body = ttk.Frame(body, style='Card.TFrame')
        self._settings_body.pack(side='left', fill='both', expand=True)

        self._build_settings_sections()
        self.load_settings_texts()
        self._apply_cfg_to_vars()
        self._show_settings_section('general')

    # ---------- 分区 ----------

    def _new_section(self, key, title, desc):
        sec = ttk.Frame(self._settings_body, style='Card.TFrame')
        ttk.Label(sec, text=title, style='Section.TLabel').pack(anchor='w')
        ttk.Label(sec, text=desc, style='SectionHint.TLabel', wraplength=680,
                  justify='left').pack(anchor='w', pady=(4, 14))
        self._sections[key] = sec
        return sec

    def _show_settings_section(self, key):
        self._settings_section = key
        for k, btn in self._nav_btns.items():
            sel = (k == key)
            btn.configure(bg=T['sel'] if sel else T['card'],
                          fg=T['accent_dark'] if sel else T['muted'],
                          font=(FONT, 10, 'bold') if sel else (FONT, 10))
        for k, sec in self._sections.items():
            if k == key:
                sec.pack(fill='both', expand=True)
            else:
                sec.pack_forget()

    def _nav_hover(self, key, entering):
        if key == getattr(self, '_settings_section', None):
            return
        btn = self._nav_btns.get(key)
        if btn is not None:
            btn.configure(bg=T['hover'] if entering else T['card'])

    def _toggle(self, parent, var):
        """自绘开关：比系统勾选框更像“开/关”，避免小叉号看着像删除。"""
        cv = tk.Canvas(parent, width=42, height=24, bg=T['card'],
                       highlightthickness=0, cursor='hand2')
        on_color, off_color = T['accent'], T['line']

        def draw(*_args):
            on = bool(var.get())
            color = on_color if on else off_color
            cv.delete('all')
            cv.create_oval(1, 3, 21, 21, fill=color, outline='')
            cv.create_oval(21, 3, 41, 21, fill=color, outline='')
            cv.create_rectangle(11, 3, 31, 21, fill=color, outline='')
            x = 21 if on else 1
            cv.create_oval(x, 3, x + 18, 21, fill='#FFFFFF',
                           outline=T['border'])

        def click(_e=None):
            var.set(not var.get())

        cv.bind('<Button-1>', click)
        var.trace_add('write', lambda *_: draw())
        draw()
        return cv

    def _switch(self, parent, var, title, desc):
        row = tk.Frame(parent, bg=T['card'], cursor='hand2')
        row.pack(fill='x')
        left = tk.Frame(row, bg=T['card'], cursor='hand2')
        left.pack(side='left', fill='x', expand=True, padx=(0, 12), pady=9)
        t_lbl = tk.Label(left, text=title, bg=T['card'], fg=T['text'],
                         font=(FONT, 10, 'bold'), anchor='w', cursor='hand2')
        t_lbl.pack(fill='x')
        d_lbl = tk.Label(left, text=desc, bg=T['card'], fg=T['muted'],
                         font=(FONT, 8), anchor='w', justify='left',
                         cursor='hand2')
        d_lbl.pack(fill='x', pady=(2, 0))
        self._toggle(row, var).pack(side='right', padx=(0, 4), pady=9)

        def toggle(_e=None):
            var.set(not var.get())

        for w in (row, left, t_lbl, d_lbl):
            w.bind('<Button-1>', toggle)
        tk.Frame(parent, bg=T['line'], height=1).pack(fill='x')

    def _build_settings_sections(self):
        self._sections = {}

        # ---- 常规 ----
        sec = self._new_section('general', '常规', '影响整理流程的基础设置。')
        self.cleanup_var = tk.BooleanVar(value=True)
        self._switch(
            sec, self.cleanup_var, '整理完成后清理空文件夹',
            '删除整理后变空的来源子文件夹，不删除文件。')
        ttk.Label(sec, text='改动保存后，下一次操作生效。',
                  style='Hint.TLabel').pack(anchor='w', pady=(10, 0))

        # ---- 查重选项 ----
        sec = self._new_section(
            'dedup', '查重选项',
            '关闭会更快，但可能漏掉对应类型的重复。')
        if not hasattr(self, 'frame_var'):
            self.frame_var = tk.BooleanVar(value=True)
        if not hasattr(self, 'cross_var'):
            self.cross_var = tk.BooleanVar(value=True)
        self.same_var = tk.BooleanVar(value=True)
        self.global_var = tk.BooleanVar(value=True)
        self.pack_var = tk.BooleanVar(value=True)

        self._switch(sec, self.frame_var, '画面比对',
                     '抽帧确认同剧无集号、片头片尾被剪的重复。')
        self._switch(sec, self.cross_var, '跨剧比对',
                     '查不同剧名文件夹里的同一份内容，最耗时。')
        self._switch(sec, self.same_var, '同剧补漏',
                     '补查同剧里集号写法不同的重复。')
        self._switch(sec, self.global_var, '全库兜底',
                     '不看剧名和集号，全库再兜一层。')
        self._switch(sec, self.pack_var, '整包检测',
                     '识别整个文件夹是另一份的整包副本。')
        ttk.Label(sec, text='字节相同、同剧同集这类确定重复不受影响。',
                  style='Hint.TLabel').pack(anchor='w', pady=(10, 0))

        # ---- 文件类型 ----
        sec = self._new_section(
            'types', '文件类型', '一行一个分类，冒号后面写扩展名。')
        ttk.Label(sec, text='示例：\n视频: .mp4 .mkv .mov\n图片: .jpg .png .webp',
                  style='Hint.TLabel', justify='left').pack(anchor='w', pady=(0, 6))
        self.type_text = ScrolledText(
            sec, height=12, font=(FONT, 9), bg='#FFFFFF', fg=T['text'],
            relief='flat', highlightthickness=1,
            highlightbackground=T['border'])
        self.type_text.pack(fill='both', expand=True, pady=(0, 6))
        ttk.Label(sec,
                  text='· 冒号前是目标文件夹名，冒号后是扩展名。\n'
                       '· 多个扩展名用空格隔开；带不带点都可以。',
                  style='Hint.TLabel', justify='left').pack(anchor='w')

        # ---- 关键词规则 ----
        sec = self._new_section(
            'keywords', '关键词规则', '一行一个目标文件夹，匹配文件名后归过去。')
        ttk.Label(sec, text='示例：\n学习资料=课程|教程|讲义\n花絮=课程花絮|幕后',
                  style='Hint.TLabel', justify='left').pack(anchor='w', pady=(0, 6))
        self.kw_text = ScrolledText(
            sec, height=11, font=(FONT, 9), bg='#FFFFFF', fg=T['text'],
            relief='flat', highlightthickness=1,
            highlightbackground=T['border'])
        self.kw_text.pack(fill='both', expand=True, pady=(0, 6))
        ttk.Label(sec,
                  text='· 等号前是目标文件夹，等号后是要匹配的词。\n'
                       '· 一行一个目标；同一目标有多个词，用 | 隔开（全角｜也行）。\n'
                       '· 不区分大小写，包含即命中；同时命中多条时取匹配词最长的那条。\n'
                       '· 只匹配文件名，不匹配文件夹路径；没命中任何规则的文件进「其他」。',
                  style='Hint.TLabel', justify='left').pack(anchor='w')

        # ---- 干扰词 ----
        sec = self._new_section(
            'noise', '干扰词', '这些词会从文件名里清洗掉，不删除文件。')
        ttk.Label(sec, text='示例：\n4K\n高清\n未删减',
                  style='Hint.TLabel', justify='left').pack(anchor='w', pady=(0, 6))
        self.noise_text = ScrolledText(
            sec, height=9, font=(FONT, 9), bg='#FFFFFF', fg=T['text'],
            relief='flat', highlightthickness=1,
            highlightbackground=T['border'])
        self.noise_text.pack(fill='both', expand=True, pady=(0, 6))
        ttk.Label(sec, text='一行一个；只影响剧名/集号识别，不会改动文件名。',
                  style='Hint.TLabel').pack(anchor='w')

        # ---- 数据与缓存 ----
        sec = self._new_section(
            'data', '数据与缓存', '数据都在本机，不上传。')

        cache_box = ttk.Labelframe(sec, text=' 画面缓存 ', style='Card.TLabelframe')
        cache_box.pack(fill='x', pady=(0, 10))
        self.cache_path_lbl = ttk.Label(cache_box, text='', style='Muted.TLabel',
                                        wraplength=620, justify='left')
        self.cache_path_lbl.pack(anchor='w', padx=10, pady=(8, 2))
        self.cache_stat_lbl = ttk.Label(cache_box, text='', style='Muted.TLabel')
        self.cache_stat_lbl.pack(anchor='w', padx=10)
        row = ttk.Frame(cache_box, style='Card.TFrame')
        row.pack(anchor='w', padx=8, pady=(6, 2))
        ttk.Button(row, text='打开缓存目录', command=self.open_cache_dir,
                   style='Ghost.TButton').pack(side='left')
        ttk.Button(row, text='清空缓存', command=self.clear_cache,
                   style='Ghost.TButton').pack(side='left', padx=(8, 0))
        ttk.Label(cache_box,
                  text='成功缓存长期保留；失败记录 1 天。文件变化或手动清空后失效。',
                  style='Hint.TLabel', justify='left', wraplength=620).pack(
            anchor='w', padx=10, pady=(4, 8))

        hist_box = ttk.Labelframe(sec, text=' 日志与撤销 ', style='Card.TLabelframe')
        hist_box.pack(fill='x', pady=(0, 10))
        self.hist_stat_lbl = ttk.Label(hist_box, text='', style='Muted.TLabel')
        self.hist_stat_lbl.pack(anchor='w', padx=10, pady=(8, 2))
        hrow = ttk.Frame(hist_box, style='Card.TFrame')
        hrow.pack(anchor='w', padx=8, pady=(4, 8))
        ttk.Button(hrow, text='打开日志', command=self.open_logs,
                   style='Ghost.TButton').pack(side='left')
        ttk.Button(hrow, text='打开撤销目录', command=self.open_undo_dir,
                   style='Ghost.TButton').pack(side='left', padx=(8, 0))
        ttk.Button(hrow, text='清理历史', command=self.cleanup_history,
                   style='Ghost.TButton').pack(side='left', padx=(8, 0))

        cfg_box = ttk.Labelframe(sec, text=' 配置文件 ', style='Card.TLabelframe')
        cfg_box.pack(fill='x')
        ttk.Label(cfg_box, text=f'配置位置：{CONFIG_PATH}',
                  style='Muted.TLabel', wraplength=620, justify='left').pack(
            anchor='w', padx=10, pady=(8, 2))
        ttk.Label(cfg_box,
                  text='只导出规则和开关，不带本机路径。',
                  style='Hint.TLabel', justify='left', wraplength=620).pack(
            anchor='w', padx=10, pady=(0, 8))

        # ---- 关于 ----
        sec = self._new_section(
            'about', '关于', '本地离线，不上传文件。')
        ttk.Label(sec, text=f'版本：{getattr(self, "APP_VERSION", "")}',
                  style='Card.TLabel').pack(anchor='w', pady=(0, 6))
        ttk.Label(sec, text='查重删除会进 Windows 回收站。',
                  style='Hint.TLabel', wraplength=660, justify='left').pack(anchor='w')
        ttk.Label(sec, text=f'配置目录：{os.path.dirname(CONFIG_PATH)}',
                  style='Hint.TLabel', wraplength=660, justify='left').pack(
            anchor='w', pady=(6, 0))

    # ---------- 数据 / 缓存 ----------

    def _refresh_data_info(self):
        try:
            info = fftools.cache_info()
        except Exception:
            info = {'path': '', 'size': 0, 'probe': 0, 'frames': 0}
        if hasattr(self, 'cache_path_lbl'):
            self.cache_path_lbl.config(
                text=f"缓存文件：{info['path'] or '（暂不可用）'}")
            self.cache_stat_lbl.config(
                text=f"{fmt_size(info['size'])} · 时长记录 {info['probe']} 条 · "
                     f"画面记录 {info['frames']} 条")
        if hasattr(self, 'hist_stat_lbl'):
            n = history.counts()
            self.hist_stat_lbl.config(
                text=f"日志 {n['logs']} 个 · 撤销清单 {n['undo']} 条  |  "
                     f"日志：{LOG_DIR}")

    def open_cache_dir(self):
        try:
            p = fftools.cache_info().get('path') or ''
            d = os.path.dirname(p)
            if d:
                os.makedirs(d, exist_ok=True)
                os.startfile(d)
            else:
                self.toast('缓存目录暂不可用', 'warn')
        except Exception as e:
            self.toast(f'打开失败：{e}', 'error')

    def open_undo_dir(self):
        try:
            os.makedirs(UNDO_DIR, exist_ok=True)
            os.startfile(UNDO_DIR)
        except Exception as e:
            self.toast(f'打开失败：{e}', 'error')

    def clear_cache(self):
        lines = ['将删除全部时长/画面缓存，不会删除任何视频文件。',
                 '',
                 '下次查重会重新读时长、重新抽帧，首次扫描会明显变慢；',
                 '已经整理好的文件不受影响。']
        if not self._confirm_sheet('清空缓存', lines, '清空',
                                   cancel_text='取消', head=False):
            return
        try:
            fftools.clear_cache()
            self._refresh_data_info()
            self.toast('缓存已清空', 'ok')
        except Exception as e:
            self.toast(f'清空失败：{e}', 'error')

    # ---------- 读取 / 保存 ----------

    def _apply_cfg_to_vars(self):
        pairs = (
            ('frame_var', 'enable_frame_check'),
            ('cross_var', 'enable_cross_check'),
            ('same_var', 'enable_same_check'),
            ('global_var', 'enable_global_check'),
            ('pack_var', 'enable_pack_check'),
            ('cleanup_var', 'cleanup_empty_dirs'),
        )
        for attr, key in pairs:
            var = getattr(self, attr, None)
            if var is not None:
                var.set(bool(self.cfg.get(key, True)))

    def load_settings_texts(self):
        self.type_text.delete('1.0', 'end')
        for cat, exts in self.cfg.get('type_categories', {}).items():
            self.type_text.insert('end', f'{cat}: {exts}\n')
        self.kw_text.delete('1.0', 'end')
        self.kw_text.insert(
            'end', organize.format_keyword_lines(self.cfg.get('keyword_rules', [])))
        self.noise_text.delete('1.0', 'end')
        for w in nameparse.effective_cn():
            self.noise_text.insert('end', f'{w}\n')
        for w in nameparse.effective_en():
            self.noise_text.insert('end', f'{w}\n')

    def save_settings(self):
        cats = {}
        for line in self.type_text.get('1.0', 'end').splitlines():
            line = line.strip()
            if not line or ':' not in line:
                continue
            cat, exts = line.split(':', 1)
            exts = ' '.join(exts.replace(',', ' ').split())
            if cat.strip() and exts:
                cats[cat.strip()] = exts
        rules = organize.parse_keyword_lines(self.kw_text.get('1.0', 'end'))
        words = [l.strip() for l in self.noise_text.get('1.0', 'end').splitlines()
                 if l.strip()]
        cn = list(dict.fromkeys(w for w in words if not re.search(r'[A-Za-z]', w)))
        en = list(dict.fromkeys(w for w in words if re.search(r'[A-Za-z]', w)))
        self.cfg['type_categories'] = cats
        self.cfg['keyword_rules'] = rules
        self.cfg['noise_cn_override'] = cn
        self.cfg['noise_en_override'] = en
        self.cfg['enable_frame_check'] = bool(self.frame_var.get())
        self.cfg['enable_cross_check'] = bool(self.cross_var.get())
        self.cfg['enable_same_check'] = bool(self.same_var.get())
        self.cfg['enable_global_check'] = bool(self.global_var.get())
        self.cfg['enable_pack_check'] = bool(self.pack_var.get())
        self.cfg['cleanup_empty_dirs'] = bool(self.cleanup_var.get())
        nameparse.apply_noise_config(cn, en)
        if save_config(self.cfg):
            self.toast('设置已保存，下一次操作生效', 'ok')
        else:
            self.toast('设置保存失败：配置文件不可写，改动只在本次会话有效', 'error')

    def reset_settings(self):
        from core.config import DEFAULTS
        self.cfg['type_categories'] = dict(DEFAULTS['type_categories'])
        self.cfg['keyword_rules'] = []
        self.cfg['noise_cn_override'] = None
        self.cfg['noise_en_override'] = None
        for key in ('enable_frame_check', 'enable_cross_check',
                    'enable_same_check', 'enable_global_check',
                    'enable_pack_check', 'cleanup_empty_dirs'):
            self.cfg[key] = DEFAULTS[key]
        nameparse.apply_noise_config(None, None)
        ok = save_config(self.cfg)
        self.load_settings_texts()
        self._apply_cfg_to_vars()
        if ok:
            self.toast('已恢复默认设置', 'ok')
        else:
            self.toast('已恢复默认，但保存失败（只在本次会话有效）', 'error')

    # ---------- 导入 / 导出 ----------

    def export_settings(self):
        path = filedialog.asksaveasfilename(
            title='导出配置', defaultextension='.json',
            filetypes=[('配置文件', '*.json')],
            initialfile='片库整理助手配置.json')
        if not path:
            return
        if write_config_file(path, self.cfg):
            self.toast('配置已导出（只含规则和开关，不含本机路径）', 'ok')
        else:
            self.toast('导出失败：目标文件不可写', 'error')

    def import_settings(self):
        path = filedialog.askopenfilename(
            title='导入配置', filetypes=[('配置文件', '*.json'), ('所有文件', '*.*')])
        if not path:
            return
        clean, note = read_config_file(path)
        if clean is None:
            self.toast(f'导入失败：{note}', 'error')
            return
        lines = [f'将导入 {len(clean)} 项规则设置：',
                 '· ' + '、'.join(k for k in PORTABLE_KEYS if k in clean),
                 '', note,
                 '', '当前规则会被覆盖，本机路径记录保持不变。']
        if not self._confirm_sheet('导入配置', lines, '导入', head=False):
            return
        self.cfg.update(clean)
        self._apply_cfg_to_vars()
        nameparse.apply_noise_config(self.cfg.get('noise_cn_override'),
                                     self.cfg.get('noise_en_override'))
        self.load_settings_texts()
        if save_config(self.cfg):
            self.toast('配置已导入并保存，下一次操作生效', 'ok')
        else:
            self.toast('配置已导入，但保存失败（只在本次会话有效）', 'warn')
