# -*- coding: utf-8 -*-
"""ffmpeg/ffprobe 工具定位、视频信息读取、画面指纹（纯 Python DCT pHash）"""
import atexit
import io
import json
import math
import os
import struct
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed


def _tool_at(base, name):
    """在给定目录下找：目录本身 → tools 子目录 → 同级子目录（交付时
    exe 可能放在外层，ffmpeg 在它下面的 片库整理助手\\ 里）。
    只扫一层子目录，避免误用深层无关文件；找不到返回 None。"""
    fn = name + '.exe'
    p = os.path.join(base, fn)
    if os.path.isfile(p):
        return p
    p = os.path.join(base, 'tools', fn)
    if os.path.isfile(p):
        return p
    try:
        for ent in os.scandir(base):
            if not ent.is_dir(follow_symlinks=False):
                continue
            p = os.path.join(ent.path, fn)
            if os.path.isfile(p):
                return p
            p = os.path.join(ent.path, 'tools', fn)
            if os.path.isfile(p):
                return p
    except OSError:
        pass
    return None


def _tool(name):
    """定位可执行文件：程序所在目录 → tools / 同级子目录 → PATH"""
    bases = []
    if getattr(sys, 'frozen', False):
        bases.append(os.path.dirname(sys.executable))
    here = os.path.dirname(os.path.abspath(__file__))
    bases.append(here)
    bases.append(os.path.dirname(here))
    for b in bases:
        p = _tool_at(b, name)
        if p:
            return p
    return name  # 交给 PATH


FFMPEG = _tool('ffmpeg')
FFPROBE = _tool('ffprobe')

# GUI（无控制台）程序调用子进程时禁止弹出黑色控制台窗口
_NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0


def have_ffmpeg():
    try:
        return subprocess.run([FFPROBE, '-version'],
                              capture_output=True, timeout=20,
                              creationflags=_NO_WINDOW).returncode == 0
    except Exception:
        return False


# ---------- 媒体信息缓存（按 路径+大小+修改时间 校验，文件变了自动失效） ----------

_CACHE = None
_CACHE_LOCK = threading.RLock()
_CACHE_ADDED = 0
# 抽帧失败也缓存：损坏/超慢的文件每轮重试一次要等满超时，很拖时间。
# 20 秒还解不出来的帧本来也用不上，失败后 1 天内不再重试。
FRAME_TIMEOUT = 20
FRAME_FAIL_TTL = 86400
# 稳定索引：路径会因移动/改名失效，但「大小 + 修改时间 + 文件名」通常不变，
# 用它把旧缓存找回来，移动后的文件不用重新抽帧。
_STAT_INDEX = None
_LAST_FLUSH = time.time()


def _cache_path():
    base = os.getenv('APPDATA') or os.path.expanduser('~')
    from .config import APP_NAME
    d = os.path.join(base, APP_NAME, 'cache')
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        return None
    return os.path.join(d, 'media_cache.json')


def _load_cache():
    global _CACHE, _STAT_INDEX
    if _CACHE is not None:
        return _CACHE
    with _CACHE_LOCK:
        if _CACHE is not None:
            return _CACHE
        data = {}
        p = _cache_path()
        if p:
            try:
                with open(p, encoding='utf-8') as f:
                    data = json.load(f)
                if not isinstance(data, dict):
                    data = {}
            except Exception:
                data = {}
        _CACHE = {'probe': data.get('probe') or {},
                  'frames': data.get('frames') or {}}
        _STAT_INDEX = None
    return _CACHE


def flush_cache(force=False):
    """把缓存写回磁盘（只在有新增时写）"""
    global _CACHE_ADDED, _LAST_FLUSH
    c = _CACHE
    if not c or not (_CACHE_ADDED or force):
        return
    p = _cache_path()
    if not p:
        return
    with _CACHE_LOCK:
        try:
            tmp = p + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(c, f, ensure_ascii=False)
            os.replace(tmp, p)
            _CACHE_ADDED = 0
            _LAST_FLUSH = time.time()
        except Exception:
            pass


def maybe_flush_cache(threshold=300, interval=60):
    """边扫边落盘：首扫十几分钟，中途停止/崩溃不至于白跑。"""
    if _CACHE_ADDED >= threshold or (time.time() - _LAST_FLUSH) >= interval:
        flush_cache()


atexit.register(flush_cache)


