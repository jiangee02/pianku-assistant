# -*- coding: utf-8 -*-
"""整理归类：计划生成（递归扫描三种模式）、执行、撤销、日志"""
import json
import os
import re
import shutil
import time
from collections import Counter, defaultdict

from .config import LOG_DIR, UNDO_DIR
from .nameparse import (VIDEO_EXTS, BRACKET_RE, clean_title, extract_episode,
                       normalize_key, looks_like_title, CJK_RE)

# 层级：来源根=0，子夹=1，孙夹=2。孙夹为止可以判定为整包单元
MAX_UNIT_DEPTH = 2

# 通用容器名：不是剧名，不能作为归属依据
GENERIC_FOLDER_KEYS = {
    '下载', 'downloads', 'download', '视频', '影片', '电影', '电视剧', '短剧',
    'duanju', '分类', '整理', '新建文件夹', '新文件夹', '素材', '网盘', '资源',
    '临时', '合集', '备份', '待整理', '本地磁盘', '资料', '精选', '热门', '爆款',
}


# ---------- 基础工具 ----------

def is_within(parent, child):
    """child 是否等于或位于 parent 内部（Windows 大小写不敏感）"""
    p = os.path.abspath(parent).rstrip('\\/').lower()
    c = os.path.abspath(child).rstrip('\\/').lower()
    return c == p or c.startswith(p + os.sep)


def iter_video_files(folder, max_depth=6):
    base_depth = folder.rstrip('\\/').count(os.sep)
    for root, dirs, files in os.walk(folder):
        if root.rstrip('\\/').count(os.sep) - base_depth >= max_depth:
            dirs[:] = []
            continue
        for f in files:
            if os.path.splitext(f)[1].lower() in VIDEO_EXTS:
                yield os.path.join(root, f)


def default_categories():
    from .config import DEFAULT_TYPE_CATEGORIES
    return json.loads(json.dumps(DEFAULT_TYPE_CATEGORIES, ensure_ascii=False))


def _valid_drama(ftitle, fk):
    """一个文件夹名是否配得上当「剧名/系列名」"""
    if not fk or len(fk) < 2 or fk.isdigit():
        return False
    if fk in GENERIC_FOLDER_KEYS:
        return False
    if CJK_RE.search(ftitle):
        return True
    return looks_like_title(ftitle, fk)


def _has_video_subdirs(folder):
    """文件夹里是否有装着视频的子文件夹（有 → 它是容器，不是剧夹）"""
    try:
        entries = os.listdir(folder)
    except OSError:
        return False
    for entry in entries:
        p = os.path.join(folder, entry)
        if os.path.isdir(p):
            for _ in iter_video_files(p, max_depth=2):
                return True
    return False


def _common_bracket_token(names, min_share=0.8):
    """找出 ≥min_share 文件名里都带的同一个括号词（上传者水印，如【SHANA】）。
    返回原始词文本，没有则返回 ''"""
    if len(names) < 2:
        return ''
    cnt = Counter()
    for n in names:
        seen = set()
        for m in BRACKET_RE.finditer(n):
            content = (m.group(1) if m.group(1) is not None
                       else m.group(2) or '').strip()
            if content:
                seen.add(content)
        for k in seen:
            cnt[k] += 1
    if not cnt:
        return ''
    tok, c = cnt.most_common(1)[0]
    k = normalize_key(tok)
    if c >= len(names) * min_share and k and len(k) >= 2 and not k.isdigit():
        return tok
    return ''


def _lcp_title(titles):
    """一组剧名候选的最长公共前缀（剥掉尾部集数残留）"""
    if not titles:
        return ''
    p = titles[0]
    for t in titles[1:]:
        i = 0
        m = min(len(p), len(t))
        while i < m and p[i] == t[i]:
            i += 1
        p = p[:i]
        if not p:
            return ''
    p = re.sub(r'[第0-9\s\-_.·]+$', '', p)
    return p.strip()


def _looks_watermark(title, key, ftitle, fk):
    """文件名高度一致的词，是否更像上传者水印（如每个文件都带【SHANA】）"""
    if key == fk or key in fk or fk in key:
        return False  # 与文件夹名相互印证 → 不是水印
    if not CJK_RE.search(title):
        return True   # 纯英文/数字短词，如 SHANA
    return len(key) <= 6


def _cross_prefix(ftitle, file_titles):
    """目录名与各文件名之间的公共前缀（≥4 字才有效）。"""
    pool = [t for t in ([ftitle] + list(file_titles)) if t and CJK_RE.search(t)]
    if len(pool) < 2:
        return ''
    lcp = _lcp_title(pool)
    if len(normalize_key(lcp)) >= 4 and CJK_RE.search(lcp):
        return lcp
    return ''


def folder_drama(folder, known=None):
    """判定整个文件夹的剧名。返回 (key, 展示名, 一致度) 或 None。
    判定优先级：文件名投票共识 > 水印污染时信文件夹名 > 水印词本身是剧名 >
    公共前缀（每集带副标题）> 纯数字文件名时信文件夹名"""
    known = known if known is not None else {}
    videos = list(iter_video_files(folder))
    if not videos:
        return None
    names = [os.path.basename(v) for v in videos[:400]]
    titles = [clean_title(n) for n in names]
    votes = Counter()
    display = defaultdict(Counter)
    for t in titles:
        k = normalize_key(t)
        if k:
            votes[k] += 1
            display[k][t] += 1
    fname = os.path.basename(folder.rstrip('\\/'))
    ftitle = clean_title(fname)
    fk = normalize_key(ftitle)
    fkey_ok = _valid_drama(ftitle, fk)
    # 文件夹名能否被信任为剧名（不含数字，避免「26部完结合集」这类容器名）
    folder_trust = fkey_ok and not re.search(r'\d', ftitle)
    wm = _common_bracket_token(names, 0.8)
    is_container = _has_video_subdirs(folder)

    # 容器优先：目录名∩子夹名∩文件名 的公共前缀 ≥4 → 整包归入该前缀
    # （如 B中样例剧2-小熊篇 + 子夹 B中样例剧3-5小林篇 / B中样例剧6-11 → B中样例剧）
    if is_container:
        child_titles = []
        child_paths = []
        try:
            for entry in sorted(os.listdir(folder)):
                p = os.path.join(folder, entry)
                if os.path.isdir(p):
                    t = clean_title(entry)
                    if CJK_RE.search(t):
                        child_titles.append(t)
                        child_paths.append(p)
        except OSError:
            pass
        # 单链下钻：唯一 CJK 子夹 → 深入一层收集其子夹名
        # （容器→唯一子夹→多子夹 三层结构，如 来源包丙/B中样例剧2-小熊篇/{B中样例剧3-5小林篇, B中样例剧6-11}）
        drill_titles = []
        if len(child_paths) == 1:
            try:
                for entry in sorted(os.listdir(child_paths[0])):
                    sp = os.path.join(child_paths[0], entry)
                    if os.path.isdir(sp):
                        t = clean_title(entry)
                        if CJK_RE.search(t):
                            drill_titles.append(t)
            except OSError:
                pass
        pool = child_titles + drill_titles + [t for t in titles if CJK_RE.search(t)]
        if len(pool) >= 2:
            lcp = _lcp_title(pool)
            k2 = normalize_key(lcp)
            if len(k2) >= 4 and CJK_RE.search(lcp) and k2 not in GENERIC_FOLDER_KEYS:
                # 子夹名与文件夹名一致时，用子夹名的公共前缀净化文件夹名尾巴
                # （优先下钻层子夹名，再直接子夹名；如 示例剧A》）EP1集 + 子夹 …… → B中样例剧）
                for cand_titles in (drill_titles, child_titles):
                    if not cand_titles:
                        continue
                    clcp = _lcp_title(cand_titles)
                    kc = normalize_key(clcp)
                    if len(kc) >= 4 and fk.startswith(kc):
                        return kc, clcp, 1.0
                if k2 != fk or fk.startswith(k2):
                    return k2, lcp, 1.0

    if votes:
        key, top = votes.most_common(1)[0]
        total = len(titles)
        share = top / total
        if fkey_ok and fk == key:
            disp2 = display[key].most_common(1)[0][0]
            if is_container:
                # 容器投票名可能带着文件夹名自带的尾巴（如 示例剧A》）→
                # 用子夹名的公共前缀净化（B中样例剧3-5小林篇 / B中样例剧6-11 → B中样例剧）
                try:
                    child_names = [clean_title(entry) for entry in sorted(os.listdir(folder))
                                   if os.path.isdir(os.path.join(folder, entry))]
                except OSError:
                    child_names = []
                child_names = [t for t in child_names if CJK_RE.search(t)]
                if child_names:
                    lcp = _lcp_title(child_names)
                    k2 = normalize_key(lcp)
                    if len(k2) >= 4 and CJK_RE.search(lcp) and fk.startswith(k2):
                        return k2, lcp, 1.0
            return key, disp2, 1.0
        wm_related = key in fk or fk in key
        if share >= 0.8:
            top_title = display[key].most_common(1)[0][0]
            # 目录名是文件名投票结果的“干净前缀形态”
            # （如 fk=示例剧B ⊂ key=示例剧Bmp4）→ 文件名带了碎片，以目录名为准
            if not is_container and fkey_ok and fk != key and fk in key:
                return fk, ftitle, share
            # 容器（内部还有视频子夹）且文件名强共识 → 共识名即剧名，容器名只是打包名
            if is_container:
                return key, top_title, share
            # 文件名统一但像水印（【UPLOADER】×N）→ 改信干净的文件夹名
            if wm and folder_trust and not wm_related and \
                    _looks_watermark(top_title, key, ftitle, fk):
                return fk, ftitle, share
            if CJK_RE.search(top_title) or key in known:
                return key, top_title, share
            return None
        # 弱共识（如【SHANA】1-2 / 【SHANA】废物新兵7 混在一起）
        if wm and folder_trust and not wm_related:
            return fk, ftitle, share
        # 水印词本身是中文剧名（如【示例剧C】01.mp4 散落无文件夹）
        if wm and CJK_RE.search(wm) and len(normalize_key(wm)) >= 4:
            return normalize_key(wm), wm, share
        # 公共前缀：每集带不同副标题（示例剧D1_甲篇 / …2_乙篇）
        cjk_titles = [t for t in titles if CJK_RE.search(t)]
        if len(cjk_titles) >= max(3, int(0.8 * len(titles))):
            lcp = _lcp_title(cjk_titles)
            k2 = normalize_key(lcp)
            if len(k2) >= 4 and CJK_RE.search(lcp) and k2 not in GENERIC_FOLDER_KEYS:
                return k2, lcp, share
        # 目录名∩文件名交叉：两边各带介绍语，取共同部分
        xp = _cross_prefix(ftitle, cjk_titles)
        if xp:
            k2 = normalize_key(xp)
            if len(k2) >= 4 and k2 not in GENERIC_FOLDER_KEYS:
                return k2, xp, share
        return None
    if fkey_ok:
        if not is_container:
            # 纯数字命名的扁平剧夹：用文件夹名
            return fk, ftitle, 1.0
        # 容器：子夹名能提供剧名就继续往下递归；但「第一季 / 第二季」「1080P / 4K」
        # 这类子夹清洗后为空，此时文件夹名是唯一可靠线索，整包按文件夹名归，
        # 否则整包会被拆成一个个文件，还会把两季的同集号压成同一个目标名。
        child_keys = []
        try:
            for entry in sorted(os.listdir(folder)):
                p = os.path.join(folder, entry)
                if os.path.isdir(p):
                    k = normalize_key(clean_title(entry))
                    if k:
                        child_keys.append(k)
        except OSError:
            pass
        if not child_keys:
            return fk, ftitle, 1.0
    return None


