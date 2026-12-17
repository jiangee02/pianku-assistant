# -*- coding: utf-8 -*-
"""查重清理：内容指纹 → 时长指纹 → 画面比对 + 整包覆盖检测 + 回收站删除"""
import ctypes
import hashlib
import os
import re
import time
import traceback
from collections import defaultdict
from ctypes import wintypes

from . import errlog
from . import fftools
from .nameparse import VIDEO_EXTS, clean_title, normalize_key
from .organize import is_within, write_log

TOLERANCE_SEC = 2.0        # 时长指纹容差（秒）
FRAME_MAX_DIST = 10        # 画面指纹汉明距离阈值（0-63，越小越像）
FRAME_DUR_GAP = 20.0       # 时长差超过这个数，就不再拿画面兜底（多半不是同一集）
FRAME_POINTS = 4           # 画面兜底时抽几帧
FRAME_NEED = 3             # 至少几帧对上才算画面一致

# 跨剧比对（不同剧名文件夹里的同一份内容）：候选先用时长窗口 + 体积比压到很小，
# 再抽一帧粗筛，最后 4 帧严格确认
# 实测：同一份内容，06.mp4 30,821 KB / 3:09，
# 另一部剧第六集.mp4 433,628 KB / 3:09 —— 时长完全相同，体积差 14 倍。
# 所以体积不能当筛子（0.02~50 形同不设限），只能靠时长。
#
# 时长窗口千万别再收窄：v2.50 曾收到 1.5s/0.5%，用户库「47 部剧有重复」
# 直接掉到「2 部」——大量跨剧副本差 2~5 秒（片头片尾被剪），全被挡掉了。
# 抽帧慢是这类场景的固有成本，宁可慢也不能漏；要快就用「跨剧」开关关掉。
CROSS_DUR_TOL = 0.999      # 跨剧严格比对：只比「显示到秒相同」的时长
                           # （播放器按整秒显示，272.94 与 272.18 都显示 4:32）
CROSS_DUR_PCT = 0.0
# 时长差几秒的副本（片头/片尾被剪）只做很便宜的封面核对，不做 4 帧严格比对
NEAR_DUR_TOL = 6.0
NEAR_DUR_PCT = 0.03
# 全库兜底层也只比「显示到秒相同」的时长
GLOBAL_DUR_TOL = 0.999
GLOBAL_DUR_PCT = 0.0
CROSS_SIZE_LO = 0.02       # 体积比几乎不设限：同内容不同画质可以差十几倍
CROSS_SIZE_HI = 50.0
CROSS_FRAME_DIST = 20      # 签名粗筛：中段那一帧的汉明距离（两份差几秒会错位一点，放宽）
CROSS_MAX_PAIRS = 60       # 严格比对最多做多少对（抽帧贵；多了只挑签名最像的）
# 时长一模一样（显示到秒相同）但画面没通过强校验：仍然列出来供人工核对，
# 不自动勾选。用于画幅/剪辑差异导致哈希距离偏大的同内容文件。
CROSS_WEAK_DIST = 24
CROSS_WEAK_DUR = 0.51
CROSS_WEAK_MAX = 30
CROSS_WEAK_NAME = 0.30      # 低置信还需要片名有重合，避免把同长度的无关短剧全列出来
CROSS_COVER_DIST = 10      # 封面/片头帧汉明距离
CROSS_COVER_MAX = 40       # 封面相同但严格校验未过的对，最多列多少组

# 弱提示（只靠「时长相同 / 片头帧相同」）：同一部剧的片头、同系列不同集都会撞上，
# 所以列出来之前必须再过一道「正片 30%/50%/70% 三帧」的确认（见 _weak_body_ok），
# 确认通过才提示；不通过的直接丢弃。
ENABLE_WEAK_HINTS = True

# 同剧补漏：同剧里因为「集号 vs 无集数」「区间 vs 区间」被分到不同桶、
# 前面所有阶段都碰不到的文件。只在同剧内部补，结果一律默认不勾。
SAME_MAX_PAIRS = 2000      # 最多配多少对候选
SAME_MAX_CHECK = 80        # 严格比对最多做多少对
SAME_MID_DIST = CROSS_FRAME_DIST
SAME_COVER_PAIRS = 150     # 同剧「封面相同」最多核对多少对（只比相同时长）
SAME_COVER_MAX = 30        # 同剧封面疑似最多列多少组

# 全库画面复核：不依赖剧名/集号，专门兜住被分桶漏掉的文件。
# 只比「显示到秒相同」的时长；中段帧距离 ≤24 才进入 4 帧确认。
# 确认：4 帧里 3 帧 ≤10；没过再看 1.5/5 秒两帧封面。结果一律默认不勾。
GLOBAL_MID_DIST = 24
GLOBAL_MAX_CHECK = 30      # 严格复核最多做多少对（按中段帧距离从近到远）
GLOBAL_MAX_GROUPS = 200    # 最多列多少组，避免刷屏
GLOBAL_COVER_MAX = 12


class ScanCancelled(Exception):
    """用户点了「停止查重」"""

_FRAME_CACHE = {}


# ---------- 扫描 ----------

def scan_videos(scope, progress=None, errors=None, should_stop=None):
    out = []
    files = []
    def on_err(e):
        if errors is not None:
            errors.append(getattr(e, 'filename', None) or str(e))
    for root, dirs, fs in os.walk(scope, onerror=on_err):
        if should_stop is not None and should_stop():
            break
        for f in sorted(fs):
            if os.path.splitext(f)[1].lower() in VIDEO_EXTS:
                files.append(os.path.join(root, f))
    for i, p in enumerate(files):
        if should_stop is not None and should_stop():
            break
        disp = _drama_of(p, scope)
        season, variant = _season_variant(p, scope)
        ep, rng, ep_end = extract_episode_safe(os.path.basename(p))
        try:
            st = os.stat(p)
            size, mtime = st.st_size, st.st_mtime
        except OSError:
            if errors is not None:
                errors.append(p)
            continue
        out.append({'path': p, 'size': size, 'mtime': mtime,
                    'drama_key': _key(disp), 'drama': disp,
                    'season': season, 'variant': variant, 'part': _part_of(p),
                    'episode': ep, 'range': rng, 'ep_end': ep_end,
                    'duration': None, 'width': 0, 'height': 0,
                    'fps': 0.0, 'hash': None})
        if progress and (i % 20 == 0 or i == len(files) - 1):
            progress(i + 1, len(files))
    return out


def extract_episode_safe(name):
    from .nameparse import extract_episode_full
    try:
        return extract_episode_full(name)
    except Exception:
        return None, False, None


def _drama_of(path, scope):
    """剧名归因：文件名里的标题最可靠；否则从直接父目录往上找第一个能解析出标题的层。
    不能只看相对路径第一段——中间多一层「新建文件夹 / 平台 / 剧场 / 批次」，
    会把所有剧串成同一部，进而按集号把不相干的内容判成重复。"""
    try:
        rel = os.path.relpath(path, scope)
    except ValueError:
        rel = path
    parts = rel.split(os.sep)
    for seg in (parts[-1],) + tuple(reversed(parts[:-1])):
        try:
            t = clean_title(seg)
        except Exception:
            continue
        if normalize_key(t):
            return t.strip()
    return ''


def _title_of(path):
    """文件自身的标题（用于判断两个文件是否同一部剧）：文件名优先，其次所在目录名。
    认不出时返回空串，调用方应当按「不确认重复」处理。"""
    try:
        t = clean_title(os.path.basename(path))
        k = normalize_key(t)
        if k:
            return k
        folder = os.path.basename(os.path.dirname(path).rstrip('\\/'))
        return normalize_key(clean_title(folder))
    except Exception:
        return ''


def _name_sim(pa, pb):
    """片名相似度（清洗后的字符二元组 Jaccard）；用于低置信候选去噪。"""
    try:
        ta = normalize_key(clean_title(os.path.basename(pa)))
        tb = normalize_key(clean_title(os.path.basename(pb)))
    except Exception:
        return 0.0
    if len(ta) < 2 or len(tb) < 2:
        return 0.0
    ga = {ta[i:i + 2] for i in range(len(ta) - 1)}
    gb = {tb[i:i + 2] for i in range(len(tb) - 1)}
    return len(ga & gb) / len(ga | gb)


def _key(disp):
    from .nameparse import clean_title, normalize_key
    try:
        return normalize_key(clean_title(disp)) if disp else ''
    except Exception:
        return ''


# ---------- 季 / 版本：判重复时必须区分 ----------
# clean_title 会把「第二季 / 第2季 / S02」整段洗掉，于是同一部剧的两季变成同一个
# drama_key，第1集对第1集、时长又接近，就被判成「转码重复」。
# 这里单独把季号和版本标记抽出来，作为归组的额外维度。

_CN_DIGIT = {'零': 0, '〇': 0, '一': 1, '二': 2, '三': 3, '四': 4, '五': 5,
             '六': 6, '七': 7, '八': 8, '九': 9, '十': 10}

_SEASON_CN = re.compile(r'第\s*([0-9]{1,2}|[一二三四五六七八九十]{1,3})\s*季')
_SEASON_EN = re.compile(r'(?<![A-Za-z0-9])S(?:eason)?\s*0*(\d{1,2})(?![0-9])',
                        re.I)


def _to_int(s):
    s = (s or '').strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    if s == '十':
        return 10
    if len(s) == 1:
        return _CN_DIGIT.get(s)
    if s.startswith('十'):
        return 10 + (_CN_DIGIT.get(s[1]) or 0)
    if s.endswith('十'):
        return (_CN_DIGIT.get(s[0]) or 0) * 10
    if '十' in s:
        a, _, b = s.partition('十')
        return (_CN_DIGIT.get(a) or 0) * 10 + (_CN_DIGIT.get(b) or 0)
    return None


def _season_of(text):
    """从一段文字里读季号：第二季 / 第2季 / S02 / Season 2。读不出返回 None"""
    s = text or ''
    m = _SEASON_CN.search(s)
    if m:
        v = _to_int(m.group(1))
        if v:
            return v
    m = _SEASON_EN.search(s)
    if m:
        try:
            return int(m.group(1))
        except (TypeError, ValueError):
            return None
    return None


# 只收「内容本身不同」的版本词；清晰度（4K/1080P/高清）不算，
# 否则同一集的高低码率永远判不出重复，查重就没用了
_VARIANT_RULES = (
    ('重置', ('重置', '重制', 'remaster')),
    ('新版', ('新版', '新修')),
    ('未删减', ('未删减', '无删减', '完整版', '导演剪辑', '导剪', '加长')),
)


def _variant_of(text):
    t = (text or '').lower()
    for tag, words in _VARIANT_RULES:
        for w in words:
            if w in t:
                return tag
    return ''


# 番外 / 花絮这类「非正片」：集号常从 1 开始，会和正片第1集撞在一起。
# 只从**文件名**取（不能看文件夹名——「1-8集完结+番外1-3集」这种夹子里正片也在里面）。
_PART_RULES = (
    ('番外', ('番外',)),
    ('花絮', ('花絮', '彩蛋', '特辑', '幕后', '片花', '先导', '预告')),
)


def _part_of(path):
    name = os.path.basename(path or '')
    for tag, words in _PART_RULES:
        for w in words:
            if w in name:
                return tag
    return ''