def cache_info():
    """给设置页显示：缓存文件、体积、条目数。"""
    c = _load_cache()
    p = _cache_path()
    try:
        size = os.path.getsize(p) if p and os.path.exists(p) else 0
    except OSError:
        size = 0
    return {'path': p or '', 'size': size,
            'probe': len(c.get('probe') or {}),
            'frames': len(c.get('frames') or {})}


def clear_cache():
    """清空画面/时长缓存；下次扫描重新探测、重新抽帧。"""
    global _CACHE, _STAT_INDEX, _CACHE_ADDED, _LAST_FLUSH
    with _CACHE_LOCK:
        _CACHE = {'probe': {}, 'frames': {}}
        _STAT_INDEX = None
        _CACHE_ADDED = 0
        _LAST_FLUSH = time.time()
    p = _cache_path()
    try:
        if p and os.path.exists(p):
            os.remove(p)
    except OSError:
        pass


def _stat_key(path):
    try:
        st = os.stat(path)
        return st.st_size, int(st.st_mtime)
    except OSError:
        return None


def _stat_index():
    """(类型, 大小, 修改时间, 文件名, 后缀) → 缓存键；移动/改名后仍能找回旧缓存。

    旧缓存只有路径键，这里加载时扫一遍建立索引。同一个稳定键出现两个不同
    缓存键时标成空串（有歧义），宁可重算也不用可能错的画面哈希。"""
    global _STAT_INDEX
    if _STAT_INDEX is not None:
        return _STAT_INDEX
    with _CACHE_LOCK:
        if _STAT_INDEX is not None:
            return _STAT_INDEX
        c = _load_cache()
        idx = {}

        def add(sk, ck):
            old = idx.get(sk)
            if old is None:
                idx[sk] = ck
            elif old != ck:
                idx[sk] = ''

        for path, ent in c['probe'].items():
            if isinstance(ent, dict) and 'size' in ent and 'mtime' in ent:
                add(('p', ent['size'], ent['mtime'], os.path.basename(path), ''), path)
        for key, ent in c['frames'].items():
            if not isinstance(ent, dict) or 'size' not in ent or 'mtime' not in ent:
                continue
            base, _sep, suffix = key.partition('|')  # Windows 文件名不允许 '|'
            add(('f', ent['size'], ent['mtime'], os.path.basename(base), suffix), key)
        _STAT_INDEX = idx
        return idx


def _index_put(kind, size, mtime, path, suffix, cache_key):
    idx = _stat_index()
    sk = (kind, size, mtime, os.path.basename(path), suffix)
    old = idx.get(sk)
    if old is None:
        idx[sk] = cache_key
    elif old != cache_key:
        idx[sk] = ''


def _stat_lookup(kind, path, suffix):
    k = _stat_key(path)
    if not k:
        return None
    return _stat_index().get((kind, k[0], k[1], os.path.basename(path), suffix)) or None


def _entry_ok(ent, key):
    return bool(ent and key and ent.get('size') == key[0]
                and ent.get('mtime') == key[1])


def _entry_hash(ent):
    """缓存条目的哈希；失败的条目在 TTL 内返回 None（带一个标记让调用方知道是命中）。"""
    if not ent:
        return False, None
    if ent.get('hash') is not None:
        return True, ent.get('hash')
    fa = ent.get('fail_at') or 0
    if fa and (time.time() - fa) < FRAME_FAIL_TTL:
        return True, None
    return False, None