# ---------- 计划生成 ----------

def _existing_dramas(target_root):
    known = {}
    if os.path.isdir(target_root):
        for d in sorted(os.listdir(target_root)):
            p = os.path.join(target_root, d)
            if os.path.isdir(p):
                k = normalize_key(clean_title(d))
                if k:
                    known.setdefault(k, d)
    return known


def _unique_dst(parent, name):
    cand = os.path.join(parent, name)
    if not os.path.exists(cand):
        return cand
    stem, ext = os.path.splitext(name)
    i = 2
    while True:
        cand = os.path.join(parent, f'{stem}({i}){ext}')
        if not os.path.exists(cand):
            return cand
        i += 1


def _folder_note(target_root, label):
    """目标剧夹是否已存在（决定并入还是新建）"""
    if label and label != '—' and os.path.isdir(os.path.join(target_root, label)):
        return '已存在文件夹'
    return ''


def _move_note(kind, target_root, label):
    """说明列：已存在的剧夹只写「已存在文件夹」；还没创建的，
    整包行写「整包移动」，单个文件行写「新建文件夹」"""
    if _folder_note(target_root, label):
        return '已存在文件夹'
    return '整包移动' if kind == 'folder' else '新建文件夹'


def refresh_note(it, target_root):
    """改名/合名后重算说明（避免残留“整包归类”“手动指定”这类无信息文案）"""
    if it.get('kind') not in ('folder', 'file'):
        return
    if it.get('kind') == 'folder' and it.get('dst') and os.path.isdir(it['dst']):
        n = len(it.get('conflicts') or [])
        it['note'] = f'目标同名，合并（跳过 {n} 个）' if n else '目标同名，合并'
        return
    if it.get('status') == 'skip':
        if '已就位' in (it.get('note') or ''):
            return
        it['note'] = '目标同名，跳过'
        return
    it['note'] = _move_note(it.get('kind'), target_root, it.get('label'))


def _nearest_folder_title(src, src_root):
    """文件名没有可用信息时，向上找最近的可用文件夹名（不超出来源根）"""
    d = os.path.dirname(src)
    root = os.path.abspath(src_root).lower() if src_root else None
    while True:
        ft = clean_title(os.path.basename(d.rstrip('\\/')))
        k = normalize_key(ft)
        if _valid_drama(ft, k):
            return ft
        ad = os.path.abspath(d).lower()
        if root and (ad == root or not ad.startswith(root + os.sep)):
            break
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    return ''


def _file_item(src, target_root, known, src_root=None, wm='', label_hint='',
               parent=None, label=None):
    """构建一个文件节点。label 给定时直接继承（树内文件跟随所属剧根），
    否则按文件名、再借最近文件夹名判定。dst 由 _recalc_dst 统一计算。"""
    disp = clean_title(os.path.basename(src))
    key = normalize_key(disp)
    if wm:
        disp = re.sub(re.escape(wm), ' ', disp, flags=re.I).strip()
        key = normalize_key(disp)
    # 同文件夹散装文件公共前缀归并（杨幂 Almimi帝国性奴系列 三/二…）
    if label_hint:
        hk = normalize_key(label_hint)
        if len(hk) >= 6 and normalize_key(disp).startswith(hk):
            disp = label_hint
            key = normalize_key(disp)

    def ok(k, d):
        return bool(k) and len(k) >= 2 and not k.isdigit() and \
            (looks_like_title(d, k) or k in known)

    if not label:
        if not ok(key, disp):
            # 文件名没信息或是水印词：向上借最近的文件夹名
            disp2 = _nearest_folder_title(src, src_root)
            key2 = normalize_key(disp2)
            if ok(key2, disp2):
                disp, key = disp2, key2
        if ok(key, disp):
            label = known.get(key, disp)
            known.setdefault(key, label)
    status = 'ready' if label else 'unassigned'
    return {'nid': None, 'kind': 'file', 'src': src, 'parent': parent,
            'children': [], 'name': os.path.basename(src),
            'label': label or '', 'status': status,
            'note': '' if label else '待指定名称',
            'flatten': False, 'rename': None}



def _sibling_hint(video_paths):
    """同文件夹散装文件的公共前缀（≥2 个中文标题且前缀 ≥6 字才启用）"""
    titles = [clean_title(os.path.basename(v)) for v in video_paths]
    cjk_titles = [t for t in titles if CJK_RE.search(t)]
    if len(cjk_titles) < 2:
        return ''
    lcp = _lcp_title(cjk_titles)
    if len(normalize_key(lcp)) >= 6:
        return lcp
    return ''


def _add_node(items, node, parent):
    items.append(node)
    if parent is not None:
        parent.setdefault('children', []).append(node)
    return node


def _info_node(path, parent, note='目标库内部，跳过'):
    return {'nid': None, 'kind': 'info', 'src': path, 'parent': parent,
            'children': [], 'name': os.path.basename(path.rstrip('\\/')),
            'label': '', 'status': 'skip', 'note': note,
            'flatten': False, 'rename': None}


