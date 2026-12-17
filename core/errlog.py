# -*- coding: utf-8 -*-
"""崩溃/异常落盘：后台线程的错不能只弹一下就没了，事后要能查。"""
import os
import time

from .config import LOG_DIR

def write_crash(text, where=''):
    """把异常写到 %APPDATA%\\片库整理助手\\logs\\crash.log，失败也不影响主流程"""
    crash_log = os.path.join(LOG_DIR, 'crash.log')
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        with open(crash_log, 'a', encoding='utf-8') as f:
            f.write(f'\n===== {time.strftime("%Y-%m-%d %H:%M:%S")} '
                    f'{where} =====\n{str(text).strip()}\n')
        return crash_log
    except Exception:
        return None