def _probe_mp4(path):
    """直接解析 mp4/mov 的 moov 头取时长/分辨率/帧率（不启动 ffprobe，实测 0.2~0.3ms）：
        moov > mvhd  → 时间刻度 + 总时长
        moov > trak > tkhd → 显示宽高
        moov > trak > mdia > mdhd → 媒体时间刻度
        moov > trak > mdia > minf > stbl > stts → 每帧时长 → 帧率
    只 seek 读这几个 box，不碰 mdat。解析不全返回 None，由调用方回退 ffprobe。"""
    if os.path.splitext(path)[1].lower() not in ('.mp4', '.mov', '.m4v'):
        return None

    def boxes(fh, start, end, limit=64):
        pos, n = start, 0
        while pos + 8 <= end and n < limit:
            fh.seek(pos)
            h = fh.read(8)
            if len(h) < 8:
                return
            size, typ = struct.unpack('>I4s', h)
            hsz = 8
            if size == 1:
                ext = fh.read(8)
                if len(ext) < 8:
                    return
                size = struct.unpack('>Q', ext)[0]
                hsz = 16
            elif size == 0:
                size = end - pos
            if size < hsz or pos + size > end:
                return
            yield typ, pos + hsz, pos + size
            pos += size
            n += 1

    try:
        with open(path, 'rb') as fh:
            total = os.fstat(fh.fileno()).st_size
            for typ, s, e in boxes(fh, 0, total):
                if typ != b'moov':
                    continue
                dur, w, h, fps = 0.0, 0, 0, 0.0
                for t2, s2, e2 in boxes(fh, s, e):
                    if t2 == b'mvhd':
                        fh.seek(s2)
                        b = fh.read(32)
                        if len(b) < 20:
                            continue
                        if b[0] == 1 and len(b) >= 32:
                            ts, d = struct.unpack('>IQ', b[20:32])
                        else:
                            ts, d = struct.unpack('>II', b[12:20])
                        dur = d / ts if ts else 0.0
                    elif t2 == b'trak':
                        ts = 0
                        frames = 0
                        for t3, s3, e3 in boxes(fh, s2, e2):
                            if t3 != b'mdia':
                                continue
                            for t4, s4, e4 in boxes(fh, s3, e3):
                                if t4 == b'mdhd':
                                    fh.seek(s4)
                                    b = fh.read(24)
                                    if len(b) < 24:
                                        continue
                                    ts = struct.unpack('>I', b[20:24])[0] if b[0] == 1 \
                                        else struct.unpack('>I', b[12:16])[0]
                                elif t4 == b'minf':
                                    for t5, s5, e5 in boxes(fh, s4, e4):
                                        if t5 == b'stbl':
                                            for t6, s6, e6 in boxes(fh, s5, e5):
                                                if t6 == b'stts':
                                                    fh.seek(s6)
                                                    b = fh.read(8)
                                                    if len(b) < 8:
                                                        continue
                                                    n = struct.unpack('>I', b[4:8])[0]
                                                    if not n or n > 4096:
                                                        continue
                                                    d = fh.read(8 * n)
                                                    cnt = delta = 0
                                                    for i in range(n):
                                                        c, v = struct.unpack('>II', d[i * 8:i * 8 + 8])
                                                        cnt += c
                                                        delta += c * v
                                                    if ts and delta and cnt:
                                                        fps = max(fps, ts * cnt / delta)
                        for t3, s3, e3 in boxes(fh, s2, e2):
                            if t3 != b'tkhd':
                                continue
                            fh.seek(s3)
                            b = fh.read(92)
                            if len(b) < 80:
                                continue
                            off = 88 if b[0] == 1 else 76
                            if len(b) >= off + 8:
                                ww, hh = struct.unpack('>II', b[off:off + 8])
                                w = max(w, ww >> 16)
                                h = max(h, hh >> 16)
                if dur and w and h:
                    return {'duration': dur, 'width': w, 'height': h,
                            'fps': round(fps, 3) if fps else 0.0}
                return None
    except Exception:
        return None
    return None


def _probe_uncached(path, fast=True):
    """读时长/分辨率/帧率。

    fast=True：mp4/mov 直接解析文件头（0.2~0.3ms，比 ffprobe 快几百倍），
    其他格式或解析失败再回退 ffprobe（限制探测读取量，读不出来再完整探测）。"""
    if fast:
        info = _probe_mp4(path)
        if info:
            return info
    args = [FFPROBE, '-v', 'error', '-select_streams', 'v:0',
            '-show_entries', 'stream=width,height,r_frame_rate,avg_frame_rate',
            '-show_entries', 'format=duration', '-of', 'json']
    if fast:
        args += ['-probesize', '1000000', '-analyzeduration', '100000']
    args.append(path)
    try:
        out = subprocess.run(args, capture_output=True, text=True, timeout=60,
                             creationflags=_NO_WINDOW)
        d = json.loads(out.stdout or '{}')
        dur = float((d.get('format') or {}).get('duration') or 0)
        st = (d.get('streams') or [{}])[0]
        w = int(st.get('width') or 0)
        h = int(st.get('height') or 0)
        fps = _rate(st.get('avg_frame_rate')) or _rate(st.get('r_frame_rate'))
        if fast and (dur <= 0 or not w or not h):
            return _probe_uncached(path, fast=False)
        return {'duration': dur, 'width': w, 'height': h, 'fps': fps}
    except Exception:
        if fast:
            return _probe_uncached(path, fast=False)
        return None