def _scan_folder(full, depth, src_root, target_root, known, items, in_lib, parent):
    """判定一个文件夹该以什么身份进树：
    - 只有一个视频、没有子夹、没有别的文件 → 拍平成文件行，不再单占一层
    - 能判成某一部剧 → 剧根节点（目标里占一层，名字用剧名）
    - 判不出 → 容器节点（树里显示、目标里不占层，子项直接落到上级）
    """
    dclean = full.rstrip('\\/')
    try:
        entries = os.listdir(dclean)
    except OSError:
        return
    sub_dirs = [e for e in entries if os.path.isdir(os.path.join(dclean, e))]
    files = [e for e in entries if os.path.isfile(os.path.join(dclean, e))]
    vids = [f for f in files if os.path.splitext(f)[1].lower() in VIDEO_EXTS]

    if not sub_dirs and len(files) == 1 and len(vids) == 1:
        # 只有一个文件、且文件名本身能当标题 → 这一层夹子没有存在意义，直接当文件。
        # 纯集号（第二季\1.mp4）不拍平，否则会丢掉季目录、两季同集号还会撞名。
        vtitle = clean_title(vids[0])
        if len(normalize_key(vtitle)) >= 2 and not normalize_key(vtitle).isdigit():
            unit = folder_drama(dclean, known)
            lab = unit[1] if unit else ''
            if not lab and parent is not None:
                lab = parent.get('label') or ''
            node = _file_item(os.path.join(dclean, vids[0]), target_root, known,
                              src_root, '', '', parent, label=lab)
            node['flattened_from'] = dclean
            _add_node(items, node, parent)
            return

    unit = folder_drama(dclean, known)
    if unit:
        key, disp, _agree = unit
        disp = known.get(key, disp)
        known.setdefault(key, disp)
        # 父级已经是这部剧：这一层只是它的分组（下载常见的「剧名\剧名」双层），
        # 不再单独占一层，否则整理成 库\剧名\剧名
        same_as_parent = (parent is not None
                          and normalize_key(parent.get('label') or '')
                          == normalize_key(disp))
        orig = os.path.basename(dclean)
        node = {'nid': None, 'kind': 'folder', 'src': full, 'parent': parent,
                'children': [], 'name': orig, 'label': disp, 'status': 'ready',
                'note': '同一部剧的分组（不单独占一层）' if same_as_parent else '',
                'flatten': same_as_parent, 'rename': None,
                'drama_root': not same_as_parent}
        _add_node(items, node, parent)
        _scan_dir(full, depth, src_root, target_root, known, items, in_lib, node)
        return

    # 判不出剧名：里面有视频子目录 = 容器（目标里塌陷）；
    # 只有文件 = 结构层（季/画质/分组），照原样占一层
    # 顶层判不出剧名 = 来源里的一层包装，目标里不占层；
    # 深层判不出 = 剧夹里的分组（第一季 / 4K），按原结构保留
    # 顶层判不出剧名 = 来源里的一层包装，目标里不占层；
    # 深层判不出 = 剧夹里的分组（第一季 / 4K），按原结构保留
    is_container = bool(sub_dirs) or parent is None or parent is None
    node = {'nid': None, 'kind': 'folder', 'src': full, 'parent': parent,
            'children': [], 'name': os.path.basename(dclean),
            'label': (parent.get('label') if parent is not None else '') or '',
            'status': 'ready',
            'note': '容器：本层不建文件夹，内容并入上一级' if is_container else '',
            'flatten': is_container, 'rename': None}
    _add_node(items, node, parent)
    _scan_dir(full, depth, src_root, target_root, known, items, in_lib, node)


def _scan_dir(d, depth, src_root, target_root, known, items, in_lib=False,
              parent=None):
    """递归扫描并构建节点树（不再把整包压成一行，也不再只摊平文件）。"""
    if depth > 12:
        return
    try:
        entries = sorted(os.listdir(d))
    except OSError:
        return
    direct = [os.path.join(d, e) for e in entries
              if os.path.isfile(os.path.join(d, e))
              and os.path.splitext(e)[1].lower() in VIDEO_EXTS]
    wm = _common_bracket_token([os.path.basename(v) for v in direct], 0.8)
    hint = _sibling_hint(direct)
    inherit = (parent.get('label') if parent is not None else '') or ''
    for entry in entries:
        full = os.path.join(d, entry)
        if os.path.isdir(full):
            if not in_lib and is_within(full, target_root):
                _add_node(items, _info_node(full, parent), parent)
                continue
            _scan_folder(full, depth + 1, src_root, target_root, known,
                         items, in_lib, parent)
        elif os.path.isfile(full) and os.path.splitext(full)[1].lower() in VIDEO_EXTS:
            node = _file_item(full, target_root, known, src_root, wm, hint,
                              parent, label=inherit)
            _add_node(items, node, parent)
        # 非视频文件：剧名模式不处理



def _recalc_dst(items, target_root):
    """按树计算目标路径。容器（flatten）不占目标层，子项直接落到上级。"""
    target_root = os.path.abspath(target_root)

    def walk(node, dparent, has_layer=False):
        if node['kind'] == 'file':
            # 祖先链里还没有「剧名层」时，文件自己带一层剧名：
            # 来源根下的散装文件、容器里拍平出来的单文件都属于这种
            base = dparent
            if not has_layer and node.get('label'):
                base = os.path.join(dparent, node['label'])
            node['dst_dparent'] = base
            node['dst'] = os.path.join(base, node['name'])
            ov = node.get('dst_override')
            if ov:
                node['dst'] = os.path.abspath(ov)
                node['dst_dparent'] = os.path.dirname(node['dst'])
            return
        if not node.get('flatten'):
            node['dst_dparent'] = dparent
            if node.get('drama_root'):
                base = os.path.join(dparent, node['label'] or node['name'])
                # 包名就是剧名 → 只占一层；不同（【4K高清】xx 全集 / xx合集）→ 保留包名层，
                # 免得同一部剧的多个版本并进同一个夹、同名文件互相覆盖
                if node['name'] == (node['label'] or ''):
                    node['dst'] = base
                    # 老库里已经是「剧名\剧名」两层结构 → 继续合并进它
                    nested = os.path.join(base, node['label'])
                    if os.path.isdir(nested) and os.path.abspath(
                            nested) != os.path.abspath(node['src']):
                        node['dst'] = nested
                else:
                    node['dst'] = os.path.join(base, node['name'])
            else:
                node['dst'] = os.path.join(dparent, node['name'])
            # 用户手动指定过最终位置：覆盖自动算出来的路径，子项继续挂在它下面
            ov = node.get('dst_override')
            if ov:
                node['dst'] = os.path.abspath(ov)
            kid_parent, kid_layer = node['dst'], True
        else:
            node['dst_dparent'] = dparent
            node['dst'] = None
            kid_parent, kid_layer = dparent, has_layer
        for c in node.get('children') or []:
            # 计划刚生成时 children 是对象引用；改写后（UI 里重算）是 nid 字符串
            if isinstance(c, str):
                ci = _node_index(c)
                child = items[ci] if ci is not None and 0 <= ci < len(items) else None
            else:
                child = c
            if child is not None:
                walk(child, kid_parent, kid_layer)

    for it in items:
        if it.get('parent') is None:
            walk(it, target_root, has_layer=False)


