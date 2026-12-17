# -*- coding: utf-8 -*-
"""设置页的历史数据入口：打开日志、先预览后清理旧日志/清单。"""
from core import history
from core.config import LOG_DIR, UNDO_DIR


class HistoryMixin:
    def cleanup_history(self):
        plan = history.preview()
        n_undo, n_log = len(plan['undo']), len(plan['logs'])
        if not n_undo and not n_log:
            self._confirm_sheet('没有需要清理的历史',
                                ['旧日志和旧整理记录都在保留范围内。'],
                                '知道了', cancel_text=None, head=False)
            return
        lines = [
            f'将清理 {n_undo + n_log} 个旧文件：日志 {n_log} 个、整理记录 {n_undo} 条。',
            '保留最近 40 条整理记录、90 天内的日志；crash.log 不会删。',
            '',
        ]
        examples = [('logs\\' + p.rsplit('\\', 1)[-1]) for p in plan['logs'][:6]]
        examples += [('undo\\' + p.rsplit('\\', 1)[-1]) for p in plan['undo'][:6]]
        lines += ['· ' + e for e in examples]
        total = n_undo + n_log
        if total > len(examples):
            lines.append(f'…等共 {total} 个')
        lines += ['', '旧文件会移入回收站；若回收站不可用，文件会被保留，不会永久删除。']
        if not self._confirm_sheet('清理历史', lines, '移入回收站', head=False):
            return
        res = history.cleanup(plan)
        if res['failed']:
            self.toast(f'已清理 {res["deleted"]} 个；{len(res["failed"])} 个未能移入回收站（已保留，未删除）', 'warn')
        else:
            self.toast(f'已把 {res["deleted"]} 个旧文件移入回收站', 'ok')