def _rate(s):
    """'30000/1001' → 29.97；解析不了返回 0"""
    try:
        if not s or '/' not in s:
            return 0.0
        a, b = s.split('/', 1)
        b = float(b)
        return round(float(a) / b, 3) if b else 0.0
    except Exception:
        return 0.0


def probe(path):
    """返回 {'duration': float 秒, 'width': int, 'height': int}，失败返回 None。
    带磁盘缓存：同一文件第二次扫描直接命中，不再启动 ffprobe。"""
    global _CACHE_ADDED
    key = _stat_key(path)
    c = _load_cache()
    ent = c['probe'].get(path) if key else None
    if not _entry_ok(ent, key) or 'fps' not in (ent or {}):
        alt = _stat_lookup('p', path, '')
        if alt and alt != path:
            e2 = c['probe'].get(alt)
            if _entry_ok(e2, key) and 'fps' in e2:
                ent = e2
    # 旧缓存没有 fps 字段，命中也要重新读一次，否则帧率列会一直是空的
    if _entry_ok(ent, key) and 'fps' in ent:
        return {'duration': ent.get('duration') or 0,
                'width': ent.get('width') or 0,
                'height': ent.get('height') or 0,
                'fps': ent.get('fps') or 0}
    info = _probe_uncached(path)
    if info is not None and key:
        with _CACHE_LOCK:
            c['probe'][path] = {'size': key[0], 'mtime': key[1],
                                'duration': info['duration'],
                                'width': info['width'], 'height': info['height'],
                                'fps': info.get('fps') or 0}
            _index_put('p', key[0], key[1], path, '', path)
            _CACHE_ADDED += 1
        maybe_flush_cache()
    return info


def probe_many(paths, progress=None, workers=None, should_stop=None):
    """并行读取多个视频信息（线程池并发启动 ffprobe），返回 {path: info|None}"""
    total = len(paths)
    out = {}
    if not total:
        return out
    if workers is None:
        workers = min(16, max(4, (os.cpu_count() or 4) * 2))
    done = 0
    ex = ThreadPoolExecutor(max_workers=workers)
    try:
        futs = {}
        for p in paths:
            if should_stop is not None and should_stop():
                break
            futs[ex.submit(probe, p)] = p
        for fut in as_completed(futs):
            p = futs[fut]
            try:
                out[p] = fut.result()
            except Exception:
                out[p] = None
            done += 1
            if should_stop is not None and should_stop():
                break
            if progress and (done % 5 == 0 or done == total):
                progress(done, total)
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    return out


def read_tags(path):
    """读取视频内嵌元数据（title/show 等），失败返回 {}"""
    try:
        out = subprocess.run(
            [FFPROBE, '-v', 'error',
             '-show_entries', 'format_tags',
             '-of', 'json', path],
            capture_output=True, text=True, timeout=60,
            creationflags=_NO_WINDOW)
        d = json.loads(out.stdout or '{}')
        tags = (d.get('format') or {}).get('tags') or {}
        return {str(k).lower(): str(v) for k, v in tags.items()}
    except Exception:
        return {}