def _calc_status(items, target_root):
    """按磁盘事实定状态：已就位 / 目标同名跳过 / 目标同名合并 / 待整理"""
    for it in items:
        if it['kind'] == 'info':
            continue
        if it['kind'] == 'file' and not it.get('label'):
            it['status'] = 'unassigned'
            it['dst'] = None
            it['note'] = '待指定名称'
            continue
        if it['kind'] == 'folder' and it.get('flatten'):
            it['status'] = 'ready'
            it['note'] = '容器：本层不建文件夹，内容并入上一级'
            continue
        dst = it.get('dst')
        if not dst:
            continue
        if os.path.abspath(dst) == os.path.abspath(it['src']):
            it['status'] = 'skip'
            it['note'] = '已就位'
            continue
        if it['kind'] == 'folder':
            it['status'] = 'ready'
            if not it.get('drama_root'):
                # 剧夹里的分组层（第一季 / 花絮 / 4K）：跟着剧整体保留结构
                it['note'] = '随剧搬（保留目录结构）'
                continue
            if os.path.isdir(dst):
                # 同名剧夹已在目标里：执行时并进去
                conflicts = _same_name_files(it['src'], dst)
                it['conflicts'] = conflicts
                it['note'] = (f'目标同名，合并（跳过 {len(conflicts)} 个）'
                              if conflicts else '目标同名，合并')
            elif os.path.lexists(dst):
                it['dst'] = _unique_dst(it['dst_dparent'], it['name'])
                it['note'] = _move_note('folder', target_root, it['label'])
            else:
                it['note'] = _move_note('folder', target_root, it['label'])
        else:
            if os.path.lexists(dst):
                it['status'] = 'skip'
                it['note'] = '目标同名，跳过'
            else:
                it['status'] = 'ready'
                it['note'] = _move_note('file', target_root, it['label'])
    # 本批重名：同一批里两个文件算出同一个目标路径 → 执行时第一个搬走、其余被判跳过。
    # 提前在说明列点出来，别等执行完发现少了几个才发现。
    seen = {}
    for it in items:
        if it['kind'] != 'file' or it.get('status') != 'ready' or not it.get('dst'):
            continue
        k = os.path.abspath(it['dst']).lower()
        if k in seen:
            for x in (seen[k], it):
                x['note'] = '和本批另一行同名（执行时会跳过）'
        else:
            seen[k] = it


def _sort_roots(roots):
    """顶层排序：有剧名的在前，按剧名；同类按文件夹优先。"""
    roots.sort(key=lambda x: ((x.get('label') or '') in ('', '—'),
                              x.get('label') or '',
                              0 if x['kind'] == 'folder' else 1,
                              x['src']))


def _finalize(items):
    """DFS 重排并分配稳定 nid；parent/children 转成 nid，避免对象循环引用。"""
    roots = [it for it in items if it.get('parent') is None]
    out = []

    def walk(node, parent_nid):
        node['nid'] = f'n{len(out)}'
        out.append(node)
        kids = node.get('children') or []
        node['parent'] = parent_nid
        node['children'] = []
        for c in kids:
            walk(c, node['nid'])
            node['children'].append(c['nid'])

    for r in roots:
        walk(r, None)
    return out


def plan_drama_mode(sources, target_root):
    """按剧名聚类，产出「按来源目录结构」的树（扁平列表 + parent/children）。
    每条仍是一个可勾选、可改名的节点；文件夹可整包搬，也可展开只搬其中几项。
    来源可以是目标库本身：库内新增合集自动归位，已就位的跳过。"""
    items = []
    target_root = os.path.abspath(target_root)
    os.makedirs(target_root, exist_ok=True)
    known = _existing_dramas(target_root)
    for src_root in sources:
        src_root = os.path.abspath(src_root)
        if not os.path.isdir(src_root):
            continue
        # 来源可以就在目标库内部：库内新增合集归位
        in_lib = is_within(target_root, src_root)
        before = len(items)
        _scan_dir(src_root, 0, src_root, target_root, known, items, in_lib)
        # 给本次来源产出的条目打上来源根，供自动前缀合并按来源分组
        for it in items[before:]:
            it['src_root'] = src_root
    roots = [it for it in items if it.get('parent') is None]
    _reconcile_labels(items, target_root, known)
    _auto_merge_prefix(items, target_root)
    _recalc_dst(items, target_root)
    _calc_status(items, target_root)
    # 库内来源：已经躺在对应剧夹里的，标成已就位（覆盖上面的判定）
    _inplace_pass(items, target_root, known)
    _sort_roots(roots)
    return _finalize(items)



def _auto_merge_prefix(items, target_root):
    """自动前缀合并（内置基础能力，不再暴露按钮）：
    同一来源根文件夹内，多个不同名称若共享足够长的公共前缀（像同一部剧的
    分部/不同命名），统一归并到该公共前缀。只处理来源相同、名称相近的行，
    避免把不同剧强行合并。用户仍可在预览里双击单元格手动改。
    """
    from collections import defaultdict
    groups = defaultdict(list)
    for it in items:
        if it.get('kind') not in ('folder', 'file') or it.get('status') == 'skip':
            continue
        lb = it.get('label')
        if not lb or lb == '—':
            continue
        src_root = it.get('src_root') or os.path.dirname(it['src'])
        groups[src_root].append(it)
    # 分部/序号类尾巴：上部/下部/第X部/上中下/全集/完结/数字集数等
    part_tail = re.compile(
        r'^[\s·\-_.]*(上|中|下|上部|中部|下部|第?[0-9一二三四五六七八九十]{1,3}(部|季|集|话|篇|章)'
        r'|全?[0-9一二三四五六七八九十]*集|完结|全集|正片|番外|特别篇)[\s·\-_.]*$')
    for src_root, group in groups.items():
        labels = sorted({it['label'] for it in group})
        if len(labels) < 2:
            continue
        cleaned = [clean_title(x) for x in labels]
        lcp = _lcp_title(cleaned)
        k = normalize_key(lcp)
        if len(k) < 3 or not CJK_RE.search(lcp) or k in GENERIC_FOLDER_KEYS:
            continue
        # 公共前缀不能等于某个已有完整名称（那说明只是单个名称，无合并意义）
        if lcp in labels:
            continue
        # 每个名称去掉前缀后的尾巴都必须是「分部/序号」类词，才合并。
        # 尾巴若是实质汉字（甲/乙/不同副标题），说明是不同剧，不合并。
        tails_ok = True
        lk = normalize_key(lcp)
        for c in cleaned:
            ck = normalize_key(c)
            tail = ck[len(lk):] if ck.startswith(lk) else ''
            if not tail or not part_tail.match(tail):
                tails_ok = False
                break
        if not tails_ok:
            continue
        for it in group:
            old = it.get('label') or ''
            it['label'] = lcp
            # 剧根节点在目标里占的那一层默认就是这个剧名，跟着一起改
            if (it['kind'] == 'folder' and not it.get('flatten')
                    and normalize_key(it.get('name') or '') == normalize_key(old)):
                it['name'] = lcp


def _inplace_pass(items, target_root, known):
    """库内来源：已经位于对应剧夹里的条目标记为已就位（跳过），
    新解压进剧夹的合集/文件也归属该剧。"""
    troot = os.path.abspath(target_root).lower()
    for it in items:
        src = it.get('src')
        if it['kind'] not in ('folder', 'file') or not src:
            continue
        if not is_within(target_root, src):
            continue
        d = os.path.dirname(src)
        hit = None
        while True:
            ad = os.path.abspath(d).lower()
            if ad == troot or not ad.startswith(troot + os.sep):
                break
            k = normalize_key(clean_title(os.path.basename(d.rstrip('\\/'))))
            # 只认「这一层就是这部剧的剧夹」；「新散包」这类临时目录不算
            if k and k in known and normalize_key(it.get('label') or '') == k:
                hit = known[k]
                break
            parent = os.path.dirname(d)
            if parent == d:
                break
            d = parent
        if hit:
            it['label'] = hit
            it['dst'] = src
            it['skip_dst'] = True
            it['status'] = 'skip'
            it['note'] = '已就位（属于该剧）'


# 名称尾号（集数/上下部/部季）——用于跨文件夹名称印证
_EP_TAIL_RE = re.compile(
    r'(第\s*[0-9一二三四五六七八九十百零]{1,4}\s*[集话話回期部季]'
    r'|[0-9]{1,3}'
    r'|第\s*[0-9一二三四五六七八九十百零]{1,3}\s*[部季]'
    r'|上下?\s*[集篇部]'          # 上集 / 下集 / 上下集 / 上部 / 下部
    r'|中\s*[集篇部]'             # 中集 / 中篇
    r'|全集|合集|合辑|完结篇?|正片|番外'
    r'|[上中下])\s*$')


def _strip_ep_tail(key):
    """去掉名称 key 尾部的集数/上下部等序号"""
    k = _EP_TAIL_RE.sub('', key)
    k = re.sub(r'[\s\-_.·]+$', '', k)
    return k


def _note_pass(items, target_root):
    """说明列收尾，只看磁盘事实（不猜「后面反正会创建」）：
    目标剧夹已存在 → 该夹所有行都写「已存在文件夹」；
    还没创建 → 整包行「整包移动」，单个文件行「新建文件夹」。"""
    for it in items:
        if it.get('kind') not in ('folder', 'file') or it.get('status') != 'ready':
            continue
        cur = it.get('note') or ''
        if cur not in ('', '整包移动', '已存在文件夹', '新建文件夹'):
            continue
        lb = it.get('label')
        if not lb or lb == '—':
            continue
        if os.path.isdir(os.path.join(target_root, lb)):
            it['note'] = '已存在文件夹'
        else:
            it['note'] = '整包移动' if it['kind'] == 'folder' else '新建文件夹'


