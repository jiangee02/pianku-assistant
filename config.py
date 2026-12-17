# -*- coding: utf-8 -*-
"""片库整理助手：配置与默认规则"""
import json
import os
import shutil
import sys
import time

APP_NAME = "片库整理助手"
LEGACY_APP_NAME = "整理助手"   # 旧目录：首次启动时把配置/缓存迁过来


def app_dir():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def config_dir():
    base = os.getenv('APPDATA') or os.path.expanduser('~')
    d = os.path.join(base, APP_NAME)
    old = os.path.join(base, LEGACY_APP_NAME)
    try:
        if not os.path.exists(os.path.join(d, 'config.json')):
            os.makedirs(d, exist_ok=True)
            src = os.path.join(old, 'config.json')
            if os.path.isfile(src):
                shutil.copy2(src, os.path.join(d, 'config.json'))
        cache_new = os.path.join(d, 'cache')
        cache_old = os.path.join(old, 'cache', 'media_cache.json')
        if (not os.path.exists(os.path.join(cache_new, 'media_cache.json'))
                and os.path.isfile(cache_old)):
            os.makedirs(cache_new, exist_ok=True)
            shutil.copy2(cache_old, os.path.join(cache_new, 'media_cache.json'))
    except OSError:
        pass
    os.makedirs(d, exist_ok=True)
    return d


CONFIG_PATH = os.path.join(config_dir(), 'config.json')
LOG_DIR = os.path.join(config_dir(), 'logs')
UNDO_DIR = os.path.join(config_dir(), 'undo')

DEFAULT_TYPE_CATEGORIES = {
    "图片": ".jpg .jpeg .png .gif .webp .bmp .heic .tif .tiff .svg .ico",
    "文档": ".pdf .doc .docx .txt .md .rtf .wps .odt .epub .mobi .azw3 .caj",
    "表格": ".xls .xlsx .csv .et .ods",
    "演示": ".ppt .pptx .dps .odp",
    "视频": ".mp4 .mkv .avi .mov .wmv .flv .ts .m2ts .webm .m4v .rmvb .mpg .mpeg .3gp",
    "音频": ".mp3 .wav .flac .aac .m4a .ogg .wma .ape .m4r",
    "压缩包": ".zip .rar .7z .tar .gz .bz2 .cab .iso",
    "安装包": ".exe .msi .msix .appx",
    "字体": ".ttf .otf .ttc .fon",
    "种子": ".torrent",
}

DEFAULT_KEYWORD_RULES = []

DEFAULTS = {
    "type_categories": DEFAULT_TYPE_CATEGORIES,
    "keyword_rules": DEFAULT_KEYWORD_RULES,
    "noise_cn_override": None,
    "noise_en_override": None,
    "enable_frame_check": True,
    "enable_cross_check": True,
    "enable_same_check": True,
    "enable_global_check": True,
    "enable_pack_check": True,
    "cleanup_empty_dirs": True,
    "last_target_root": "",
    "last_scope": "",
    "last_sources": [],
    "last_undo_manifest": "",
}


LAST_LOAD_ISSUE = ''


def _backup_bad_config():
    """把读不出来的配置原样备份，避免下次保存把用户规则直接覆盖掉。返回备份文件名。"""
    stamp = time.strftime('%Y%m%d-%H%M%S')
    base = '%s.corrupt-%s' % (CONFIG_PATH, stamp)
    path = base + '.bak'
    k = 1
    while os.path.exists(path):
        path = '%s_%d.bak' % (base, k)
        k += 1
    try:
        shutil.copy2(CONFIG_PATH, path)
        return os.path.basename(path)
    except OSError:
        return ''


def load_issue():
    """最近一次 load_config 遇到的问题；正常返回空串。"""
    return LAST_LOAD_ISSUE


def load_config():
    global LAST_LOAD_ISSUE
    LAST_LOAD_ISSUE = ''
    cfg = json.loads(json.dumps(DEFAULTS, ensure_ascii=False))
    try:
        with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except FileNotFoundError:
        return cfg                      # 首次运行：正常用默认值，不备份不提示
    except Exception as e:
        bak = _backup_bad_config()
        LAST_LOAD_ISSUE = '配置文件读取失败（%s），本次使用默认设置' % e.__class__.__name__
        if bak:
            LAST_LOAD_ISSUE += '；原文件已备份为 %s' % bak
        return cfg
    if not isinstance(data, dict):
        bak = _backup_bad_config()
        LAST_LOAD_ISSUE = '配置文件内容不是有效设置，本次使用默认设置'
        if bak:
            LAST_LOAD_ISSUE += '；原文件已备份为 %s' % bak
        return cfg
    cfg.update(data)
    return cfg


def save_config(cfg):
    """原子写配置并返回是否成功；调用方不能不看结果就报「保存成功」。"""
    tmp = CONFIG_PATH + '.tmp'
    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, CONFIG_PATH)
        return True
    except Exception:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        return False


# 换机时该带走的只有规则类设置；last_* 是本机路径，不导出也不导入
PORTABLE_KEYS = ('type_categories', 'keyword_rules', 'noise_cn_override',
                 'noise_en_override', 'enable_frame_check',
                 'enable_cross_check', 'enable_same_check',
                 'enable_global_check', 'enable_pack_check',
                 'cleanup_empty_dirs')

# 这些是纯布尔开关，导入时只认 True/False
BOOL_KEYS = ('enable_frame_check', 'enable_cross_check', 'enable_same_check',
             'enable_global_check', 'enable_pack_check', 'cleanup_empty_dirs')


def read_config_file(path):
    """严格读取待导入配置，返回 (可用键值, 说明)；失败时键值为 None。"""
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except Exception as e:
        return None, f'无法读取文件：{e}'
    if not isinstance(data, dict):
        return None, '文件内容不是配置对象（应为 JSON 字典）'
    clean, notes = {}, []
    skipped = [k for k in data if k not in PORTABLE_KEYS]
    if skipped:
        notes.append(f'忽略 {len(skipped)} 个非规则字段（路径记录等不会跨机导入）')
    for k, v in data.items():
        if k not in PORTABLE_KEYS:
            continue
        if k == 'keyword_rules':
            ok = isinstance(v, list) and all(
                isinstance(r, dict) and isinstance(r.get('pattern'), str)
                and isinstance(r.get('target'), str) for r in v)
        elif k == 'type_categories':
            ok = isinstance(v, dict) and all(
                isinstance(a, str) and isinstance(b, str) for a, b in v.items())
        elif k.endswith('_override'):
            ok = v is None or (isinstance(v, list)
                               and all(isinstance(x, str) for x in v))
        elif k in BOOL_KEYS:
            ok = isinstance(v, bool)
        else:
            ok = False
        if ok:
            clean[k] = v
        else:
            notes.append(f'跳过类型不符的字段：{k}')
    if not clean:
        return None, '没有可用的规则设置'
    return clean, '；'.join(notes) if notes else '校验通过'


def write_config_file(path, cfg):
    """导出规则类配置，返回是否成功。"""
    try:
        with open(path, 'w', encoding='utf-8') as f:
            json.dump({k: cfg[k] for k in PORTABLE_KEYS if k in cfg},
                      f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False