def _dct_hash(img):
    """32x32 灰度图 → 64 位感知哈希（纯 Python DCT）"""
    n = 32
    px = list(img.getdata())
    if len(px) < n * n:
        img = img.resize((n, n))
        px = list(img.getdata())
    rows = [[float(px[y * n + x]) for x in range(n)] for y in range(n)]

    def dct1d(v):
        m = len(v)
        out = []
        for u in range(m):
            s = 0.0
            for x in range(m):
                s += v[x] * math.cos(math.pi * (2 * x + 1) * u / (2 * m))
            out.append(s)
        return out

    tmp = [dct1d(r) for r in rows]
    coefs = [[0.0] * n for _ in range(n)]
    for u in range(n):
        col = [tmp[y][u] for y in range(n)]
        dc = dct1d(col)
        for v in range(n):
            coefs[v][u] = dc[v]
    vals = [coefs[v][u] for v in range(8) for u in range(8)
            if not (v == 0 and u == 0)]
    med = sorted(vals)[len(vals) // 2]
    bits = 0
    for i, val in enumerate(vals):
        if val > med:
            bits |= (1 << i)
    return bits


def frame_hash_at(path, t):
    """在指定秒数抽一帧算感知哈希；失败返回 None。
    用于「两份时长不同」时按同样的绝对时刻对齐比较。
    结果写磁盘缓存（按 路径+大小+修改时间+时刻 校验，文件变了自动失效）：
    跨剧严格比对每轮要抽上千帧，缓存后重复扫描不再重解码。"""
    global _CACHE_ADDED
    t = max(0.2, float(t or 0))
    key = _stat_key(path)
    c = _load_cache()
    suffix = 't%.2f' % t
    sk = '%s|%s' % (path, suffix)
    ent = c['frames'].get(sk) if key else None
    if not _entry_ok(ent, key):
        alt = _stat_lookup('f', path, suffix)
        if alt and alt != sk:
            ent = c['frames'].get(alt)
    ok, h = _entry_hash(ent) if _entry_ok(ent, key) else (False, None)
    if ok:
        return h
    h = None
    try:
        out = subprocess.run(
            [FFMPEG, '-v', 'error', '-ss', f'{t:.3f}', '-i', path,
             '-frames:v', '1', '-vf', 'scale=32:32',
             '-f', 'image2', '-c:v', 'png', 'pipe:1'],
            capture_output=True, timeout=FRAME_TIMEOUT, creationflags=_NO_WINDOW)
        if out.stdout:
            from PIL import Image
            img = Image.open(io.BytesIO(out.stdout)).convert('L').resize((32, 32))
            h = _dct_hash(img)
    except Exception:
        h = None
    if key:
        with _CACHE_LOCK:
            c['frames'][sk] = ({'size': key[0], 'mtime': key[1], 'hash': h}
                               if h is not None else
                               {'size': key[0], 'mtime': key[1],
                                'hash': None, 'fail_at': time.time()})
            _index_put('f', key[0], key[1], path, suffix, sk)
            _CACHE_ADDED += 1
        maybe_flush_cache()
    return h


def frame_hashes(path, duration, count=2):
    """抽取若干帧并计算感知哈希，返回 [int, ...]（失败返回 []）"""
    if not duration or duration <= 0:
        return []
    fracs = [0.25, 0.6, 0.45][:max(1, count)]
    hs = []
    for frac in fracs:
        t = max(0.5, min(duration * frac, duration - 0.3))
        if t <= 0:
            continue
        h = frame_hash_at(path, t)
        if h is not None:
            hs.append(h)
    return hs


def frame_hashes_cached(path, duration, count=2):
    """抽帧指纹（带磁盘缓存，按 大小+修改时间 校验）"""
    global _CACHE_ADDED
    key = _stat_key(path)
    c = _load_cache()
    ent = c['frames'].get(path) if key and duration else None
    if not (_entry_ok(ent, key) and ent.get('count') == count):
        suffix = 'multi%d' % count
        alt = _stat_lookup('f', path, suffix)
        if alt:
            e2 = c['frames'].get(alt)
            if _entry_ok(e2, key) and e2.get('count') == count:
                ent = e2
    if _entry_ok(ent, key) and ent.get('count') == count:
        return ent.get('hashes') or []
    hs = frame_hashes(path, duration, count)
    if hs and key:
        sk = '%s|multi%d' % (path, count)
        with _CACHE_LOCK:
            c['frames'][sk] = {'size': key[0], 'mtime': key[1],
                               'count': count, 'hashes': hs}
            _index_put('f', key[0], key[1], path, 'multi%d' % count, sk)
            _CACHE_ADDED += 1
        maybe_flush_cache()
    return hs


_MID_SUFFIX = '|mid'


def frame_hash_c169(path, t):
    """抽帧后先居中裁成 16:9 再算感知哈希；失败返回 None。
    用于全图比对失败后的兜底：水印、16:9/21:9 画幅差异会被中心裁切抹平。"""
    global _CACHE_ADDED
    t = max(0.2, float(t or 0))
    key = _stat_key(path)
    c = _load_cache()
    suffix = 'c169|t%.2f' % t
    sk = '%s|%s' % (path, suffix)
    ent = c['frames'].get(sk) if key else None
    if not _entry_ok(ent, key):
        alt = _stat_lookup('f', path, suffix)
        if alt and alt != sk:
            ent = c['frames'].get(alt)
    ok, h = _entry_hash(ent) if _entry_ok(ent, key) else (False, None)
    if ok:
        return h
    vf = ("crop=trunc(min(iw\\,ih*16/9)/2)*2:"
          "trunc(min(ih\\,iw*9/16)/2)*2,scale=32:32")
    h = None
    try:
        out = subprocess.run(
            [FFMPEG, '-v', 'error', '-ss', f'{t:.3f}', '-i', path,
             '-frames:v', '1', '-vf', vf,
             '-f', 'image2', '-c:v', 'png', 'pipe:1'],
            capture_output=True, timeout=FRAME_TIMEOUT, creationflags=_NO_WINDOW)
        if out.stdout:
            from PIL import Image
            img = Image.open(io.BytesIO(out.stdout)).convert('L').resize((32, 32))
            h = _dct_hash(img)
    except Exception:
        h = None
    if key:
        with _CACHE_LOCK:
            c['frames'][sk] = ({'size': key[0], 'mtime': key[1], 'hash': h}
                               if h is not None else
                               {'size': key[0], 'mtime': key[1],
                                'hash': None, 'fail_at': time.time()})
            _index_put('f', key[0], key[1], path, suffix, sk)
            _CACHE_ADDED += 1
        maybe_flush_cache()
    return h


def frame_mid_hash(path, duration):
    """中段（50% 时长）那一帧的感知哈希：跨剧比对拿它当「内容签名」。
    和 25%/60% 那组指纹分开缓存（key 加后缀），互不覆盖。"""
    global _CACHE_ADDED
    key = _stat_key(path)
    c = _load_cache()
    sk = path + _MID_SUFFIX
    ent = c['frames'].get(sk) if key and duration else None
    if not _entry_ok(ent, key):
        alt = _stat_lookup('f', path, 'mid')
        if alt and alt != sk:
            ent = c['frames'].get(alt)
    ok, h = _entry_hash(ent) if _entry_ok(ent, key) else (False, None)
    if ok:
        return h
    try:
        d = float(duration)
    except (TypeError, ValueError):
        return None
    t = max(0.5, min(d * 0.5, d - 0.3))
    h = frame_hash_at(path, t)
    if h is not None and key:
        with _CACHE_LOCK:
            c['frames'][sk] = {'size': key[0], 'mtime': key[1], 'hash': h}
            _index_put('f', key[0], key[1], path, 'mid', sk)
            _CACHE_ADDED += 1
        maybe_flush_cache()
    return h


def frame_mid_many(items, progress=None, workers=8, should_stop=None):
    """并行算「中段签名」：items=[{'path','duration'}...] → {path: hash}
    抽帧要解码，线程别开太多，免得打满磁盘。"""
    total = len(items)
    out = {}
    if not total:
        return out
    workers = max(1, min(workers, total))
    done = 0
    ex = ThreadPoolExecutor(max_workers=workers)
    try:
        futs = {}
        for it in items:
            if should_stop is not None and should_stop():
                break
            futs[ex.submit(frame_mid_hash, it['path'], it['duration'])] = it['path']
        for fut in as_completed(futs):
            p = futs[fut]
            try:
                out[p] = fut.result()
            except Exception:
                out[p] = None
            done += 1
            if should_stop is not None and should_stop():
                break
            if progress and (done % 5 == 0 or done == total):
                progress(done, total)
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    return out


def frame_hashes_many(items, progress=None, workers=4, should_stop=None):
    """并行抽帧：items=[{'path','duration'}...] → {path: [hash,...]}
    抽帧要解码，用少量线程避免打满磁盘。"""
    total = len(items)
    out = {}
    if not total:
        return out
    done = 0
    workers = max(1, min(workers, total))
    ex = ThreadPoolExecutor(max_workers=workers)
    try:
        futs = {}
        for it in items:
            if should_stop is not None and should_stop():
                break
            futs[ex.submit(frame_hashes_cached, it['path'], it['duration'])] = it['path']
        for fut in as_completed(futs):
            p = futs[fut]
            try:
                out[p] = fut.result()
            except Exception:
                out[p] = []
            done += 1
            if should_stop is not None and should_stop():
                break
            if progress and (done % 2 == 0 or done == total):
                progress(done, total)
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    return out


def hamming(a, b):
    return bin((a ^ b) & ((1 << 64) - 1)).count('1')


def frames_similar(hs1, hs2, max_dist=10):
    if not hs1 or not hs2:
        return False
    return min(hamming(a, b) for a in hs1 for b in hs2) <= max_dist