def _reconcile_labels(items, target_root, known):
    """跨文件夹名称印证：只差集数/上下部等尾号的相似名称，
    向已确立的纯净名称看齐（如 现代都市丽人1 → 现代都市丽人）。"""
    counts = {}
    for it in items:
        lb = it.get('label')
        if lb and lb != '—':
            counts[lb] = counts.get(lb, 0) + 1
    if os.path.isdir(target_root):
        for d in sorted(os.listdir(target_root)):
            counts.setdefault(d, 0)
    if len(counts) < 2:
        return
    for it in items:
        lb = it.get('label')
        if not lb or lb == '—' or it['kind'] == 'info':
            continue
        kb = normalize_key(lb)
        if not kb:
            continue
        core = _strip_ep_tail(kb)
        if not core or core == kb or len(core) < 4:
            continue
        target = None
        for other in counts:
            if other == lb:
                continue
            if normalize_key(other) == core:
                target = other
                break
        if not target and known:
            for k, disp in known.items():
                if k == core:
                    target = disp
                    break
        if target:
            old = it.get('label') or ''
            it['label'] = target
            if (it['kind'] == 'folder' and not it.get('flatten')
                    and normalize_key(it.get('name') or '') == normalize_key(old)):
                it['name'] = target


def plan_type_mode(sources, target_root, categories):
    """按文件类型归类"""
    ext_map = {}
    for cat, exts in (categories or {}).items():
        for e in exts.replace(',', ' ').split():
            ext_map.setdefault(e.lower(), cat)
    items = []
    target_root = os.path.abspath(target_root)
    os.makedirs(target_root, exist_ok=True)
    for src_root in sources:
        src_root = os.path.abspath(src_root)
        if not os.path.isdir(src_root) or is_within(target_root, src_root):
            continue
        for root, dirs, files in os.walk(src_root):
            for f in sorted(files):
                full = os.path.join(root, f)
                if is_within(target_root, full):
                    continue
                ext = os.path.splitext(f)[1].lower()
                cat = ext_map.get(ext)
                if cat:
                    dst = os.path.join(target_root, cat, f)
                    items.append({'kind': 'file', 'src': full, 'dst': dst, 'label': cat,
                                  'src_root': src_root,
                                  'status': 'skip' if os.path.exists(dst) else 'ready',
                                  'note': '目标同名，跳过' if os.path.exists(dst)
                                          else _folder_note(target_root, cat)})
                else:
                    dst = os.path.join(target_root, '其他', f)
                    items.append({'kind': 'file', 'src': full, 'dst': dst, 'label': '其他',
                                  'src_root': src_root,
                                  'status': 'skip' if os.path.exists(dst) else 'ready',
                                  'note': '目标同名，跳过' if os.path.exists(dst)
                                          else _folder_note(target_root, '其他')})
    items.sort(key=lambda x: (x['label'], x['src']))
    return items


def parse_keyword_lines(text):
    """一行一个目标文件夹：目标=关键词1|关键词2（支持全角｜）。
    同一目标的多个关键词会展开成多条规则，后续仍按“最长匹配”选。"""
    rules = []
    for line in (text or '').splitlines():
        line = line.strip()
        if not line or '=' not in line:
            continue
        target, pats = line.split('=', 1)
        target = target.strip()
        if not target:
            continue
        for p in re.split(r'[|｜]', pats):
            p = p.strip()
            if p:
                rules.append({'pattern': p, 'target': target})
    return rules


def format_keyword_lines(rules):
    """把规则按目标文件夹合并回「目标=词1|词2」，供设置页回显。"""
    grouped, order = {}, []
    for r in (rules or []):
        target = str(r.get('target') or '').strip()
        pat = str(r.get('pattern') or '').strip()
        if not target or not pat:
            continue
        if target not in grouped:
            grouped[target] = []
            order.append(target)
        if pat not in grouped[target]:
            grouped[target].append(pat)
    return '\n'.join(f"{t}={'|'.join(grouped[t])}" for t in order)


def plan_keyword_mode(sources, target_root, rules):
    """按关键词规则归类：匹配文件名（不区分大小写，包含即命中）。
    同时命中多条时，用匹配词最长的那条（更具体）；长度相同按规则顺序取第一条。"""
    items = []
    target_root = os.path.abspath(target_root)
    os.makedirs(target_root, exist_ok=True)
    rules = [{'pattern': str(r.get('pattern') or '').strip(),
              'target': str(r.get('target') or '').strip()}
             for r in (rules or [])]
    rules = [r for r in rules if r['pattern'] and r['target']]
    for src_root in sources:
        src_root = os.path.abspath(src_root)
        if not os.path.isdir(src_root) or is_within(target_root, src_root):
            continue
        for root, dirs, files in os.walk(src_root):
            for f in sorted(files):
                full = os.path.join(root, f)
                if is_within(target_root, full):
                    continue
                low = f.lower()
                hits = [r for r in rules if r['pattern'].lower() in low]
                hit = None
                if hits:
                    # max 在长度相同时保留先出现的那条
                    hit = max(hits, key=lambda r: len(r['pattern']))
                if hit:
                    dst = os.path.join(target_root, hit['target'], f)
                    note = ('目标同名，跳过' if os.path.exists(dst)
                            else _folder_note(target_root, hit['target']))
                    if len(hits) > 1:
                        extra = f'多规则命中 {len(hits)} 条'
                        note = f'{note} · {extra}' if note else extra
                    items.append({'kind': 'file', 'src': full, 'dst': dst,
                                  'label': hit['target'], 'src_root': src_root,
                                  'status': 'skip' if os.path.exists(dst) else 'ready',
                                  'note': note})
                else:
                    dst = os.path.join(target_root, '其他', f)
                    items.append({'kind': 'file', 'src': full, 'dst': dst, 'label': '其他',
                                  'src_root': src_root,
                                  'status': 'skip' if os.path.exists(dst) else 'ready',
                                  'note': '目标同名，跳过' if os.path.exists(dst)
                                          else _folder_note(target_root, '其他')})
    items.sort(key=lambda x: (x['label'], x['src']))
    return items


# ---------- 执行 / 撤销 / 日志 ----------

def format_report(op_name, moved, skipped, failed, extra=''):
    lines = [f'== {op_name} ==',
             f'时间：{time.strftime("%Y-%m-%d %H:%M:%S")}',
             f'成功 {len(moved)} 项 / 跳过 {len(skipped)} 项 / 失败 {len(failed)} 项']
    if moved:
        lines.append('-- 已移动 --')
        lines += [f"  {m['src']}  ->  {m['dst']}" for m in moved]
    if skipped:
        lines.append('-- 跳过 --')
        lines += [f"  {s['src']}（{s['reason']}）" for s in skipped]
    if failed:
        lines.append('-- 失败 --')
        lines += [f"  {s['src']}：{s['reason']}" for s in failed]
    if extra:
        lines.append(extra)
    return '\n'.join(lines)


def write_log(op_name, moved, skipped, failed, extra=''):
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        path = os.path.join(LOG_DIR, f'{op_name}_{time.strftime("%Y%m%d_%H%M%S")}.log')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(format_report(op_name, moved, skipped, failed, extra))
        return path
    except Exception:
        return None


def cleanup_empty_dirs(roots, keep=()):
    """自底向上删除 roots 下的空文件夹（不含 roots 与 keep 中的目录）"""
    removed = []
    keepset = {os.path.abspath(r).lower() for r in keep if r}
    seen = set()
    for root in list(roots):
        if not root or not os.path.isdir(root):
            continue
        ar = os.path.abspath(root).lower()
        if ar in seen:
            continue
        seen.add(ar)
        for dirpath, dirnames, filenames in os.walk(root, topdown=False):
            ad = os.path.abspath(dirpath).lower()
            if ad == ar or ad in keepset or ad in seen:
                continue
            try:
                if not os.listdir(dirpath):
                    os.rmdir(dirpath)
                    removed.append(dirpath)
                    seen.add(ad)
            except OSError:
                pass
    return removed