def _season_variant(path, scope):
    """文件名优先，其次逐层往上的目录名，取第一个能读出的季号 / 版本标记"""
    names = [os.path.basename(path)]
    try:
        parts = os.path.relpath(path, scope).split(os.sep)[:-1]
    except ValueError:
        parts = []
    names.extend(reversed(parts))
    season, variant = None, ''
    for n in names:
        if season is None:
            season = _season_of(n)
        if not variant:
            variant = _variant_of(n)
        if season is not None and variant:
            break
    return season, variant


def _dkey(f):
    """同一部剧的归组键：剧名 + 季 + 版本。
    季或版本不同 → 不算同一部剧，避免「第二季第1集」和「第三季第1集」被判重复。
    读不出季时记 0（季号从 1 起），这样 None 不会和 int 混在一起排序报错。"""
    return (f.get('drama_key') or '', f.get('season') or 0,
            f.get('variant') or '')


def file_hash(path):
    h = hashlib.sha256()
    try:
        with open(path, 'rb') as fh:
            while True:
                b = fh.read(4 * 1024 * 1024)
                if not b:
                    break
                h.update(b)
        return h.hexdigest()
    except Exception:
        return None


def sample_hash(path, size, chunk=1024 * 1024, points=8):
    """跨文件均匀取若干 1MB 片段做指纹（含头尾）：
    同样大小 + 同样首尾 + 同样采样段，几乎不可能是不同内容，
    但读取量只有整文件的 1/10 左右。"""
    h = hashlib.sha256()
    try:
        with open(path, 'rb') as fh:
            if not size or size <= chunk * points:
                while True:
                    b = fh.read(chunk)
                    if not b:
                        break
                    h.update(b)
                return h.hexdigest()
            step = max(chunk, (size - chunk) // max(1, points - 1))
            pos = 0
            for _ in range(points):
                fh.seek(min(pos, max(0, size - chunk)))
                h.update(fh.read(chunk))
                pos += step
        return h.hexdigest()
    except Exception:
        return None


def quick_hash(path, chunk=1024 * 1024):
    """首尾各读 1MB 的快速指纹：用于把同尺寸的大量候选项先筛一遍，
    只有快速指纹也相同的才需要整文件哈希（省掉绝大部分读取量）"""
    h = hashlib.sha256()
    try:
        with open(path, 'rb') as fh:
            h.update(fh.read(chunk))
            try:
                fh.seek(-chunk, os.SEEK_END)
                h.update(fh.read(chunk))
            except OSError:
                pass
        return h.hexdigest()
    except Exception:
        return None


def _frames(f):
    if f['path'] not in _FRAME_CACHE:
        _FRAME_CACHE[f['path']] = fftools.frame_hashes_cached(
            f['path'], f['duration'] or 0, 2)
    return _FRAME_CACHE[f['path']]


# ---------- 画面兜底：两份时长不同的同一集 ----------
# 同一集的两份常常差几秒（片头片尾被剪/多一段），时长指纹直接判否。
# 这时按「同样的绝对时刻」各抽几帧比画面；再假设多出来的那几秒在片头，错位再比一次。

_FRAME_AT_CACHE = {}
_FRAME_C169_CACHE = {}


def _hash_at(path, t):
    key = (path, round(float(t), 2))
    if key not in _FRAME_AT_CACHE:
        _FRAME_AT_CACHE[key] = fftools.frame_hash_at(path, t)
    return _FRAME_AT_CACHE[key]


def _hash_at_c169(path, t):
    key = (path, round(float(t), 2))
    if key not in _FRAME_C169_CACHE:
        _FRAME_C169_CACHE[key] = fftools.frame_hash_c169(path, t)
    return _FRAME_C169_CACHE[key]


def _frames_at(path, times, step=None, crop169=False):
    out = []
    get = _hash_at_c169 if crop169 else _hash_at
    for t in times:
        h = get(path, t)
        if h is not None:
            out.append(h)
        if step is not None:
            step()                 # 抽一帧就报一次，进度条别停在 0/N
    return out


def _match_count(hs1, hs2, max_dist):
    """hs1 每一帧去 hs2 里找最近的，命中多少帧"""
    hits = 0
    for h in hs1:
        if min(fftools.hamming(h, x) for x in hs2) <= max_dist:
            hits += 1
    return hits


def frames_aligned_same(pa, da, pb, db, max_dist=None, need=None, on_step=None,
                        dual_crop=False):
    """两份时长不同的视频是否「画面一致」：
    1) 按同样的绝对时刻（相对较短那份的 20/40/60/80%）各抽帧，直接比 —— 多出的时长在片尾时成立；
    2) 把长的那份整体往后挪 Δ 秒再比 —— 多出的时长在片头时成立。
    至少 need 帧对上才算一致。抽不出帧返回 None（判断不了）。
    dual_crop=True：全图对不上时，再按「居中裁成 16:9」比一次，
    用来兜底水印/画幅差异（21:9 与 16:9 这种）。
    on_step(done, total)：每抽一帧回调一次，用来驱动进度条（抽帧是这一步最慢的部分）。"""
    max_dist = FRAME_MAX_DIST if max_dist is None else max_dist
    need = FRAME_NEED if need is None else need
    try:
        da, db = float(da or 0), float(db or 0)
    except (TypeError, ValueError):
        return None
    base = min(da, db)
    if base < 10:                     # 太短的片子抽帧没意义
        return None
    steps = {'n': 0, 'total': FRAME_POINTS * (5 if dual_crop else 3)}

    def bump():
        steps['n'] += 1
        if on_step:
            on_step(min(steps['n'], steps['total']), steps['total'])

    def finish(v):
        if on_step:
            on_step(steps['total'], steps['total'])
        return v

    def crop_match(times_a, times_b):
        ca = _frames_at(pa, times_a, bump, crop169=True)
        cb = _frames_at(pb, times_b, bump, crop169=True)
        if len(ca) < need or len(cb) < need:
            return False
        return _match_count(ca, cb, max_dist) >= need

    ts = [base * f for f in (0.2, 0.4, 0.6, 0.8)][:FRAME_POINTS]
    fa, fb = _frames_at(pa, ts, bump), _frames_at(pb, ts, bump)
    if len(fa) < need or len(fb) < need:
        return finish(None)
    if _match_count(fa, fb, max_dist) >= need:
        return finish(True)
    if dual_crop and crop_match(ts, ts):
        return finish(True)
    d = abs(da - db)
    if d < 0.5:
        return finish(False)
    if da > db:
        long_t, short_t = [t + d for t in ts], ts
        fa2, fb2 = _frames_at(pa, long_t, bump), fb
    else:
        long_t, short_t = ts, [t + d for t in ts]
        fa2, fb2 = fa, _frames_at(pb, short_t, bump)
    if len(fa2) < need or len(fb2) < need:
        return finish(False)
    if _match_count(fa2, fb2, max_dist) >= need:
        return finish(True)
    if dual_crop and crop_match(long_t, short_t):
        return finish(True)
    return finish(False)


# ---------- 判定辅助 ----------

def pick_keep(members, rule):
    def k(f):
        res = f['width'] * f['height']
        if rule == '体积最大':
            return (f['size'], res, -f['mtime'])
        if rule == '最新优先':
            return (f['mtime'], res, f['size'])
        return (res, f['size'], -f['mtime'])  # 清晰度最高（同画质同大小时保留更早的原版）
    return max(members, key=k)


def cluster_by_duration(files, tol):
    """按时长聚类：与簇内**第一个**比较，避免链式漂移
    （60s→61s→62s… 一路串成一组，把不同集误判成重复）"""
    fs = sorted([f for f in files if f['duration']], key=lambda f: f['duration'])
    clusters = []
    for f in fs:
        if clusters and abs(f['duration'] - clusters[-1][0]['duration']) <= tol:
            clusters[-1].append(f)
        else:
            clusters.append([f])
    return [c for c in clusters if len(c) > 1]


def fmt_dur(s):
    if not s:
        return '未知'
    s = int(round(s))
    return f'{s}秒' if s < 60 else f'{s // 60}分{s % 60:02d}秒'


def _member(f, is_keep, suggested, reason):
    return {'item': {'path': f['path'], 'size': f.get('size') or 0,
                     'res': (f"{f.get('width')}x{f.get('height') or 0}"
                        if f.get('width') else '未知'),
                     'duration': f.get('duration') or 0,
                     'drama': f.get('drama') or '',
                     'ep': f.get('episode'),
                     'fps': f.get('fps') or 0,
                     'width': f.get('width') or 0,
                     'height': f.get('height') or 0,
                     'w': f.get('width') or 0, 'h': f.get('height') or 0},
            'is_keep': is_keep, 'suggested': suggested, 'reason': reason}


# ---------- 跨剧内容重复 ----------
# 同一份片子常被不同的人打包成不同的剧名和集数：一边是「剧名\第N集\剧名第N集.mp4」，
# 另一边是「剧名\11\01-04.mp4」。剧名不同 → 前面所有「按剧归组」的判定都碰不到一起，
# 只能靠「时长接近 + 体积接近 + 画面一致」认出来。
#
# 代价是要解码抽帧，所以先用「时长窗口 + 体积比」把候选对压到很小，
# 只有真的可能同源的文件才会去抽帧；抽帧结果走磁盘缓存，第二次扫描几乎不花时间。

def _prefetch_frames(pairs, prog, should_stop=None, stage='跨剧比对'):
    """把严格比对要用的帧并行抽好，后面串行判定就只剩查缓存。
    时刻公式必须和 frames_aligned_same 里的一致，否则缓存不命中、白抽一遍。"""
    from concurrent.futures import ThreadPoolExecutor
    tasks, seen = [], set()
    for a, b in pairs:
        try:
            da, db = float(a['duration'] or 0), float(b['duration'] or 0)
        except (TypeError, ValueError):
            continue
        base = min(da, db)
        if base < 10:
            continue
        ts = [base * f for f in (0.2, 0.4, 0.6, 0.8)][:FRAME_POINTS]
        times = list(ts)
        d = abs(da - db)
        if d >= 0.5:
            times += [t + d for t in ts]
        for p in (a['path'], b['path']):
            for t in times:
                k = (p, round(float(t), 2))
                if k in seen or k in _FRAME_AT_CACHE:
                    continue
                seen.add(k)
                tasks.append(k)
    total = len(tasks)
    if not total:
        return 0
    done = 0
    with ThreadPoolExecutor(max_workers=8) as ex:
        for _k, _h in ex.map(lambda k: (k, _hash_at(k[0], k[1])), tasks):
            done += 1
            if done % 4 == 0 or done == total:
                prog(done, total, stage,
                     stage + ' · 逐帧核对 %d/%d' % (done, total))
            if should_stop is not None and should_stop():
                break
    return total


def _weak_body_ok(a, b, max_dist=CROSS_FRAME_DIST, need=2):
    """弱候选的二次确认：片头/时长对上了还不够，正片 30%/50%/70% 也要对上。

    同一部剧每集的片头完全一样，只看 1.5s/5s 封面会把不同集误判成重复；
    这里跳过片头，在三处正片位置取帧，至少 need 帧相似才保留提示。"""
    base = min(a.get('duration') or 0, b.get('duration') or 0)
    if base < 10:
        return False
    hits = 0
    for frac in (0.3, 0.5, 0.7):
        t = base * frac
        ha = fftools.frame_hash_at(a['path'], t)
        hb = fftools.frame_hash_at(b['path'], t)
        if ha is None or hb is None:
            continue
        d = fftools.hamming(ha, hb)
        if d > max_dist:
            ca = fftools.frame_hash_c169(a['path'], t)
            cb = fftools.frame_hash_c169(b['path'], t)
            if ca is not None and cb is not None:
                d = min(d, fftools.hamming(ca, cb))
        if d <= max_dist:
            hits += 1
    return hits >= need


def find_cross_groups(files, keep_rule, prog, should_stop=None):
    """跨剧（不同剧名文件夹）的内容重复。返回 groups（kind='cross'，默认不勾）。

    做法：时长窗口内配对 → 每份抽「中段那一帧」当内容签名 → 签名接近才做 4 帧严格比对。
    中段帧按各自时长的 50% 取，两份差几秒时只错开 1~2 秒，正常镜头里画面不变；
    真要用它判重复还是得靠后面的 4 帧严格比对，签名只负责把明显不同的排除掉。"""
    pool = sorted((f for f in files if (f['duration'] or 0) >= 10),
                  key=lambda f: f['duration'])
    n = len(pool)
    if n < 2:
        return []
    keys = [f.get('drama_key') or '' for f in pool]

    # 1) 只给「窗口里真的有跨剧候选」的文件抽签名。
    #    以前这里只看「有没有别的剧」，短剧集长挤在一起时几乎人人都入选，
    #    预筛形同虚设（用户库 2683 个文件全部要抽帧）。体积比和番外同类
    #    这两条在配对阶段本来就有，提前到这里用，才能真正砍掉抽帧量。
    need_i = set()
    near_pairs = []
    for i in range(n):
        a = pool[i]
        da, sa = a['duration'], a['size'] or 0
        if not sa:
            continue
        lim = max(NEAR_DUR_TOL, da * NEAR_DUR_PCT)
        ki, pa = keys[i], a.get('part') or ''
        for j in range(i + 1, n):
            b = pool[j]
            if b['duration'] - da > lim:
                break
            if keys[j] == ki or (b.get('part') or '') != pa:
                continue
            sb = b['size'] or 0
            if not sb:
                continue
            r = sa / sb
            if not (CROSS_SIZE_LO <= r <= CROSS_SIZE_HI):
                continue
            if b['duration'] - da <= CROSS_DUR_TOL:
                need_i.add(i)
                need_i.add(j)
            elif len(near_pairs) < 120:
                near_pairs.append((a, b))
    if not need_i and not near_pairs:
        return []

    need = [{'path': pool[i]['path'], 'duration': pool[i]['duration']}
            for i in sorted(need_i)]
    sig = fftools.frame_mid_many(
        need,
        lambda d, t: prog(d, t, '跨剧比对', '跨剧比对 · 抽帧 %d/%d' % (d, t)),
        workers=8, should_stop=should_stop) if need else {}
    if should_stop is not None and should_stop():
        raise ScanCancelled()

    # 2) 窗口内配对 + 签名粗筛
    cand = []
    weak = []          # 时长显示相同、但签名距离略大的对，留作人工核对
    for i in sorted(need_i):
        a = pool[i]
        da, sa = a['duration'], a['size'] or 0
        if not sa:
            continue
        lim = max(CROSS_DUR_TOL, da * CROSS_DUR_PCT)
        ka, pa = keys[i], a.get('part') or ''
        ha = sig.get(a['path'])
        if ha is None:
            continue
        for j in range(i + 1, n):
            b = pool[j]
            if b['duration'] - da > lim:
                break
            if j not in need_i:
                continue
            if ka and ka == keys[j]:
                continue            # 同一部剧：前面的同剧同集判定已经管了
            if (b.get('part') or '') != pa:
                continue            # 番外/花絮 和正片不是同一份
            sb = b['size'] or 0
            if not sb:
                continue
            r = sa / sb
            if r < CROSS_SIZE_LO or r > CROSS_SIZE_HI:
                continue
            hb = sig.get(b['path'])
            if hb is None:
                continue
            dist = fftools.hamming(ha, hb)
            if dist <= CROSS_FRAME_DIST:
                cand.append((dist, a, b))
            elif (ENABLE_WEAK_HINTS and dist <= CROSS_WEAK_DIST
                  and abs((da or 0) - (b['duration'] or 0)) <= CROSS_WEAK_DUR
                  and _name_sim(a['path'], b['path']) >= CROSS_WEAK_NAME
                  and _weak_body_ok(a, b)):
                weak.append((dist, a, b))
    if not cand and not weak and not near_pairs:
        return []
    # 抽帧很贵：粗筛通过的对太多时只留最像的那一批（正常情况远到不了这个数）
    if len(cand) > CROSS_MAX_PAIRS:
        cand.sort(key=lambda x: x[0])
        cand = cand[:CROSS_MAX_PAIRS]

    # 3) 4 帧严格确认（允许片头/片尾偏移），确认过的用并查集并成一组，
    #    同一份内容散在三四个剧里只出一条
    by_path = {}
    for _d, a, b in cand:
        by_path[a['path']] = a
        by_path[b['path']] = b
    parent = {p: p for p in by_path}

    def find(x):
        r = x
        while parent[r] != r:
            r = parent[r]
        while parent[x] != r:
            parent[x], x = r, parent[x]
        return r

    def union(x, y):
        rx, ry = find(x), find(y)
        if rx != ry:
            parent[ry] = rx

    total = len(cand)
    cover_weak = []
    # 严格比对要抽的帧先并行抽好（帧多、串行抽会很慢），后面串行判定全部命中缓存
    _prefetch_frames([(a, b) for _d, a, b in cand], prog, should_stop)
    for i, (_dist, a, b) in enumerate(cand):
        if should_stop is not None and should_stop():
            raise ScanCancelled()
        nm = os.path.basename(b['path'])
        prog(i, total, '跨剧比对',
             '跨剧比对 %d/%d · %s' % (i + 1, total, nm))
        try:
            ok = frames_aligned_same(a['path'], a['duration'],
                                     b['path'], b['duration'], dual_crop=True)
        except Exception:
            ok = None
        if ok:
            union(a['path'], b['path'])
        elif ENABLE_WEAK_HINTS:
            # 严格 4 帧没过，但封面/片头帧一样：仍列出来供人工核对。
            # 对 13 秒片头差、不同剪辑这种情况，封面往往比中间帧更可靠。
            da_, db_ = a['duration'] or 0, b['duration'] or 0
            h1a = fftools.frame_hash_at(a['path'], 1.5)
            h1b = fftools.frame_hash_at(b['path'], 1.5)
            if (h1a is not None and h1b is not None
                    and fftools.hamming(h1a, h1b) <= CROSS_COVER_DIST):
                t2 = min(5.0, max(1.0, min(da_, db_) * 0.5))
                h2a = fftools.frame_hash_at(a['path'], t2)
                h2b = fftools.frame_hash_at(b['path'], t2)
                if (h2a is not None and h2b is not None
                        and fftools.hamming(h2a, h2b) <= CROSS_COVER_DIST
                        and _weak_body_ok(a, b)):
                    cover_weak.append((abs(da_ - db_), a, b))
    prog(total, total, '跨剧比对', '跨剧比对 完成')

    # 时长差几秒的对：只比 1.5 秒 / 5 秒两帧封面，不做 4 帧严格比对。
    # 这是「同长度优先」和「片头被剪」之间的折中：便宜，且仍能提示。
    for a, b in near_pairs:
        if not ENABLE_WEAK_HINTS:
            break
        da_, db_ = a['duration'] or 0, b['duration'] or 0
        h1a = fftools.frame_hash_at(a['path'], 1.5)
        h1b = fftools.frame_hash_at(b['path'], 1.5)
        if (h1a is None or h1b is None
                or fftools.hamming(h1a, h1b) > CROSS_COVER_DIST):
            continue
        t2 = min(5.0, max(1.0, min(da_, db_) * 0.5))
        h2a = fftools.frame_hash_at(a['path'], t2)
        h2b = fftools.frame_hash_at(b['path'], t2)
        if (h2a is not None and h2b is not None
                and fftools.hamming(h2a, h2b) <= CROSS_COVER_DIST):
            cover_weak.append((abs(da_ - db_), a, b))

    comp = defaultdict(list)
    for p, f in by_path.items():
        comp[find(p)].append(f)
    out = []
    for members in comp.values():
        if len(members) < 2:
            continue
        members.sort(key=lambda f: f['path'])
        keep = pick_keep(members, keep_rule)
        kd = keep['duration'] or 0
        mem_items = []
        for m in members:
            if m['path'] == keep['path']:
                mem_items.append(_member(m, True, False, '建议保留'))
                continue
            gap = abs((m['duration'] or 0) - kd)
            reason = ('画面一致（时长差 %.0f 秒），跨剧重复' % gap
                      if gap >= 1 else '画面一致，跨剧重复')
            mem_items.append(_member(m, False, False, reason))
        names = []
        for m in members:
            n = m.get('drama') or os.path.dirname(m['path'])
            if n and n not in names:
                names.append(n)
        out.append({'desc': '跨剧重复 · ' + ' / '.join(names[:3]),
                    'members': mem_items, 'kind': 'cross',
                    'drama': keep.get('drama') or '', 'episode': None})

    # 4) 时长显示相同、但画面签名没通过强校验的对：只提示，不勾选。
    #    用户明确要求「时间一模一样就要查」，哪怕名字/画幅不同。
    #    （默认关闭：同系列不同集经常时长相同，误报多。）
    strong_paths = {mi['item']['path'] for g in out for mi in g['members']}
    weak = [w for w in weak
            if w[1]['path'] not in strong_paths and w[2]['path'] not in strong_paths]
    if ENABLE_WEAK_HINTS and weak:
        weak.sort(key=lambda x: x[0])
        weak = weak[:CROSS_WEAK_MAX]
        wby = {}
        for _d, a, b in weak:
            wby[a['path']] = a
            wby[b['path']] = b
        wparent = {p: p for p in wby}

        def wfind(x):
            r = x
            while wparent[r] != r:
                r = wparent[r]
            while wparent[x] != r:
                wparent[x], x = r, wparent[x]
            return r

        def wunion(x, y):
            rx, ry = wfind(x), wfind(y)
            if rx != ry:
                wparent[ry] = rx

        for _d, a, b in weak:
            wunion(a['path'], b['path'])
        wcomp = defaultdict(list)
        for p, f in wby.items():
            wcomp[wfind(p)].append(f)
        for members in wcomp.values():
            if len(members) < 2:
                continue
            members.sort(key=lambda f: f['path'])
            keep = pick_keep(members, keep_rule)
            kd = keep['duration'] or 0
            mem_items = []
            for m in members:
                if m['path'] == keep['path']:
                    mem_items.append(_member(m, True, False, '建议保留'))
                    continue
                gap = abs((m['duration'] or 0) - kd)
                reason = ('时长完全相同（差 %.2f 秒），画面相似度不足，需人工核对' % gap
                          if gap < 0.05 else
                          '时长几乎相同（差 %.2f 秒），画面相似度不足，需人工核对' % gap)
                mem_items.append(_member(m, False, False, reason))
            names = []
            for m in members:
                n = m.get('drama') or os.path.dirname(m['path'])
                if n and n not in names:
                    names.append(n)
            out.append({'desc': '跨剧疑似 · ' + ' / '.join(names[:3]) + ' · 时长相同',
                        'members': mem_items, 'kind': 'cross',
                        'drama': keep.get('drama') or '', 'episode': None})

    # 5) 封面/片头帧相同、但 4 帧严格校验没过的对：只提示，不勾选。
    seen = {mi['item']['path'] for g in out for mi in g['members']}
    cover_weak = [c for c in cover_weak
                  if c[1]['path'] not in seen and c[2]['path'] not in seen]
    if ENABLE_WEAK_HINTS and cover_weak:
        cover_weak.sort(key=lambda x: x[0])
        cover_weak = cover_weak[:CROSS_COVER_MAX]
        cby = {}
        for _d, a, b in cover_weak:
            cby[a['path']] = a
            cby[b['path']] = b
        cparent = {p: p for p in cby}

        def cfind(x):
            r = x
            while cparent[r] != r:
                r = cparent[r]
            while cparent[x] != r:
                cparent[x], x = r, cparent[x]
            return r

        def cunion(x, y):
            rx, ry = cfind(x), cfind(y)
            if rx != ry:
                cparent[ry] = rx

        for _d, a, b in cover_weak:
            cunion(a['path'], b['path'])
        ccomp = defaultdict(list)
        for p, f in cby.items():
            ccomp[cfind(p)].append(f)
        for members in ccomp.values():
            if len(members) < 2:
                continue
            members.sort(key=lambda f: f['path'])
            keep = pick_keep(members, keep_rule)
            kd = keep['duration'] or 0
            mem_items = []
            for m in members:
                if m['path'] == keep['path']:
                    mem_items.append(_member(m, True, False, '建议保留'))
                    continue
                gap = abs((m['duration'] or 0) - kd)
                reason = ('封面/片头帧相同，时长差 %.1f 秒，需人工核对' % gap
                          if gap >= 0.05 else
                          '封面/片头帧相同，时长相同，需人工核对')
                mem_items.append(_member(m, False, False, reason))
            names = []
            for m in members:
                n = m.get('drama') or os.path.dirname(m['path'])
                if n and n not in names:
                    names.append(n)
            out.append({'desc': '封面疑似相同 · ' + ' / '.join(names[:3]) + ' · 需人工核对',
                        'members': mem_items, 'kind': 'cross',
                        'drama': keep.get('drama') or '', 'episode': None})
    return out


def find_same_drama_groups(files, in_group, keep_rule, prog, should_stop=None):
    """同剧补漏：同剧里因集号/区间/无集数被分到不同桶、前面所有阶段都碰不到的文件。
    时长 ±2 秒配对 → 中段帧粗筛 → 4 帧严格确认（含水印/画幅中心裁切兜底）。
    结果一律 suggested=False，交给人工确认。"""
    pool = [f for f in files
            if f.get('drama_key') and (f['duration'] or 0) >= 10]
    by_drama = defaultdict(list)
    for f in pool:
        by_drama[f['drama_key']].append(f)

    pairs = []
    for _dk, fs in by_drama.items():
        fs.sort(key=lambda f: f['duration'])
        for i in range(len(fs)):
            a = fs[i]
            for j in range(i + 1, len(fs)):
                b = fs[j]
                if b['duration'] - a['duration'] > GLOBAL_DUR_TOL:
                    break
                if (a.get('variant') or '') != (b.get('variant') or ''):
                    continue
                if (a.get('part') or '') != (b.get('part') or ''):
                    continue
                # 两份都没有集号：归「无集数」阶段管，不在这里重复
                if (a['episode'] is None and not a['range']
                        and b['episode'] is None and not b['range']):
                    continue
                pairs.append((a, b))
                if len(pairs) >= SAME_MAX_PAIRS:
                    break
            if len(pairs) >= SAME_MAX_PAIRS:
                break
        if len(pairs) >= SAME_MAX_PAIRS:
            break
    uniq = {}
    for a, b in pairs:
        uniq[a['path']] = a
        uniq[b['path']] = b
    sig = fftools.frame_mid_many(
        [{'path': f['path'], 'duration': f['duration']} for f in uniq.values()],
        lambda d, t: prog(d, t, '同剧补漏比对',
                          '同剧补漏比对 · 抽帧 %d/%d' % (d, t)),
        workers=8, should_stop=should_stop) if uniq else {}
    if should_stop is not None and should_stop():
        raise ScanCancelled()

    cand = []
    for a, b in pairs:
        ha, hb = sig.get(a['path']), sig.get(b['path'])
        if ha is None or hb is None:
            continue
        dist = fftools.hamming(ha, hb)
        if dist > SAME_MID_DIST:
            # 全图中段帧不像时，再看“居中 16:9”：水印/画幅差异会被抹平
            ca = fftools.frame_hash_c169(a['path'], (a['duration'] or 0) * 0.5)
            cb = fftools.frame_hash_c169(b['path'], (b['duration'] or 0) * 0.5)
            if ca is None or cb is None:
                continue
            dist = fftools.hamming(ca, cb)
            if dist > SAME_MID_DIST:
                continue
        cand.append((dist, a, b))
    cand.sort(key=lambda x: x[0])
    cand = cand[:SAME_MAX_CHECK]

    by_path = {}
    for _d, a, b in cand:
        by_path[a['path']] = a
        by_path[b['path']] = b
    parent = {p: p for p in by_path}

    def find(x):
        r = x
        while parent[r] != r:
            r = parent[r]
        while parent[x] != r:
            parent[x], x = r, parent[x]
        return r

    def union(x, y):
        rx, ry = find(x), find(y)
        if rx != ry:
            parent[ry] = rx

    total = len(cand)
    for i, (_d, a, b) in enumerate(cand):
        if should_stop is not None and should_stop():
            raise ScanCancelled()
        prog(i, total, '同剧补漏比对',
             '同剧补漏比对 %d/%d · %s' % (i + 1, total, os.path.basename(b['path'])))
        try:
            ok = frames_aligned_same(a['path'], a['duration'],
                                     b['path'], b['duration'], dual_crop=True)
        except Exception:
            ok = None
        if ok:
            union(a['path'], b['path'])
    prog(total, total, '同剧补漏比对', '同剧补漏比对 完成')

    comp = defaultdict(list)
    for p, f in by_path.items():
        comp[find(p)].append(f)
    out = []
    for members in comp.values():
        if len(members) < 2:
            continue
        members.sort(key=lambda f: f['path'])
        keep = pick_keep(members, keep_rule)
        kd = keep['duration'] or 0
        mem_items = []
        for m in members:
            if m['path'] == keep['path']:
                mem_items.append(_member(m, True, False, '建议保留'))
                continue
            gap = abs((m['duration'] or 0) - kd)
            reason = ('画面一致（时长差 %.0f 秒），集号/命名不同，需人工确认' % gap
                      if gap >= 1 else '画面一致，集号/命名不同，需人工确认')
            mem_items.append(_member(m, False, False, reason))
        name = members[0].get('drama') or members[0].get('drama_key') or ''
        out.append({'desc': name + ' · 同剧不同集号/命名 · 疑似',
                    'members': mem_items, 'kind': 'same',
                    'drama': name, 'episode': None})

    # 封面/片头帧兜底：同剧里时长差较大（片头/片尾被剪）、4 帧严格也没过的，
    # 只要前两帧封面一致，仍然列出来人工核对。
    # 默认关闭：同一部剧每集片头都一样，片头帧相同根本不能说明内容重复。
    if not ENABLE_WEAK_HINTS:
        return out
    grouped = {mi['item']['path'] for g in out for mi in g['members']}
    wide = []
    for _dk, fs in by_drama.items():
        fs.sort(key=lambda f: f['duration'])
        for i in range(len(fs)):
            a = fs[i]
            for j in range(i + 1, len(fs)):
                b = fs[j]
                lim = max(GLOBAL_DUR_TOL, GLOBAL_DUR_PCT * max(
                    a['duration'] or 0, b['duration'] or 0))
                if (b['duration'] - a['duration']) > lim:
                    break
                if (a.get('variant') or '') != (b.get('variant') or ''):
                    continue
                if (a.get('part') or '') != (b.get('part') or ''):
                    continue
                if a['path'] in grouped or b['path'] in grouped:
                    continue
                wide.append((a, b))
                if len(wide) >= SAME_COVER_PAIRS:
                    break
            if len(wide) >= SAME_COVER_PAIRS:
                break
        if len(wide) >= SAME_COVER_PAIRS:
            break

    cover_weak = []
    for a, b in wide:
        h1a = fftools.frame_hash_at(a['path'], 1.5)
        h1b = fftools.frame_hash_at(b['path'], 1.5)
        if (h1a is None or h1b is None
                or fftools.hamming(h1a, h1b) > CROSS_COVER_DIST):
            continue
        t2 = min(5.0, max(1.0, min(a['duration'] or 0, b['duration'] or 0) * 0.5))
        h2a = fftools.frame_hash_at(a['path'], t2)
        h2b = fftools.frame_hash_at(b['path'], t2)
        if (h2a is not None and h2b is not None
                and fftools.hamming(h2a, h2b) <= CROSS_COVER_DIST
                and _weak_body_ok(a, b)):
            cover_weak.append((abs((a['duration'] or 0) - (b['duration'] or 0)),
                               a, b))
    if cover_weak:
        cover_weak.sort(key=lambda x: x[0])
        cover_weak = cover_weak[:SAME_COVER_MAX]
        cby = {}
        for _d, a, b in cover_weak:
            cby[a['path']] = a
            cby[b['path']] = b
        cparent = {p: p for p in cby}

        def cfind(x):
            r = x
            while cparent[r] != r:
                r = cparent[r]
            while cparent[x] != r:
                cparent[x], x = r, cparent[x]
            return r

        def cunion(x, y):
            rx, ry = cfind(x), cfind(y)
            if rx != ry:
                cparent[ry] = rx

        for _d, a, b in cover_weak:
            cunion(a['path'], b['path'])
        ccomp = defaultdict(list)
        for p, f in cby.items():
            ccomp[cfind(p)].append(f)
        for members in ccomp.values():
            if len(members) < 2:
                continue
            members.sort(key=lambda f: f['path'])
            keep = pick_keep(members, keep_rule)
            kd = keep['duration'] or 0
            mem_items = []
            for m in members:
                if m['path'] == keep['path']:
                    mem_items.append(_member(m, True, False, '建议保留'))
                    continue
                gap = abs((m['duration'] or 0) - kd)
                reason = ('封面/片头帧相同，时长差 %.1f 秒，需人工核对' % gap
                          if gap >= 0.05 else
                          '封面/片头帧相同，时长相同，需人工核对')
                mem_items.append(_member(m, False, False, reason))
            name = members[0].get('drama') or members[0].get('drama_key') or ''
            out.append({'desc': name + ' · 同剧封面疑似相同 · 需人工核对',
                        'members': mem_items, 'kind': 'same',
                        'drama': name, 'episode': None})
    return out


def find_global_groups(files, in_group, keep_rule, prog, should_stop=None):
    """全库兜底：完全不依赖剧名/集号。

    只处理前面所有阶段都没覆盖的文件：
    时长接近 → 中段帧签名 ≤24 → 4 帧确认（3/4 ≤10）；
    还没过就再看 1.5 秒 / 5 秒两帧封面。结果一律默认不勾。
    """
    pool = sorted((f for f in files if (f['duration'] or 0) >= 10),
                  key=lambda f: f['duration'])
    pairs = []
    n = len(pool)
    for i in range(n):
        a = pool[i]
        da = a['duration'] or 0
        sa = a['size'] or 0
        for j in range(i + 1, n):
            b = pool[j]
            db = b['duration'] or 0
            lim = max(GLOBAL_DUR_TOL, GLOBAL_DUR_PCT * max(da, db))
            if db - da > lim:
                break
            sb = b['size'] or 0
            if not sa or not sb:
                continue
            ratio = sa / sb
            if ratio < 0.02 or ratio > 50:
                continue
            pairs.append((a, b))
    if not pairs:
        return []

    uniq = {}
    for a, b in pairs:
        uniq[a['path']] = a
        uniq[b['path']] = b
    sig = fftools.frame_mid_many(
        [{'path': f['path'], 'duration': f['duration']} for f in uniq.values()],
        lambda d, t: prog(d, t, '全局画面复核',
                          '全局画面复核 · 抽帧 %d/%d' % (d, t)),
        workers=8, should_stop=should_stop) if uniq else {}
    if should_stop is not None and should_stop():
        raise ScanCancelled()

    cand = []
    for a, b in pairs:
        ha, hb = sig.get(a['path']), sig.get(b['path'])
        if ha is None or hb is None:
            continue
        dist = fftools.hamming(ha, hb)
        if dist > GLOBAL_MID_DIST:
            ca = fftools.frame_hash_c169(a['path'], (a['duration'] or 0) * 0.5)
            cb = fftools.frame_hash_c169(b['path'], (b['duration'] or 0) * 0.5)
            if ca is None or cb is None:
                continue
            dist = fftools.hamming(ca, cb)
            if dist > GLOBAL_MID_DIST:
                continue
        cand.append((dist, a, b))
    if not cand:
        return []
    cand.sort(key=lambda x: x[0])
    cand = cand[:GLOBAL_MAX_CHECK]

    _prefetch_frames([(a, b) for _d, a, b in cand], prog,
                     should_stop, stage='全局画面复核')
    by_path = {}
    for _d, a, b in cand:
        by_path[a['path']] = a
        by_path[b['path']] = b
    parent = {p: p for p in by_path}

    def find(x):
        r = x
        while parent[r] != r:
            r = parent[r]
        while parent[x] != r:
            parent[x], x = r, parent[x]
        return r

    def union(x, y):
        rx, ry = find(x), find(y)
        if rx != ry:
            parent[ry] = rx

    cover_weak = []
    total = len(cand)
    for i, (_d, a, b) in enumerate(cand):
        if should_stop is not None and should_stop():
            raise ScanCancelled()
        prog(i, total, '全局画面复核',
             '全局画面复核 %d/%d · %s' % (i + 1, total, os.path.basename(b['path'])))
        try:
            ok = frames_aligned_same(a['path'], a['duration'],
                                     b['path'], b['duration'], dual_crop=True)
        except Exception:
            ok = None
        if ok:
            union(a['path'], b['path'])
            continue
        if not ENABLE_WEAK_HINTS:
            continue
        h1a = fftools.frame_hash_at(a['path'], 1.5)
        h1b = fftools.frame_hash_at(b['path'], 1.5)
        if (h1a is None or h1b is None
                or fftools.hamming(h1a, h1b) > CROSS_COVER_DIST):
            continue
        t2 = min(5.0, max(1.0, min(a['duration'] or 0, b['duration'] or 0) * 0.5))
        h2a = fftools.frame_hash_at(a['path'], t2)
        h2b = fftools.frame_hash_at(b['path'], t2)
        if (h2a is not None and h2b is not None
                and fftools.hamming(h2a, h2b) <= CROSS_COVER_DIST
                and _weak_body_ok(a, b)):
            cover_weak.append((abs((a['duration'] or 0) - (b['duration'] or 0)),
                               a, b))
    prog(total, total, '全局画面复核', '全局画面复核 完成')

    comp = defaultdict(list)
    for p, f in by_path.items():
        comp[find(p)].append(f)
    out = []
    for members in comp.values():
        if len(members) < 2:
            continue
        members.sort(key=lambda f: f['path'])
        keep = pick_keep(members, keep_rule)
        kd = keep['duration'] or 0
        mem_items = []
        for m in members:
            if m['path'] == keep['path']:
                mem_items.append(_member(m, True, False, '建议保留'))
                continue
            gap = abs((m['duration'] or 0) - kd)
            reason = ('画面一致（时长差 %.1f 秒），需人工核对' % gap
                      if gap >= 0.05 else '画面一致，需人工核对')
            mem_items.append(_member(m, False, False, reason))
        names = []
        for m in members:
            nm = m.get('drama') or os.path.dirname(m['path'])
            if nm and nm not in names:
                names.append(nm)
        out.append({'desc': '全局画面疑似重复 · ' + ' / '.join(names[:3]),
                    'members': mem_items, 'kind': 'cross',
                    'drama': keep.get('drama') or '', 'episode': None})

    seen = {mi['item']['path'] for g in out for mi in g['members']}
    cover_weak = [c for c in cover_weak
                  if c[1]['path'] not in seen and c[2]['path'] not in seen]
    if ENABLE_WEAK_HINTS and cover_weak:
        cover_weak.sort(key=lambda x: x[0])
        cover_weak = cover_weak[:GLOBAL_COVER_MAX]
        cby = {}
        for _d, a, b in cover_weak:
            cby[a['path']] = a
            cby[b['path']] = b
        cparent = {p: p for p in cby}

        def cfind(x):
            r = x
            while cparent[r] != r:
                r = cparent[r]
            while cparent[x] != r:
                cparent[x], x = r, cparent[x]
            return r

        def cunion(x, y):
            rx, ry = cfind(x), cfind(y)
            if rx != ry:
                cparent[ry] = rx

        for _d, a, b in cover_weak:
            cunion(a['path'], b['path'])
        ccomp = defaultdict(list)
        for p, f in cby.items():
            ccomp[cfind(p)].append(f)
        for members in ccomp.values():
            if len(members) < 2:
                continue
            members.sort(key=lambda f: f['path'])
            keep = pick_keep(members, keep_rule)
            kd = keep['duration'] or 0
            mem_items = []
            for m in members:
                if m['path'] == keep['path']:
                    mem_items.append(_member(m, True, False, '建议保留'))
                    continue
                gap = abs((m['duration'] or 0) - kd)
                reason = ('封面/片头帧相同，时长差 %.1f 秒，需人工核对' % gap
                          if gap >= 0.05 else
                          '封面/片头帧相同，时长相同，需人工核对')
                mem_items.append(_member(m, False, False, reason))
            names = []
            for m in members:
                nm = m.get('drama') or os.path.dirname(m['path'])
                if nm and nm not in names:
                    names.append(nm)
            out.append({'desc': '全库封面疑似相同 · ' + ' / '.join(names[:3]),
                        'members': mem_items, 'kind': 'cross',
                        'drama': keep.get('drama') or '', 'episode': None})

    return out[:GLOBAL_MAX_GROUPS]


# ---------- 主流程 ----------

def _merge_groups(groups, keep_rule):
    """把共享同一个文件的多个组并成一个，保留最先出现（最可靠）那一组的类型。

    例：A 和 C 字节相同、A 和 B 画面相同。以前 A 被先出现的组占住，
    B 就再也没机会进结果；这里按路径做并查集把 A/B/C 合在一起。
    合并后沿用第一个组的 kind（exact/range/cross/same…），
    不能笼统改成「合并重复」——否则界面和后续显示逻辑就认不出重复类型了。
    """
    if not groups:
        return groups
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        r = x
        while parent[r] != r:
            r = parent[r]
        while parent[x] != r:
            parent[x], x = r, parent[x]
        return r

    def union(x, y):
        rx, ry = find(x), find(y)
        if rx != ry:
            parent[ry] = rx

    for g in groups:
        ps = [m['item']['path'] for m in g['members']]
        for p in ps[1:]:
            union(ps[0], p)

    comps = defaultdict(list)
    first = {}
    for g in groups:
        for m in g['members']:
            r = find(m['item']['path'])
            comps[r].append(m)
            first.setdefault(r, g)

    out = []
    for r, members in comps.items():
        uniq = {}
        for m in members:
            uniq.setdefault(m['item']['path'], m)  # 先出现的组优先，保留原建议状态
        members = list(uniq.values())
        if len(members) < 2:
            continue
        keep = next((m for m in members if m.get('is_keep')), None)
        if keep is None:
            try:
                kp = pick_keep([m['item'] for m in members], keep_rule)['path']
            except Exception:
                kp = max(members, key=lambda m: m['item'].get('size') or 0)['item']['path']
            keep = next(m for m in members if m['item']['path'] == kp)
        # 只保留一个 keep；其余沿用各自原来的建议状态（跨剧/同剧补漏本来就不勾）
        fixed = []
        for m in members:
            if m is keep:
                fixed.append(_member(m['item'], True, False,
                                     m.get('reason') or '建议保留'))
            else:
                fixed.append(_member(m['item'], False, bool(m.get('suggested')),
                                     m.get('reason') or '与其他副本重复，需人工核对'))
        base = dict(first[r])
        base['members'] = fixed
        out.append(base)
    return out


def build_dedup_plan(scope, keep_rule='清晰度最高', enable_frames=True,
                     enable_pack=True, progress=None, should_stop=None,
                     enable_cross=True, enable_same=True,
                     enable_global=True):
    def prog(done, total, stage, detail=''):
        if progress:
            try:
                progress(stage, done, total, detail)
            except TypeError:
                progress(stage, done, total)
        if should_stop is not None and should_stop():
            raise ScanCancelled()

    errors = []
    ffmpeg_ok = fftools.have_ffmpeg()
    _FRAME_CACHE.clear()   # 每次扫描重新校验（磁盘缓存会按大小+修改时间自动失效）
    _FRAME_AT_CACHE.clear()  # 绝对时刻帧同理：上一轮扫过的文件可能已经被删/换过
    _FRAME_C169_CACHE.clear()

    try:
        files = scan_videos(scope, lambda done, tot: prog(done, tot, '扫描视频文件'),
                            errors, should_stop)
        # 只探测“可能重复”的文件：
        #   同剧同集出现多次 / 没有集数（要看时长聚类）/ 文件大小出现多次
        # 独一份的集不可能有重复，也拖垮不了整包判定（整包里只要有一集独有就不可能整包可删），
        # 跳过它们可以把 ffprobe 调用量砍掉一大半
        ep_cnt = defaultdict(int)
        size_cnt = defaultdict(int)
        for f in files:
            size_cnt[f['size']] += 1
            if f['drama_key'] and f['episode'] is not None and not f['range']:
                ep_cnt[(_dkey(f), f['episode'])] += 1
        need = [f['path'] for f in files
                if f['path'].lower().endswith(('.mp4', '.mov', '.m4v'))
                or f['episode'] is None or f['range']
                or ep_cnt[(_dkey(f), f['episode'])] > 1
                or size_cnt[f['size']] > 1]
        infos = fftools.probe_many(
            need, lambda done, tot: prog(done, tot, '读取视频时长与分辨率'),
            should_stop=should_stop)
        if should_stop is not None and should_stop():
            raise ScanCancelled()
        for f in files:
            p = infos.get(f['path'])
            if p:
                f['duration'] = p['duration'] or None
                f['width'] = p['width']
                f['height'] = p['height']
                f['fps'] = p.get('fps') or 0

        groups = []
        in_group = set()

        # 1) 内容指纹：同尺寸才算候选；先用首尾 1MB 快速指纹筛，
        #    只有快速指纹撞上的才整文件哈希（读取量从几十 GB 降到几百 MB）
        from concurrent.futures import ThreadPoolExecutor, as_completed
        size_map = defaultdict(list)
        for f in files:
            size_map[f['size']].append(f)
        cand = [g for g in size_map.values() if len(g) > 1]
        hash_of = {}
        q_paths = []
        seen = set()
        for g in cand:
            for f in g:
                if f['path'] not in seen:
                    seen.add(f['path'])
                    q_paths.append(f['path'])
        if q_paths:
            total_q = len(q_paths)
            done = 0
            qmap = {}
            with ThreadPoolExecutor(max_workers=min(8, total_q)) as ex:
                futs = {ex.submit(quick_hash, p): p for p in q_paths}
                for fut in as_completed(futs):
                    p = futs[fut]
                    try:
                        qmap[p] = fut.result()
                    except Exception:
                        qmap[p] = None
                    done += 1
                    if done % 3 == 0 or done == total_q:
                        prog(done, total_q, '比对首尾指纹')
            # 只有（大小, 首尾指纹）都相同的才值得整文件比对
            sub = defaultdict(list)
            for f in cand:
                for x in f:
                    q = qmap.get(x['path'])
                    if q:
                        sub[(x['size'], q)].append(x)
            full = []
            for fs in sub.values():
                if len(fs) > 1:
                    full.extend(x['path'] for x in fs)
            total_h = len(full)
            done = 0
            if full:
                size_of = {x['path']: x['size'] for g in cand for x in g}
                with ThreadPoolExecutor(max_workers=min(6, total_h)) as ex:
                    futs = {ex.submit(sample_hash, p, size_of.get(p, 0)): p for p in full}
                    for fut in as_completed(futs):
                        p = futs[fut]
                        try:
                            hash_of[p] = fut.result()
                        except Exception:
                            hash_of[p] = None
                        done += 1
                        if done % 2 == 0 or done == total_h:
                            prog(done, total_h, '核对内容指纹')

        exact_groups = []
        for g in cand:
            hm = defaultdict(list)
            for f in g:
                h = hash_of.get(f['path'])
                if h:
                    hm[h].append(f)
            for fs in hm.values():
                if len(fs) > 1:
                    exact_groups.append(fs)

        # 2) 同剧同季同集：字节相同 / 时长吻合 → 转码重复；
        #    时长对不上但差得不多 → 抽帧比画面兜底（同一集差几秒片头片尾很常见）
        raw_ep = defaultdict(list)
        for f in files:
            if f['drama_key'] and f['episode'] is not None and not f['range']:
                raw_ep[(f['drama_key'], f.get('variant') or '',
                        f.get('part') or '', f['episode'])].append(f)
        # 季号只在「两份都写了、且不一样」时才算不同。
        # 常见情况：一份在「剧名 第二季\」，另一份在「剧名\」没写季 —— 这其实是同一集，
        # 以前会被硬分成两组、再也比不到一起（用户反馈的「跨文件夹查不出重复」）。
        ep_map = {}
        for base, fs in raw_ep.items():
            seasons = sorted({f['season'] for f in fs if f['season']})
            buckets = defaultdict(list)
            for f in fs:
                s = f['season']
                if not s:
                    s = seasons[0] if len(seasons) == 1 else 0
                buckets[s].append(f)
            for s, mem in buckets.items():
                ep_map[(base[0], base[1], base[2], s, base[3])] = mem

        # 画面兜底是整轮扫描里最慢的一段：给所有剧集分组一个统一分母，
        # 进度条才能从 72% 一路走到 90%，而不是每换一组就重新从 0 开始。
        frame_est = sum(max(0, len(v) - 1) for v in ep_map.values())
        frame_done = [0]

        for (dk, _var, _part, _season, ep), members in sorted(ep_map.items()):
            if len(members) < 2:
                continue
            members = sorted(members, key=lambda f: f['path'])
            # 这一组里「有的写了季、有的没写」：没写的那份到底属哪一季不确定，
            # 不能只凭时长接近就判重复（那正是 v2.42 修掉的误判），
            # 必须抽帧看到画面一致才算。
            mixed_season = (any(f['season'] for f in members)
                            and any(not f['season'] for f in members))
            keep = pick_keep(members, keep_rule)
            kh = hash_of.get(keep['path'])
            _vcache = {}

            def visual_ok(m, on_step=None):
                key = m['path']
                if key not in _vcache:
                    if not (ffmpeg_ok and keep['duration'] and m['duration']):
                        _vcache[key] = None
                    else:
                        _vcache[key] = frames_aligned_same(
                            keep['path'], keep['duration'], m['path'], m['duration'],
                            on_step=on_step)
                return _vcache[key]

            same = []          # [(成员, 说明, 是否默认勾选)]
            rest = []
            for m in members:
                if m['path'] == keep['path']:
                    same.append((m, '建议保留', False))
                    continue
                md = hash_of.get(m['path'])
                if kh and md and kh == md:
                    same.append((m, '内容相同', True))
                    continue
                close = bool(m['duration'] and keep['duration'] and
                             abs(m['duration'] - keep['duration']) <= TOLERANCE_SEC)
                if close and not mixed_season:
                    same.append((m, f"时长吻合（{fmt_dur(m['duration'])}），疑似转码",
                                 True))
                    continue
                if close and mixed_season and visual_ok(m):
                    gap = abs(m['duration'] - keep['duration'])
                    same.append((m, f'画面一致（时长差 {gap:.0f} 秒），需人工确认', False))
                    continue
                rest.append(m)
            # 时长对不上 ≠ 不是同一集。差得不多（20 秒或 15% 以内）就比画面，
            # 至少 3/4 帧对上才算一致；这种默认不勾，留给人确认。
            # 这一步不跟「画面比对」开关联动：开关管的是「无集数文件全库聚类」那种重活，
            # 这里只对同剧同集的少量候选抽帧，代价很小，但少了它就会漏掉「差几秒」的重复。
            if rest and ffmpeg_ok and keep['duration']:
                todo = [m for m in rest if m['duration']
                        and abs(m['duration'] - keep['duration'])
                        <= max(FRAME_DUR_GAP, keep['duration'] * 0.15)]
                if todo:
                    for m in todo:
                        gap = abs(m['duration'] - keep['duration'])
                        nm = os.path.basename(m['path'])
                        base_n = frame_done[0]

                        def on_step(d, t, _base=base_n, _nm=nm):
                            # 抽帧是最慢的一段：一帧一帧报，进度条才不是死的
                            done = _base + (d / t if t else 0)
                            prog(done, frame_est, '画面兜底比对',
                                 '画面兜底比对 %d/%d · %s（抽帧 %d/%d）' % (
                                     min(_base + 1, frame_est), frame_est, _nm, d, t))

                        ok = visual_ok(m, on_step)
                        frame_done[0] = base_n + 1
                        prog(frame_done[0], frame_est, '画面兜底比对',
                             '画面兜底比对 %d/%d · %s' % (
                                 min(frame_done[0], frame_est), frame_est, nm))
                        if ok:
                            same.append((m, f'画面一致（时长差 {gap:.0f} 秒），需人工确认',
                                         False))
            if len(same) < 2:
                continue
            has_exact = any(kh and hash_of.get(m['path']) == kh
                            for m, _r, _s in same if m['path'] != keep['path'])
            conf = '确认' if has_exact else '高度疑似'
            mem_items = [_member(m, m['path'] == keep['path'], sug, reason)
                         for m, reason, sug in same]
            desc = f"{members[0]['drama'] or dk} 第{ep}集 · {conf}"
            groups.append({'desc': desc, 'members': mem_items, 'kind': 'ep',
                           'drama': members[0]['drama'] or dk, 'episode': ep})
            for mi in mem_items:
                in_group.add(mi['item']['path'])

        if frame_est and frame_done[0] < frame_est:
            # 剩下的候选靠时长就判掉了、没抽帧：收尾把进度补齐，别让条停在半路
            prog(frame_est, frame_est, '画面兜底比对', '画面兜底比对 完成')

        # 2b) 精确指纹组中未被集数组覆盖的（跨位置重复）
        for g in exact_groups:
            if all(f['path'] in in_group for f in g):
                continue
            keep = pick_keep(g, keep_rule)
            dramas = sorted({f['drama'] or '(库根目录)' for f in g})
            desc = '完全相同文件'
            if len(dramas) == 1:
                desc += ' · ' + dramas[0]
            else:
                desc += ' · 跨位置'
            mem_items = []
            for m in g:
                if m['path'] == keep['path']:
                    mem_items.append(_member(m, True, False, '建议保留'))
                else:
                    mem_items.append(_member(m, False, True, '内容相同'))
            groups.append({'desc': desc, 'members': mem_items, 'kind': 'exact',
                           'drama': dramas[0] if dramas else '(根目录)', 'episode': None})
            for mi in mem_items:
                in_group.add(mi['item']['path'])

        # 2c) 整合版（第 1-7 集这类区间命名）与单集
        #     只靠名字会误判（“1-7”也可能只是编号），所以再加一道时长校验：
        #     整合版的时长要 ≈ 区间内每集时长之和，才算“确认包含”。
        singles = defaultdict(lambda: defaultdict(list))
        for f in files:
            if f['drama_key'] and f['episode'] is not None and not f['range']:
                singles[_dkey(f)][f['episode']].append(f)
        for f in files:
            a, b = f['episode'], f.get('ep_end')
            if not (f['range'] and a is not None and b):
                continue
            if b < a or b - a > 200:
                continue
            # 认剧名：文件名里没有（01-04.mp4 这种纯集号）就用所在目录兜底——
            # 同一个目录里的文件必然同剧。以前认不出就直接跳过，导致
            # 某剧\11\01-04.mp4 这种纯集号命名永远查不出和 01.mp4 的重叠。
            rt = _title_of(f['path']) or os.path.dirname(f['path'])
            if not rt:
                continue
            pool = singles.get(_dkey(f)) or {}
            covered = {}
            for ep, fs in pool.items():
                if not (a <= ep <= b):
                    continue
                # 必须同属一部剧：剧名相同还不够，标题也要一致，
                # 否则「新建文件夹」这类撞名目录会把别的剧的集认领过来。
                # 标题读不出时（纯数字命名）退到「同一个目录」这一条。
                same_title = [x for x in fs
                              if (_title_of(x['path'])
                                  or os.path.dirname(x['path'])) == rt]
                if same_title:
                    covered[ep] = sorted(same_title, key=lambda x: x['path'])
            if not covered:
                continue
            full = all(ep in covered for ep in range(a, b + 1))
            ssum = sum((cov[0]['duration'] or 0) for cov in covered.values())
            fdur = f['duration'] or 0
            # 只认相对误差（5%）：加绝对容差会让「名字写1-7、实际只有一集」这种误判通过
            ratio_ok = bool(fdur and ssum) and abs(fdur - ssum) <= ssum * 0.05
            # 建议删必须同时满足：区间完整覆盖 + 时长吻合。
            # 缺集或对不上只算「疑似重叠」，默认不勾选。
            ok = bool(full and ratio_ok)
            mem_items = [_member(f, True, False,
                                 f'包含第{a}-{b}集' if full else f'疑似包含第{a}-{b}集')]
            for ep in sorted(covered):
                for x in covered[ep]:
                    mem_items.append(_member(x, False, ok, '被整合版覆盖'))
            if not any(not m['is_keep'] for m in mem_items):
                continue
            groups.append({'desc': f'{f["drama"] or f["drama_key"]} 第{a}-{b}集整合版',
                           'members': mem_items, 'kind': 'range',
                           'drama': f['drama'] or f['drama_key'], 'episode': None,
                           'range_path': f['path'], 'range_a': a, 'range_b': b,
                           'range_full': full, 'range_ok': ok,
                           'n_single': len(mem_items) - 1})
            for mi in mem_items:
                in_group.add(mi['item']['path'])

        # 2d) 跨剧：不同剧名文件夹里的同一份内容。
        #     「剧名\11\01-04.mp4」和「另一部剧\第6集\另一部剧第6集.mp4」这种
        #     剧名、集数、文件名全对不上，只有内容一样的，前面所有按剧归组都碰不到。
        if enable_frames and ffmpeg_ok and enable_cross:
            try:
                cross = find_cross_groups(files, keep_rule, prog, should_stop)
            except ScanCancelled:
                raise
            except Exception:
                errlog.write_crash(traceback.format_exc(), '跨剧比对')
                cross = []
            for g in cross:
                groups.append(g)
                for mi in g['members']:
                    in_group.add(mi['item']['path'])

        # 3) 无集数文件：时长聚类 + 画面比对
        noep = defaultdict(list)
        for f in files:
            if f['drama_key'] and f['episode'] is None and not f['range']:
                noep[_dkey(f)].append(f)
        if enable_frames and ffmpeg_ok:
            # 先并行抽帧（4 线程），结果进磁盘缓存，后面的判定直接用
            need, seen_f = [], set()
            for key, members in noep.items():
                for cluster in cluster_by_duration(members, 1.0):
                    for m in cluster:
                        if m['path'] not in seen_f:
                            seen_f.add(m['path'])
                            need.append({'path': m['path'],
                                         'duration': m['duration'] or 0})
            if need:
                prog(0, len(need), '画面比对')
                got = fftools.frame_hashes_many(
                    need, lambda d, t: prog(d, t, '画面比对'), workers=8,
                    should_stop=should_stop)
                _FRAME_CACHE.update(got)
            for key, members in noep.items():
                for cluster in cluster_by_duration(members, 1.0):
                    keep = pick_keep(cluster, keep_rule)
                    kh = _frames(keep)
                    mem_items = []
                    for m in cluster:
                        if m['path'] == keep['path']:
                            mem_items.append(_member(m, True, False, '建议保留'))
                            continue
                        similar = fftools.frames_similar(_frames(m), kh, FRAME_MAX_DIST) if kh else None
                        if similar:
                            mem_items.append(_member(m, False, True, '时长相同，画面相似'))
                        elif similar is None:
                            mem_items.append(_member(m, False, False, '时长相同，需人工核对'))
                        # similar 为 False：画面不像，不列为重复
                    if any(not x['is_keep'] for x in mem_items):
                        desc = f"{cluster[0]['drama'] or key} · 无集数 · 时长≈{fmt_dur(cluster[0]['duration'])} · 疑似"
                        groups.append({'desc': desc, 'members': mem_items, 'kind': 'noep',
                                       'drama': cluster[0]['drama'] or key, 'episode': None})
                        for mi in mem_items:
                            in_group.add(mi['item']['path'])

        # 3b) 同剧补漏：集号 vs 无集数、区间 vs 区间等被分到不同桶的文件
        if ffmpeg_ok and enable_same:
            try:
                same = find_same_drama_groups(files, in_group, keep_rule,
                                              prog, should_stop)
            except ScanCancelled:
                raise
            except Exception:
                errlog.write_crash(traceback.format_exc(), '同剧补漏比对')
                same = []
            for g in same:
                groups.append(g)
                for mi in g['members']:
                    in_group.add(mi['item']['path'])

        # 3c) 全库兜底：不依赖剧名/集号，只按「时长接近 + 画面/封面」找
        if ffmpeg_ok and enable_frames and enable_cross and enable_global:
            try:
                glob = find_global_groups(files, in_group, keep_rule,
                                           prog, should_stop)
            except ScanCancelled:
                raise
            except Exception:
                errlog.write_crash(traceback.format_exc(), '全局画面复核')
                glob = []
            for g in glob:
                groups.append(g)
                for mi in g['members']:
                    in_group.add(mi['item']['path'])

        # 4) 整包覆盖检测
        pack_items = []
        if enable_pack:
            prog(0, 1, '整包检测')
            try:
                pack_items = detect_full_packs(files, scope, progress)
            except Exception:
                errlog.write_crash(traceback.format_exc(), '整包检测')
                pack_items = []
            prog(1, 1, '整包检测')
            pack_paths = [p['path'] for p in pack_items if p['suggested']]
            if pack_paths:
                for g in groups:
                    for mi in g['members']:
                        if not mi['is_keep'] and any(is_within(pp, mi['item']['path']) for pp in pack_paths):
                            mi['suggested'] = False
                            mi['reason'] = '所在合集已建议整包清理'

        groups = _merge_groups(groups, keep_rule)
        reclaim = sum(mi['item']['size'] for g in groups
                      for mi in g['members'] if mi['suggested'])
        reclaim += sum(p['size'] for p in pack_items if p['suggested'])
        dramas = build_drama_view(scope, files, groups, bool(enable_pack))
        fftools.flush_cache()
        return {'scope': scope, 'files_scanned': len(files),
                'groups': groups, 'pack_items': pack_items,
                'dramas': dramas, 'total_reclaim': reclaim,
                'scan_errors': errors, 'ffmpeg_ok': ffmpeg_ok,
                'cancelled': False}
    except ScanCancelled:
        return {'scope': scope, 'files_scanned': 0, 'groups': [],
                'pack_items': [], 'dramas': [], 'total_reclaim': 0,
                'scan_errors': errors, 'ffmpeg_ok': ffmpeg_ok,
                'cancelled': True}
    finally:
        # 中途停止/异常也把已经抽到的帧落盘，下一轮不用重抽
        fftools.flush_cache()



def detect_full_packs(files, scope, progress=None):
    """整包重复：某来源合集的每一集都被其他来源更优版本覆盖 → 建议整包清走"""
    dramas = defaultdict(lambda: defaultdict(list))
    for f in files:
        if not f['drama_key']:
            continue
        rel = os.path.relpath(f['path'], scope)
        parts = rel.split(os.sep)
        if len(parts) >= 3:
            pack = os.path.join(scope, parts[0], parts[1])
            dramas[f['drama_key']][pack].append(f)
        # 散装文件（直接位于剧文件夹）不参与整包判定，由单集组覆盖
    out = []
    for key, packs in dramas.items():
        info = {}
        for pack, fs in packs.items():
            all_files = []
            for root, dirs, fs2 in os.walk(pack):
                all_files += [os.path.join(root, x) for x in fs2]
            vid = [x for x in all_files if os.path.splitext(x)[1].lower() in VIDEO_EXTS]
            eps = {}
            ok = len(fs) >= 2
            for f in fs:
                if f['episode'] is None or f['range']:
                    ok = False
                    break
                eps[f['episode']] = f
            if ok and len(vid) == len(fs) and eps:
                info[pack] = {'eps': eps,
                              'extras': len(all_files) - len(vid),
                              'size': sum(f['size'] for f in fs),
                              'pixels': sum(f['width'] * f['height'] for f in fs),
                              'name': os.path.basename(pack.rstrip('\\/')),
                              'drama': fs[0]['drama']}
        covered = []
        cover_src = defaultdict(set)
        for pack, pi in info.items():
            others = {p: x for p, x in info.items() if p != pack}
            if not others:
                continue
            okall = True
            for ep, b in pi['eps'].items():
                found = False
                for po_name, po in others.items():
                    a = po['eps'].get(ep)
                    # 只要求「同集 + 时长吻合」；画质不再参与判断
                    # （界面上的重复也不再按画质分优劣，两处口径要一致）
                    if a and a['duration'] and b['duration'] and \
                            abs(a['duration'] - b['duration']) <= TOLERANCE_SEC:
                        found = True
                        cover_src[pack].add(po_name)
                        break
                if not found:
                    okall = False
                    break
            if okall:
                covered.append(pack)
        # 覆盖链：被「未被覆盖的源头包」覆盖 → 可删；
        # 互相覆盖的环（如两包完全相同）保留画质最高的一个
        remaining = set(covered)
        deletions = []
        changed = True
        while changed:
            changed = False
            for p in list(remaining):
                if any(q not in remaining for q in cover_src.get(p, ())):
                    remaining.remove(p)
                    deletions.append(p)
                    changed = True
        if remaining:
            best = max(remaining, key=lambda p: (info[p]['pixels'], info[p]['size']))
            for p in remaining:
                if p != best:
                    deletions.append(p)
        for p in sorted(deletions):
            pi = info[p]
            note = f"全部 {len(pi['eps'])} 集被更优版本覆盖"
            if pi['extras']:
                note += f"；包内还有 {pi['extras']} 个非视频文件将一并移入回收站"
            out.append({'kind': 'pack', 'path': p, 'drama': pi['drama'],
                        'suggested': True, 'note': note, 'size': pi['size']})
    return out


# ---------- 按剧汇总视图 ----------

def _loc_of(path, scope):
    rel = os.path.relpath(path, scope)
    d = os.path.dirname(rel)
    return d if d else '(根目录)'


def _loc_label(loc, drama_loc):
    """位置显示名：剧夹内的子夹只留相对部分，跨剧则保留剧名"""
    if not loc or loc == drama_loc:
        return ''
    if drama_loc and loc.startswith(drama_loc + os.sep):
        return loc[len(drama_loc) + 1:]
    return loc


def _compact(name, drama='', limit=14):
    """说明里引用的名字：去掉剧名/开头水印括号，太长就截断，只留可辨认的部分"""
    s = (name or '').strip()
    if drama and s.lower().startswith(drama.lower()):
        s = s[len(drama):].lstrip(' -_·|')
    s = re.sub(r'^\s*(?:【[^】]*】|\[[^\]]*\])\s*', '', s)
    s = re.sub(r'\s+', ' ', s).strip(' -_·|')
    if not s or s.startswith('.'):
        # 文件名本身就是剧名（示例剧.mp4）时，去掉剧名只剩「.mp4」，没有辨识度
        s = (name or '').strip()
    return s if len(s) <= limit else s[:limit] + '…'


def _ep_text(eps):
    """集数清单的简洁写法：第3、4集 / 第1-6集 / 第1-3、5-8集…"""
    eps = sorted({e for e in eps if e is not None})
    if not eps:
        return ''
    if len(eps) <= 5:
        return '第' + '、'.join(str(e) for e in eps) + '集'
    runs, start, prev = [], eps[0], eps[0]
    for e in eps[1:]:
        if e == prev + 1:
            prev = e
            continue
        runs.append((start, prev))
        start = prev = e
    runs.append((start, prev))
    parts = [f'{a}-{b}' if b > a else str(a) for a, b in runs[:3]]
    more = '…' if len(runs) > 3 else ''
    return '第' + '、'.join(parts) + more + '集'


def build_drama_view(scope, files, groups, allow_pack=True):
    """把重复汇总成「按剧看」的三层结构，每一层都能展开：

        剧名（整行高亮）
          ├ 散装视频（直接躺在剧夹里的）
          └ 子文件夹
               └ 视频

    说明只说事实：
        文件 → 与「别的位置」重复 / 本文件夹内重复
        文件夹 → 第3、4集重复 / 整包重复（每集在别处都有）
        剧 → 共几个重复
    勾选语义：文件夹=删整个文件夹，文件=删单个文件；默认都不勾。
    """
    def covers(g, o, m):
        """同组内 o 能否替代 m"""
        oi, mi = o['item'], m['item']
        if g.get('kind') == 'exact':
            return oi['size'] == mi['size']
        if not oi.get('duration') or not mi.get('duration'):
            return False
        if abs(oi['duration'] - mi['duration']) > TOLERANCE_SEC:
            return False
        return True

    stats = defaultdict(lambda: {'count': 0, 'size': 0, 'pixels': 0})
    for f in files:
        st = stats[(f.get('drama') or '(根目录)', _loc_of(f['path'], scope))]
        st['count'] += 1
        st['size'] += f['size']
        st['pixels'] += (f['width'] or 0) * (f['height'] or 0)

    path_groups = defaultdict(list)
    for gi, g in enumerate(groups):
        g['member_loc'] = {m['item']['path']: _loc_of(m['item']['path'], scope)
                           for m in g['members']}
        for m in g['members']:
            path_groups[m['item']['path']].append(gi)

    def member_in(g, path):
        for m in g['members']:
            if m['item']['path'] == path:
                return m
        return None

    def covered_pair(path, loc_exclude=None, keep_locs=None, allow_same=False):
        """该文件是否有可替代副本；返回 (位置, 副本路径) 或 ('', '')。
        allow_same：允许同文件夹内的完全相同副本（可删掉多出来的那份）。"""
        for gi in path_groups.get(path, ()):
            g = groups[gi]
            m = member_in(g, path)
            if m is None:
                continue
            for o in g['members']:
                if o is m:
                    continue
                op = o['item']['path']
                oloc = g['member_loc'].get(op)
                if oloc is None:
                    continue
                if keep_locs is not None and oloc not in keep_locs:
                    continue
                if loc_exclude is not None and oloc == loc_exclude:
                    if allow_same and g.get('kind') == 'exact' and covers(g, o, m):
                        return oloc + '～同文件夹', op
                    continue
                if (loc_exclude is not None or keep_locs is not None) and covers(g, o, m):
                    return oloc, op
        return '', ''

    def covered_by(path, **kw):
        return covered_pair(path, **kw)[0]

    def partner_of(path, loc):
        """该文件在重复组里的任意对手（不比画质），返回 (位置, 对手路径)。
        同一位置内的字节相同副本也算。"""
        for gi in path_groups.get(path, ()):
            g = groups[gi]
            m = member_in(g, path)
            if m is None:
                continue
            same_cand = None
            for o in g['members']:
                if o is m:
                    continue
                op = o['item']['path']
                oloc = g['member_loc'].get(op)
                if oloc is None:
                    continue
                if oloc != loc:
                    return oloc, op
                # 同一个文件夹里也有重复（下载时多存了一份）：以前只认「字节完全相同」，
                # 转码/画面级的同文件夹重复根本不上屏，等于白判。
                # 只列「多出来的那份」，保留的那份不列，免得让人删错。
                if same_cand is None and not m.get('is_keep') \
                        and g.get('kind') in ('exact', 'ep', 'noep',
                                              'same', 'cross', 'merged'):
                    same_cand = (oloc, op)
            if same_cand:
                return same_cand
        return '', ''

    by_drama = defaultdict(lambda: defaultdict(dict))   # drama -> loc -> {path: member}
    for gi, g in enumerate(groups):
        for m in g['members']:
            path = m['item']['path']
            drama = m['item'].get('drama') or '(根目录)'
            loc = g['member_loc'][path]
            ent = by_drama[drama][loc]
            if path not in ent or (ent[path]['is_keep'] and not m['is_keep']):
                ent[path] = m

    out = []
    for drama, locs_map in by_drama.items():
        drama_loc = '(根目录)' if drama in ('', '(根目录)') else drama

        def make_row(m, loc):
            it = m['item']
            rng = None
            for gi in path_groups.get(it['path'], ()):
                if groups[gi].get('kind') == 'range':
                    rng = groups[gi]
                    break

            def row(note, cov='', partner='', same=False):
                return {'path': it['path'], 'name': os.path.basename(it['path']),
                        'size': it['size'], 'res': it['res'],
                        'duration': it['duration'], 'fps': it.get('fps') or 0,
                        'ep': it.get('ep'), 'note': note, 'same_loc': same,
                        'partner': os.path.basename(partner), 'covered_by': cov,
                        'partner_path': partner or '', 'sel': False}

            # 整合版本身：说明写清它包含哪些集
            if rng and it['path'] == rng['range_path']:
                a, b = rng['range_a'], rng['range_b']
                if rng.get('range_full') and rng.get('range_ok'):
                    note = '包含第%d-%d集，与 %d 个单集重复' % (a, b, rng['n_single'])
                else:
                    note = '疑似包含第%d-%d集，需人工确认' % (a, b)
                return row(note, cov=it['path'] if not rng.get('range_ok') else '')

            cov, partner = partner_of(it['path'], loc)
            if not cov:
                # 只和整合版重复的单集
                if rng:
                    nm = _compact(os.path.basename(rng['range_path']), drama)
                    return row(('与「%s」重复' if rng.get('range_ok')
                                else '疑似与「%s」重叠') % nm,
                               partner=rng['range_path'])
                return None
            same = (cov == loc)
            exact = any(groups[gi].get('kind') == 'exact'
                        for gi in path_groups.get(it['path'], ()))
            # 靠画面兜底判出来的，把「差几秒」写进说明，别让人以为是字节相同
            gap_note = ''
            mg = re.search(r'画面一致（时长差\s*(\d+)\s*秒）', m.get('reason') or '')
            if mg:
                gap_note = f'（画面一致，差 {mg.group(1)} 秒）'
            if same:
                note = '与「%s」重复%s' % (
                    _compact(os.path.basename(partner), drama), gap_note)
            else:
                label = _loc_label(cov, drama_loc)
                if not label:
                    label = '本剧根目录' if cov == drama_loc else cov
                if os.sep in label:
                    # 跨剧（另一部剧的文件夹）：末段常常只是个数字「11」或「第1集」，
                    # 只留末段根本看不出是哪部剧，这里保留完整相对路径
                    short = label
                else:
                    fname = os.path.basename(label.rstrip('\\/'))
                    # 夹名只是剧名多个后缀（教师日记2）时，_compact 会削成「2」，
                    # 说明里看着莫名其妙 —— 这种情况保留完整夹名
                    short = _compact(fname, drama)
                    if short.isdigit() or len(short) < 2:
                        short = fname
                note = '与「%s」%s%s' % (
                    short, '内容相同' if exact else '重复', gap_note)
            return row(note, cov, partner, same)

        # 子夹按规模排序：大的先当“保留源”，避免把最全的一份判成可删
        sub_locs = [l for l in locs_map if l != drama_loc]

        def rank(loc):
            st = stats[(drama, loc)]
            return (st['count'], st['pixels'], st['size'])
        sub_locs.sort(key=rank, reverse=True)

        keep, full_map = [], {}
        for loc in sub_locs:
            st = stats[(drama, loc)]
            paths = [m['item']['path'] for m in locs_map[loc].values()]
            full = False
            if allow_pack and keep and paths and st['count'] <= len(paths):
                full = all(covered_by(p, keep_locs=keep) for p in paths)
            full_map[loc] = full
            if not full:
                keep.append(loc)

        rows = []
        for loc in sub_locs:
            st = stats[(drama, loc)]
            members = list(locs_map[loc].values())
            file_rows = [r for r in (make_row(m, loc) for m in members) if r]
            full = full_map[loc]
            if not file_rows:
                continue
            if full:
                note = '整包重复'
            elif all(r['same_loc'] for r in file_rows):
                note = '本文件夹内有 %d 个重复' % len(file_rows)
            elif all(r['ep'] is not None for r in file_rows):
                note = _ep_text([r['ep'] for r in file_rows]) + '重复'
            else:
                note = '%d 个文件重复' % len(file_rows)
            rows.append({'rel': loc, 'short': _loc_label(loc, drama_loc) or loc,
                         'path': (scope if loc == '(根目录)'
                                  else os.path.join(scope, loc)),
                         'full': full, 'size': st['size'], 'count': st['count'],
                         'note': note, 'files': file_rows, 'sel': False,
                         'paths': sorted(m['item']['path'] for m in members)})

        loose = [r for r in (make_row(m, drama_loc)
                             for m in (locs_map.get(drama_loc) or {}).values()) if r]
        rows.sort(key=lambda r: (0 if r['full'] else 1, -r['size']))
        all_files = [fr for r in rows for fr in r['files']] + loose
        eps = {fr['ep'] for fr in all_files if fr.get('ep') is not None}
        n_dup = len(eps) + sum(1 for fr in all_files if fr.get('ep') is None)
        if not n_dup:
            continue
        total = sum(f['size'] for f in files
                    if (f.get('drama') or '(根目录)') == drama)
        out.append({'name': drama, 'locs': rows, 'loose': loose,
                    'size': total, 'n_dup': n_dup,
                    'note': '%d 个重复' % n_dup, 'sel': False})

    out.sort(key=lambda r: (-r['n_dup'], -r['size']))
    return out


# ---------- 回收站删除 ----------

FO_DELETE = 3
FOF_SILENT = 0x0004
FOF_NOCONFIRMATION = 0x0010
FOF_ALLOWUNDO = 0x0040
FOF_NOERRORUI = 0x0400


class SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [('hwnd', wintypes.HWND),
                ('wFunc', ctypes.c_uint),
                ('pFrom', ctypes.c_wchar_p),
                ('pTo', ctypes.c_wchar_p),
                ('fFlags', ctypes.c_ushort),
                ('fAnyOperationsAborted', wintypes.BOOL),
                ('hNameMappings', ctypes.c_void_p),
                ('lpszProgressTitle', ctypes.c_wchar_p)]


def recycle_delete(paths):
    """把文件/文件夹移入回收站（可还原），返回 (已删列表, 失败列表)"""
    deleted, failed = [], []
    paths = [os.path.abspath(p) for p in paths if os.path.exists(p)]
    for i in range(0, len(paths), 30):
        batch = paths[i:i + 30]
        op = SHFILEOPSTRUCTW()
        op.hwnd = None
        op.wFunc = FO_DELETE
        op.pFrom = ''.join(p + '\0' for p in batch)
        op.pTo = None
        op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
        rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        for p in batch:
            if os.path.exists(p):
                failed.append(p)
            else:
                deleted.append(p)
        if rc != 0:
            for p in batch:
                if os.path.exists(p) and p not in failed:
                    failed.append(p)
    return deleted, failed


def execute_cleanup(paths, tag='查重清理'):
    deleted, failed = recycle_delete(paths)
    log_path = write_log(tag, [], [{'src': p, 'reason': '已移入回收站'} for p in deleted],
              [{'src': p, 'reason': '移入回收站失败'} for p in failed],
              extra='注：被清理文件保留在回收站中，可按原路径手动还原。\n原路径：\n' +
                    '\n'.join(deleted))
    return deleted, failed, bool(log_path)
