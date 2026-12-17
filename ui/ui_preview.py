# -*- coding: utf-8 -*-
"""UI 预览截图：注入假数据，抓三个标签页的截图供设计检查"""
import os
import sys

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from app import App, fmt_size, fmt_dur  # noqa: E402
from PIL import ImageGrab  # noqa: E402


def fake_items():
    return [
        {'kind': 'folder', 'src': r'E:\media\来源\示例合集 26部 完结合集\《示例剧集三》1~9集完结',
         'dst': r'E:\media\分类\示例剧集三\《示例剧集三》1~9集完结',
         'label': '示例剧集三', 'status': 'ready',
         'note': '整包归类 · 一致度 100%'},
        {'kind': 'folder', 'src': r'E:\media\来源\示例合集 26部 完结合集\示例剧集四 三季全合集',
         'dst': r'E:\media\分类\示例剧集四\示例剧集四 三季全合集',
         'label': '示例剧集四', 'status': 'ready',
         'note': '整包归类 · 一致度 100%'},
        {'kind': 'file', 'src': r'E:\media\来源\up主甲\示例剧集第03集.mp4',
         'dst': r'E:\media\分类\示例剧集\示例剧集第03集.mp4',
         'label': '示例剧集', 'status': 'ready', 'note': ''},
        {'kind': 'file', 'src': r'E:\media\来源\up主甲\999.mp4',
         'dst': None, 'label': '', 'status': 'unassigned',
         'note': '识别不出名称，双击此行可指定归属'},
        {'kind': 'file', 'src': r'E:\media\来源\单据模板.pdf',
         'dst': None, 'label': '未匹配', 'status': 'keep', 'note': '无匹配，留原地'},
        {'kind': 'info', 'src': r'E:\media\分类',
         'dst': None, 'label': '', 'status': 'skip', 'note': '目标库内部，跳过'},
    ]


def _mem(path, size, res, dur, reason='同一集、时长吻合（1分32秒），疑似转码重复'):
    return {'item': {'path': path, 'size': size, 'res': res, 'duration': dur,
                     'drama': ''},
            'is_keep': False, 'suggested': True, 'sel': True, 'reason': reason}


def _keep(path, size, res, dur):
    return {'item': {'path': path, 'size': size, 'res': res, 'duration': dur,
                     'drama': ''},
            'is_keep': True, 'suggested': False, 'sel': False,
            'reason': '保留'}


def fake_plan():
    groups = [
        {'desc': '示例剧集 第1集 · 确认',
         'members': [
             _keep(r'E:\media\分类\示例剧集\【4K高清】示例剧集 全100集\第01集.mp4',
                   367001600, '1920x1080', 92),
             _mem(r'E:\media\分类\示例剧集\示例剧集·完整版\01.mp4',
                  209715200, '1920x1080', 92)]},
        {'desc': '示例剧集B 第1集 · 高度疑似',
         'members': [
             _keep(r'E:\media\分类\示例剧集B\示例剧集B1_特别篇.mp4',
                   188743680, '1080x1920', 121),
             _mem(r'E:\media\分类\示例剧集B\示例剧集B1_特别篇(转码).mp4',
                  94371840, '720x1280', 121),
             {'item': {'path': r'E:\media\分类\示例剧集B\示例剧集B1_特别篇(低清).mp4',
                       'size': 52428800, 'res': '540x960', 'duration': 150, 'drama': ''},
              'is_keep': False, 'suggested': False, 'sel': False,
              'reason': '同一集编号但时长不符或信息缺失，请人工核对'}]},
    ]
    packs = [{'kind': 'pack',
              'path': r'E:\media\分类\示例剧集\示例剧集·完整版',
              'drama': '示例剧集', 'suggested': True, 'sel': True,
              'note': '全部 6 集被更优版本覆盖',
              'size': 1258291200}]
    return {'scope': r'E:\media\分类', 'files_scanned': 412,
            'groups': groups, 'pack_items': packs, 'total_reclaim': 2147483648}


a = App()
a.title('片库整理助手 · UI 预览')
a.attributes('-topmost', True)

SHOTS = [(0, 'ui_org.png'), (1, 'ui_ded.png'), (2, 'ui_set.png')]
state = {'idx': 0}


def snap(name):
    a.update_idletasks()
    a.update()
    x = a.winfo_rootx()
    y = a.winfo_rooty()
    w = a.winfo_width()
    h = a.winfo_height()
    img = ImageGrab.grab(bbox=(x - 1, y - 1, x + w + 1, y + h + 1))
    img.save(os.path.join(BASE, name))
    print('saved', name)


def run():
    i = state['idx']
    if i >= len(SHOTS):
        a.destroy()
        return
    tab_idx, name = SHOTS[i]
    a.select_tab(tab_idx)
    if tab_idx == 0:
        a.populate_org_tree(fake_items())
    elif tab_idx == 1:
        a.populate_dedup_tree(fake_plan())

    def do():
        snap(name)
        state['idx'] += 1
        a.after(300, run)

    a.after(500, do)


a.after(900, run)
a.mainloop()
print('UI PREVIEW DONE')