def _rename_inside(it, src, dst, failed):
    """整包移动后，把包内改过名的文件在目标位置改名。返回可撤销的改名清单。"""
    rens = it.get('renames') or {}
    done = []
    if not rens or it.get('kind') != 'folder':
        return done
    for old_path, new_base in rens.items():
        try:
            rel = os.path.relpath(old_path, src)
        except ValueError:
            continue
        cur = os.path.join(dst, rel)
        if not os.path.exists(cur):
            continue
        tgt = os.path.join(os.path.dirname(cur), new_base)
        if os.path.abspath(tgt) == os.path.abspath(cur):
            continue
        if os.path.lexists(tgt):
            failed.append({'src': cur, 'reason': '包内已有同名文件，保持原名'})
            continue
        try:
            os.rename(cur, tgt)
            done.append({'path': tgt, 'old': os.path.basename(cur)})
        except OSError as e:
            failed.append({'src': cur, 'reason': f'包内改名失败：{e}'})
    return done


def _ensure_dir(path, created):
    """逐级建目录，顺便记下哪些是这次新建的（撤销时好删回去）"""
    path = os.path.abspath(path)
    if not path or os.path.isdir(path):
        return
    parent = os.path.dirname(path)
    if parent and parent != path and not os.path.isdir(parent):
        _ensure_dir(parent, created)
    try:
        os.mkdir(path)
        created.append(path)
    except FileExistsError:
        pass
    except OSError:
        pass


def _same_name_files(src_dir, dst_dir):
    """源包里哪些文件在目标夹里已经有同名的（合并时会被跳过）"""
    out = []
    try:
        for root, _dirs, files in os.walk(src_dir):
            rel = os.path.relpath(root, src_dir)
            for f in files:
                r = f if rel == '.' else os.path.join(rel, f)
                if os.path.lexists(os.path.join(dst_dir, r)):
                    out.append(r)
    except OSError:
        return out
    return sorted(out)


def _merge_dir(src, dst, moves, skipped, failed, tick=None, should_stop=None,
               persist=None):
    """把 src 里的内容并进已存在的 dst：内层同名项跳过，不覆盖任何东西。
    persist()：每搬完一个内层文件立即落盘清单，合并中途崩溃也能回退。"""
    try:
        entries = sorted(os.listdir(src))
    except OSError as e:
        failed.append({'src': src, 'reason': f'无法读取来源：{e}'})
        return
    for entry in entries:
        if should_stop is not None and should_stop():
            raise Cancelled()
        s = os.path.join(src, entry)
        d = os.path.join(dst, entry)
        if os.path.isdir(s) and os.path.isdir(d):
            _merge_dir(s, d, moves, skipped, failed, tick, should_stop, persist)
            continue
        if os.path.lexists(d):
            skipped.append({'src': s, 'reason': '目标已有同名内容，未覆盖'})
            continue
        try:
            _move_with_progress(s, d, tick, should_stop)
            moves.append({'src': s, 'dst': d})
            if persist is not None:
                persist()
        except Cancelled:
            raise
        except Exception as e:
            failed.append({'src': s, 'reason': str(e)})
    # 并空了就把来源空壳删掉
    try:
        os.rmdir(src)
    except OSError:
        pass


# ---------- 带进度的移动：同盘 rename 秒完成，跨盘按块复制并回报字节 ----------
_CHUNK = 1024 * 1024


class Cancelled(Exception):
    """用户点了「停止」"""


def _tree_size(path):
    """要搬的字节总数（算不出来就返回 0，退化成按项计数）"""
    try:
        if os.path.isfile(path):
            return os.path.getsize(path)
    except OSError:
        return 0
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def _copy_file_progress(src, dst, tick, should_stop=None):
    with open(src, 'rb') as fi, open(dst, 'wb') as fo:
        while True:
            if should_stop is not None and should_stop():
                raise Cancelled()
            buf = fi.read(_CHUNK)
            if not buf:
                break
            fo.write(buf)
            if tick:
                tick(len(buf))
    try:
        shutil.copystat(src, dst)
    except OSError:
        pass
    # 复制完核对字节数：不一致就当作失败，让上层删掉目标、保留来源
    try:
        if os.path.getsize(dst) != os.path.getsize(src):
            raise OSError('复制后大小校验不一致，已保留原文件')
    except OSError:
        raise


def _copy_dir_progress(src, dst, tick, should_stop=None):
    os.makedirs(dst, exist_ok=True)
    for name in os.listdir(src):
        if should_stop is not None and should_stop():
            raise Cancelled()
        s = os.path.join(src, name)
        d = os.path.join(dst, name)
        if os.path.isdir(s) and not os.path.islink(s):
            _copy_dir_progress(s, d, tick, should_stop)
        else:
            _copy_file_progress(s, d, tick, should_stop)
    try:
        shutil.copystat(src, dst)
    except OSError:
        pass


def _move_with_progress(src, dst, tick=None, should_stop=None):
    """等价 shutil.move，但跨盘复制时能按字节回报进度、能中途取消"""
    try:
        os.rename(src, dst)
        return
    except OSError:
        pass
    try:
        if os.path.isdir(src):
            _copy_dir_progress(src, dst, tick, should_stop)
            shutil.rmtree(src, ignore_errors=True)
        else:
            _copy_file_progress(src, dst, tick, should_stop)
            os.remove(src)
    except BaseException:
        # 复制失败或被取消：别在目标留半成品，来源保持不动
        try:
            if os.path.isdir(dst) and not os.path.islink(dst):
                shutil.rmtree(dst, ignore_errors=True)
            elif os.path.exists(dst):
                os.remove(dst)
        except OSError:
            pass
        raise


def _drive_of(path):
    try:
        return os.path.splitdrive(os.path.abspath(path))[0].lower()
    except Exception:
        return ''


def estimate_need(items, selected_indices, target_root):
    """估算跨盘复制需要的字节数（同盘 rename 不占空间）"""
    need = 0
    for i in selected_indices:
        if not (0 <= i < len(items)):
            continue
        it = items[i]
        src, dst = it.get('src'), it.get('dst')
        if not src or not dst or not os.path.exists(src):
            continue
        if _drive_of(src) == _drive_of(dst):
            continue
        need += _tree_size(src)
    return need


def free_space(path):
    """目标盘剩余字节；UNC 之类算不出来就返回 None（不做判断）"""
    try:
        drive = os.path.splitdrive(os.path.abspath(path))[0]
        root = (drive + os.sep) if drive else os.path.abspath(path)
        return shutil.disk_usage(root).free
    except Exception:
        return None


def _size_text(n):
    """人类可读的大小（预检文案用，小文件不要显示 0.0 GB）"""
    gb = n / 1024 ** 3
    if gb >= 1:
        return f'{gb:.1f} GB'
    mb = n / 1024 ** 2
    if mb >= 1:
        return f'{mb:.0f} MB'
    return f'{max(1, int(n / 1024))} KB'


def check_space(items, selected_indices, target_root, reserve_mb=200):
    """执行前的空间预检：够就返回 None，不够返回要说的话（list of lines）"""
    need = estimate_need(items, selected_indices, target_root)
    if need <= 0:
        return None
    free = free_space(target_root)
    if free is None:
        return None
    reserve = reserve_mb * 1024 * 1024
    if need + reserve <= free:
        return None
    drive = _drive_of(target_root)
    where = f'（{drive.upper()}）' if re.fullmatch(r'[a-z]:', drive) else ''
    return [f'本次需要复制 {_size_text(need)}，目标盘{where}只剩 {_size_text(free)}。',
            '',
            f'还差 {_size_text(need + reserve - free)}（已预留 {reserve_mb} MB 余量）。',
            '先腾出空间再点「执行整理」，这次没有移动任何文件。']


def _manifest_path(tag):
    """提前生成一个独立的清单路径，崩溃前也能定位到这份记录"""
    try:
        os.makedirs(UNDO_DIR, exist_ok=True)
        base = time.strftime('%Y%m%d_%H%M%S')
        p = os.path.join(UNDO_DIR, f'manifest_{base}.json')
        k = 1
        while os.path.exists(p):
            p = os.path.join(UNDO_DIR, f'manifest_{base}_{k}.json')
            k += 1
        return p
    except OSError:
        return None


def _write_manifest(mpath, manifest):
    """原子写：先写临时文件再替换，避免断电留下半截 JSON"""
    if not mpath or not manifest.get('moves'):
        return False
    tmp = mpath + '.tmp'
    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(manifest, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, mpath)
        return True
    except Exception:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        return False


def _node_index(nid):
    """nid 形如 'n12'，编号即 DFS 次序，可直接当 items 索引"""
    try:
        return int(str(nid)[1:])
    except (TypeError, ValueError):
        return None


def _iter_desc(items, idx):
    """按 DFS 交出 idx 的所有后代索引"""
    for cid in items[idx].get('children') or []:
        ci = _node_index(cid)
        if ci is None or not (0 <= ci < len(items)):
            continue
        yield ci
        for g in _iter_desc(items, ci):
            yield g


def _subtree_fully_selected(items, idx, sel):
    """这个文件夹下的可执行节点是否全被勾选（全勾才能整目录一次搬）"""
    for ci in _iter_desc(items, idx):
        if items[ci].get('status') == 'ready' and ci not in sel:
            return False
    return True


def _has_flatten_desc(items, idx):
    """子树里有没有容器（flatten）。有的话不能整目录搬：
    整目录会把容器那层原样带过去，和预览算出来的 dst（容器不占层）对不上。"""
    for ci in _iter_desc(items, idx):
        if items[ci].get('flatten'):
            return True
    return False


def _apply_tree_renames(items, idx, dst_root, failed):
    """整目录移动后，把子树里改过名的文件在目标位置改名；返回可撤销记录"""
    out = []
    root = items[idx]
    for ci in _iter_desc(items, idx):
        nd = items[ci]
        new_name = nd.get('rename')
        if not new_name or nd['kind'] != 'file':
            continue
        try:
            rel = os.path.relpath(nd['src'], root['src'])
        except ValueError:
            continue
        cur = os.path.join(dst_root, rel)
        if not os.path.exists(cur):
            continue
        tgt = os.path.join(os.path.dirname(cur), new_name)
        if os.path.abspath(tgt) == os.path.abspath(cur):
            continue
        if os.path.lexists(tgt):
            failed.append({'src': cur, 'reason': '目标已有同名文件，保持原名'})
            continue
        try:
            os.rename(cur, tgt)
            out.append({'path': tgt, 'old': os.path.basename(cur)})
        except OSError as e:
            failed.append({'src': cur, 'reason': f'改名失败：{e}'})
    return out


def execute_plan(items, selected_indices, tag='整理', progress=None,
                 should_stop=None):
    """执行计划。勾选的文件夹整包移动（保留内部结构）；半勾的只搬勾选的后代；
    容器（flatten）不整包搬，逐项落到上级。
    progress(text, frac)：给界面报进度（工作线程里调用，别碰控件）。
    should_stop()：返回真时停下，已搬的照常记清单、可以撤销。"""
    moved, skipped, failed = [], [], []
    cancelled = False
    sel = {i for i in selected_indices if 0 <= i < len(items)
           and items[i].get('kind') in ('folder', 'file')}
    # 勾了一个文件夹 = 连同它的可执行后代一起（界面里勾父级本来就会级联勾子孙，
    # 取消某个子项时父级也会自动取消）。这里统一补齐，避免「只传顶层 → 子孙都不在 sel
    # → 一层层递归下去什么都没搬，还报 0 失败」这种静默空转。
    for i in list(sel):
        for ci in _iter_desc(items, i):
            if items[ci].get('status') == 'ready':
                sel.add(ci)
    def _has_sel_ancestor(i):
        p = _node_index(items[i].get('parent'))
        while p is not None:
            if p in sel:
                return True
            p = _node_index(items[p].get('parent'))
        return False

    todo = [i for i in sorted(sel) if items[i].get('status') == 'ready']
    tops = [i for i in todo if not _has_sel_ancestor(i)]
    total = max(1, len(tops) or len(todo) or len(sel))
    # 清单路径在开始前就定好；每搬完一项立即落盘，崩溃也能回退已完成部分
    mpath = _manifest_path(tag)
    if not mpath:
        # 清单建不起来就没有回退能力：宁可不搬，也不静默失去可逆性
        return {'moved': [], 'skipped': [], 'failed': [], 'manifest': None,
                'cancelled': False, 'remaining': len(todo),
                'error': ['无法创建撤销清单目录（配置目录下的 undo 文件夹不可写）。',
                          '',
                          '为避免整理后无法回退，本次没有移动任何文件。',
                          '请检查磁盘空间、目录权限或安全软件拦截后重试。']}
    manifest = {'tag': tag, 'time': time.strftime('%Y-%m-%d %H:%M:%S'), 'moves': [],
                'created_dirs': []}

    def persist():
        _write_manifest(mpath, manifest)

    done = [0]
    # 进度按「当前第几个顶层项 + 该项已搬字节 / 该项总字节」算。
    # 一个顶层项可能被拆成几十个文件逐个搬（含容器、半勾），所以不能拿文件个数当分母，
    # 否则会算出 200%、300% 这种越界进度。
    pos = {'i': 0, 'got': 0, 'size': 0, 'name': ''}
    last = [0.0, 0.0]

    def _emit(frac, name=None, force=False):
        if not progress:
            return
        now = time.time()
        if not force and now - last[0] < 0.12 and frac - last[1] < 0.005:
            return
        last[0], last[1] = now, frac
        progress(f'正在整理 {min(total, pos["i"] + 1)}/{total} · '
                 f'{name or pos["name"]}', frac)

    def tick(n):
        pos['got'] += n
        if not progress or pos['size'] <= 0:
            return
        inner = min(1.0, pos['got'] / pos['size'])
        _emit(min(1.0, (pos['i'] + inner) / total))

    def move_one(idx):
        """搬一个节点（文件夹整目录，文件单个），返回 False 表示该停"""
        nonlocal cancelled
        nd = items[idx]
        src, dst = nd['src'], nd.get('dst')
        name = os.path.basename(src.rstrip('\\/')) or src
        if not dst:
            return True
        try:
            if not os.path.exists(src):
                skipped.append({'src': src, 'reason': '来源不存在（可能已被移动）'})
                return True
            if os.path.abspath(dst) == os.path.abspath(src):
                skipped.append({'src': src, 'reason': '已就位，跳过'})
                return True
            if nd['kind'] == 'folder' and is_within(src, dst):
                skipped.append({'src': src, 'reason': '目标位置在来源内部，跳过'})
                return True
            # 目标文件夹已存在 → 把内容并进去（同名内层文件跳过）
            if nd['kind'] == 'folder' and os.path.isdir(dst):
                before = len(manifest['moves'])
                try:
                    _merge_dir(src, dst, manifest['moves'], skipped, failed,
                               tick, should_stop, persist)
                except Cancelled:
                    cancelled = True
                n = len(manifest['moves']) - before
                if n:
                    moved.append({'src': src, 'dst': dst, 'merged': n})
                if cancelled:
                    return False
                done_rens = _apply_tree_renames(items, idx, dst, failed)
                if done_rens:
                    manifest.setdefault('renames', []).extend(done_rens)
                persist()
                return True
            if os.path.lexists(dst):
                skipped.append({'src': src,
                                'reason': f'目标已存在，跳过（原文件未动）：{dst}'})
                return True
            _ensure_dir(os.path.dirname(dst), manifest['created_dirs'])
            _move_with_progress(src, dst, tick, should_stop)
            done_rens = _apply_tree_renames(items, idx, dst, failed)
            mv = {'src': src, 'dst': dst}
            if done_rens:
                mv['renames'] = done_rens
            manifest['moves'].append(mv)
            persist()
            moved.append({'src': src, 'dst': dst})
        except Cancelled:
            cancelled = True
            skipped.append({'src': src, 'reason': '已停止（当前文件保留在来源处）'})
            # 停下来时别在目标留下刚建出来的空剧夹
            try:
                parent = os.path.dirname(dst)
                if parent and os.path.isdir(parent) and not os.listdir(parent):
                    os.rmdir(parent)
            except OSError:
                pass
            return False
        except Exception as e:
            failed.append({'src': src, 'reason': str(e)})
        return True

    def run(idx):
        """按树执行：返回 False 表示该停"""
        nonlocal cancelled
        if should_stop is not None and should_stop():
            cancelled = True
            return False
        nd = items[idx]
        if nd.get('status') == 'info':
            return True
        if nd.get('status') == 'skip':
            if idx in sel:
                skipped.append({'src': nd['src'], 'reason': nd.get('note') or '跳过'})
            return True
        if nd['kind'] == 'file':
            if idx not in sel:
                return True
            return move_one(idx)
        if not nd.get('flatten') and idx in sel \
                and _subtree_fully_selected(items, idx, sel) \
                and not _has_flatten_desc(items, idx):
            return move_one(idx)
        for cid in nd.get('children') or []:
            ci = _node_index(cid)
            if ci is None:
                continue
            if not run(ci):
                return False
        return True

    for root_idx in range(len(items)):
        if items[root_idx].get('parent') is not None:
            continue
        if root_idx in tops:
            pos['i'] = done[0]
            pos['got'] = 0
            pos['name'] = os.path.basename(
                items[root_idx]['src'].rstrip('\\/')) or items[root_idx]['src']
            pos['size'] = _tree_size(items[root_idx]['src']) if progress else 0
            _emit(min(1.0, pos['i'] / total), pos['name'])
        if not run(root_idx):
            break
        if root_idx in tops:
            done[0] += 1          # 顶层项整棵处理完才算推进一格
            pos['i'] = done[0]
            _emit(min(1.0, done[0] / total), pos['name'], force=True)
    if progress and not cancelled and done[0] >= len(tops):
        _emit(1.0, pos['name'], force=True)
    manifest_warning = None
    if manifest['moves']:
        if not _write_manifest(mpath, manifest):
            mpath = None
            manifest_warning = ('清单写入失败：已整理 {} 项，但撤销清单没能落盘，'
                                '暂时无法在「历史整理记录」里回退。'.format(
                                    len(manifest['moves'])))
    write_log('整理', moved, skipped, failed)
    return {'moved': moved, 'skipped': skipped, 'failed': failed, 'manifest': mpath,
            'cancelled': cancelled, 'remaining': max(0, len(tops) - done[0]),
            'items_done': done[0], 'items_selected': len(tops),
            'manifest_warning': manifest_warning}


def _prune_created_dirs(manifest):
    """撤销后清理空文件夹：优先删本次新建的；老清单没记录就删 dst 的父级空夹"""
    n = 0
    for d in sorted(manifest.get('created_dirs') or [], key=len, reverse=True):
        try:
            os.rmdir(d)
            n += 1
        except OSError:
            pass
    if not manifest.get('created_dirs'):
        seen = set()
        for mv in manifest.get('moves') or []:
            parent = os.path.dirname((mv.get('dst') or '').rstrip('\\/'))
            if not parent or parent in seen:
                continue
            seen.add(parent)
            try:
                if os.path.isdir(parent) and not os.listdir(parent):
                    os.rmdir(parent)
                    n += 1
            except OSError:
                pass
    return n


def list_manifests(limit=40):
    """撤销历史：按时间倒序（最新在前）返回最近的清单概要"""
    out = []
    try:
        names = [n for n in os.listdir(UNDO_DIR)
                 if n.startswith('manifest_') and n.endswith('.json')]
    except OSError:
        return out
    names.sort(reverse=True)
    for n in names[:limit]:
        p = os.path.join(UNDO_DIR, n)
        try:
            with open(p, 'r', encoding='utf-8') as f:
                mf = json.load(f)
        except Exception:
            continue
        moves = mf.get('moves') or []
        dirs = []
        for mv in moves:
            d = os.path.basename(os.path.dirname((mv.get('dst') or '').rstrip('\\/')))
            if d and d not in dirs:
                dirs.append(d)
        out.append({'path': p, 'time': mf.get('time') or '',
                    'tag': mf.get('tag') or '整理', 'n': len(moves),
                    'reverted': bool(mf.get('reverted')),
                    'ndirs': len(dirs), 'dirs': dirs[:4],
                    'names': [os.path.basename(m.get('dst') or '') for m in moves[:3]]})
    return out


def load_manifest(path):
    """读整份清单（面板里点开一条看文件明细时才用）"""
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return None


def mark_reverted(mpath):
    """把一条记录标成已回退，面板里变灰不可点"""
    try:
        with open(mpath, 'r', encoding='utf-8') as f:
            mf = json.load(f)
        mf['reverted'] = True
        with open(mpath, 'w', encoding='utf-8') as f:
            json.dump(mf, f, ensure_ascii=False, indent=1)
        return True
    except Exception:
        return False


def save_manifest(moves, tag='撤销'):
    """把一次回退写成新的清单（反向的），这样回退本身也能再撤销"""
    if not moves:
        return None
    mf = {'tag': tag, 'time': time.strftime('%Y-%m-%d %H:%M:%S'),
          'moves': moves, 'created_dirs': []}
    try:
        os.makedirs(UNDO_DIR, exist_ok=True)
        base = time.strftime('%Y%m%d_%H%M%S')
        p = os.path.join(UNDO_DIR, f'manifest_{base}.json')
        k = 1
        while os.path.exists(p):
            p = os.path.join(UNDO_DIR, f'manifest_{base}_{k}.json')
            k += 1
        with open(p, 'w', encoding='utf-8') as f:
            json.dump(mf, f, ensure_ascii=False, indent=1)
        return p
    except Exception:
        return None


def undo_many(paths, progress=None):
    """按给定顺序（最新在前）逐条回退；回退结果另存一条可再撤销的记录"""
    total = max(1, len(paths))
    res = {'restored': [], 'skipped': [], 'failed': [], 'pruned': 0,
           'reps': [], 'back': None}
    for k, p in enumerate(paths):
        if progress:
            progress(f'正在回退 {k + 1}/{total}', k / total)
        r = undo_manifest(p)
        res['restored'] += r['restored']
        res['skipped'] += r['skipped']
        res['failed'] += r['failed']
        res['pruned'] += r.get('pruned_dirs') or 0
        res['reps'].append({'path': p, 'restored': len(r['restored'])})
        if not r['failed']:
            mark_reverted(p)
    # 回退的每一步都是「把 dst 搬回 src」，所以这份还原记录本身就是可再执行的清单
    back = [{'src': r['src'], 'dst': r['dst']} for r in res['restored']]
    res['back'] = save_manifest(back, '撤销')
    if progress:
        progress('回退完成', 1.0)
    return res


def undo_manifest(mpath):
    """按清单反向移动，撤销一次整理"""
    restored, skipped, failed = [], [], []
    try:
        with open(mpath, 'r', encoding='utf-8') as f:
            manifest = json.load(f)
    except Exception as e:
        return {'restored': [], 'skipped': [], 'failed': [{'src': mpath, 'reason': f'清单读取失败：{e}'}]}
    # 合并进已有剧夹时改过的包内文件名，先改回去
    for r in reversed(manifest.get('renames') or []):
        pth, old_name = r.get('path'), r.get('old')
        if not pth or not old_name or not os.path.exists(pth):
            continue
        back = os.path.join(os.path.dirname(pth), old_name)
        if os.path.abspath(back) == os.path.abspath(pth):
            continue
        if os.path.lexists(back):
            skipped.append({'src': pth, 'reason': '包内已有同名文件，无法改回原名'})
            continue
        try:
            os.rename(pth, back)
        except OSError as e:
            failed.append({'src': pth, 'reason': str(e)})
    for mv in reversed(manifest.get('moves', [])):
        src, dst = mv['src'], mv['dst']
        # 先把包内改过名的文件改回原名，再整体搬回原位
        for r in reversed(mv.get('renames') or []):
            p, old = r.get('path'), r.get('old')
            if not p or not old or not os.path.exists(p):
                continue
            back = os.path.join(os.path.dirname(p), old)
            if os.path.abspath(back) == os.path.abspath(p):
                continue
            if os.path.lexists(back):
                skipped.append({'src': p, 'reason': '包内已有同名文件，无法改回原名'})
                continue
            try:
                os.rename(p, back)
            except OSError as e:
                failed.append({'src': p, 'reason': str(e)})
        try:
            if not os.path.exists(dst):
                skipped.append({'src': dst, 'reason': '已不存在，无需还原'})
                continue
            if os.path.lexists(src):
                skipped.append({'src': dst, 'reason': '原位置已存在同名内容，无法自动还原'})
                continue
            os.makedirs(os.path.dirname(src), exist_ok=True)
            shutil.move(dst, src)
            restored.append({'src': dst, 'dst': src})
        except Exception as e:
            failed.append({'src': dst, 'reason': str(e)})
    pruned = _prune_created_dirs(manifest)
    write_log('撤销整理', restored, skipped, failed,
              extra=f'清单：{mpath} · 清理空文件夹 {pruned} 个')
    return {'restored': restored, 'skipped': skipped, 'failed': failed,
            'pruned_dirs': pruned}
