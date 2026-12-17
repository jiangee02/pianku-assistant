# -*- coding: utf-8 -*-
"""文件名解析：剧名识别、集数提取、干扰词剥离"""
import os
import re
from collections import Counter, defaultdict

VIDEO_EXTS = {'.mp4', '.mkv', '.avi', '.mov', '.wmv', '.flv', '.ts', '.m2ts',
              '.webm', '.m4v', '.rmvb', '.mpg', '.mpeg', '.3gp'}

# 中文干扰词（子串匹配，从剧名候选中剥离）
NOISE_CN = [
    '完整版', '完整剧集', '完整无删减', '未删减版', '未删减', '删减版', '高清修复版', '高清修复',
    '高清版', '高清', '超清', '蓝光', '标清', '无损', '修复版', '重制版', '加长版', '导演剪辑版',
    '珍藏版', '豪华版', '国语版', '粤语版', '国语', '粤语', '中文字幕', '双语字幕', '中字', '双语',
    '字幕组', '内嵌字幕', '短剧集', '付费短剧', '短剧', '网剧', '剧场版', '会员专享', '免费看', '免购',
    '白嫖', '网盘', '夸克', '阿里云盘', '百度网盘', '迅雷', '资源', '分享', '持续更新', '独家首发',
    '独家', '首发', '更新', '日更', '推荐', '收藏', '关注', '点赞', '主页', '更多精彩', '精彩',
    '全集', '全季', '合集', '合辑', '完结篇', '完结', '连载中', '全场', '任意点播', '点播',
    '转码', '重编码', '压制版', '压制', '副本', '备份', '拷贝', '搬运', '转载', '二创', '解说',
    '内容', '视频', '片源', '正版', '套路', '剧场', '在线', '观看',
    '原版', '原盘', '高码', '低码', '纯净版', '无广告', '绿色版', '出品', '自制',
    '微短剧', '抖音', '快手', '哔哩', '完整', '番外', '彩蛋', '花絮', '幕后', '正片',
    '无第三方水印', '水印', '原档', '全网',
]
# ASCII 干扰词（词边界匹配）
NOISE_EN = [
    '4k', '8k', '2160p', '1080p', '1080i', '720p', '480p', '360p', '240p',
    'hd', 'sd', 'hdr', 'dolby', 'atmos', 'hevc', 'h265', 'h264', 'x264', 'x265',
    'aac', 'flac', 'mp3', 'webdl', 'web', 'bluray', 'remux', 'encode', 'repack',
    'proper', 'internal', 'vip', 'svip', 'kb', 'mb', 'gb', 'tb', 'new', 'wm',
    'part', 'vol', 'volume', 'fps', 'uhd', 'sdr', 'rip', 'webrip', 'hdrip',
    'hdtv', 'dvdrip', 'av1', 'chs', 'cht', 'eng', 'sub', 'subs',
    'mp4', 'mkv', 'avi', 'mov', 'wmv', 'flv', 'm4v',
]

# 生效词表（默认=内置词表；设置页可通过 apply_noise_config 整体覆盖）
_CN_EFFECTIVE = None
_EN_EFFECTIVE = None


def apply_noise_config(cn_list=None, en_list=None):
    """传入 None 用内置默认词表；传列表则整体覆盖（设置页自定义干扰词）"""
    global _CN_EFFECTIVE, _EN_EFFECTIVE
    _CN_EFFECTIVE = list(NOISE_CN) if cn_list is None else [w for w in cn_list if w]
    _EN_EFFECTIVE = list(NOISE_EN) if en_list is None else [w for w in en_list if w]


def effective_cn():
    return list(NOISE_CN) if _CN_EFFECTIVE is None else list(_CN_EFFECTIVE)


def effective_en():
    return list(NOISE_EN) if _EN_EFFECTIVE is None else list(_EN_EFFECTIVE)

BRACKET_RE = re.compile(r'[【\[]([^【】\[\]()（）]*)[】\]]|[（(]([^【】\[\]()（）]*)[）)]')
QUALITY_RE = re.compile(r'(?<![0-9A-Za-z])\d{3,4}\s*[pPiI](?![0-9A-Za-z])')
YEAR_RE = re.compile(r'(19|20)\d{2}')
SEP_RE = re.compile(r'[\s\-_·•~—–|/\\:：,，.。!！?？*#"\'=+&%$@^『』「」《》<>（）()\[\]【】]+')
CJK_RE = re.compile(r'[\u4e00-\u9fff]')
# emoji / 装饰符号（✅🈲🈚♠♀➤④⭐ 等不参与标题）
EMOJI_RE = re.compile(
    '[\U0001F000-\U0001FAFF\U0001FB00-\U0001FBFF'
    '\u2600-\u27BF\u2B00-\u2BFF\u2190-\u21FF\u2900-\u297F'
    '\u3200-\u33FF\uFE0F\u200D\u20E3\u200B-\u200F]+')


def _is_noise_group(text):
    """判断括号组内容是否属于干扰信息（画质词/集数/年份/宣传词/上下部标记）"""
    t = (text or '').lower().strip()
    if not t:
        return True
    for w in (_CN_EFFECTIVE if _CN_EFFECTIVE is not None else NOISE_CN):
        if w in t:
            return True
    for w in (_EN_EFFECTIVE if _EN_EFFECTIVE is not None else NOISE_EN):
        if re.search(r'(?<![a-z0-9])' + re.escape(w) + r'(?![a-z0-9])', t):
            return True
    if QUALITY_RE.search(t):
        return True
    if YEAR_RE.fullmatch(t):
        return True
    if re.fullmatch(r'[上中下部]', t):
        return True
    if re.fullmatch(r'\s*(全)?\s*\d{1,4}\s*(?:[-~到至]\s*\d{1,4})?\s*集?\s*', t):
        return True
    return False


_CN_DIGITS = {'零': 0, '一': 1, '二': 2, '两': 2, '三': 3, '四': 4, '五': 5,
              '六': 6, '七': 7, '八': 8, '九': 9}


def _cn2num(s):
    """中文数字转阿拉伯数字（支持到 九百九十九）"""
    s = (s or '').strip()
    if not s:
        return None
    if s.isdigit():
        return int(s)
    total, num = 0, 0
    for ch in s:
        if ch in _CN_DIGITS:
            num = _CN_DIGITS[ch]
        elif ch == '十':
            total += (num or 1) * 10
            num = 0
        elif ch == '百':
            total += (num or 1) * 100
            num = 0
        elif ch == '零':
            continue
        else:
            return None
    return total + num


def looks_like_title(title, key):
    """一个剥好的名称是否配得上当「剧名/系列名」。
    中文直接认可；纯字母名要求 ≥4 位、含 ≥3 连续字母、数字占比低（防乱码名）。"""
    if not key or len(key) < 2 or key.isdigit():
        return False
    if CJK_RE.search(title):
        return True
    if len(title) >= 4 and re.search(r'[A-Za-z]{3,}', title):
        digits = sum(c.isdigit() for c in title)
        if digits <= len(title) * 0.34:
            return True
    return False


# 下载器/浏览器重名时加的「副本号」尾缀：(2) （3） [1]【2】 - 副本 / - Copy
# 它不是集号，读集数前先摘掉，否则「黑暗圣经 01 (2).mp4」会被判成「没有集号」，
# 查重时掉进「无集数」那一组，跟原片永远碰不上。
#
# 但括号里那个数字**也有可能是集号**（「剧名 (2).mp4」＝第2集）。所以分两种情况：
#   - 带「副本 / 拷贝 / Copy」字样的：没有歧义，总是剥；
#   - 纯括号数字：只有括号前面**还有别的集号线索**（数字、集/话/回/期、EP）时才剥，
#     否则原样保留，交给 normal 规则去读——「剧名 (2)」仍然按第2集处理。
_COPY_WORD_RE = re.compile(r'(?:\s*[-_—–]\s*(?:副本|拷贝|备份|copy))\s*$', re.I)
_COPY_NUM_RE = re.compile(r'\s*[（(\[【]\s*(\d{1,2})\s*[)）\]】]\s*$')
_EP_HINT_RE = re.compile(r'[0-9]|[集话話回期]|(?i:ep)')


def strip_copy_tail(stem):
    """去掉文件名末尾的「副本号/副本字样」。
    只剥有歧义保护的那种：括号数字前面必须还有集号线索，单独一个 (2) 不动。"""
    s = (stem or '').strip()
    for _ in range(2):                       # 「01 (2) (3)」这种叠两层也处理掉
        m = _COPY_WORD_RE.search(s)
        if m:
            s = s[:m.start()].strip()
            continue
        m = _COPY_NUM_RE.search(s)
        if m and _EP_HINT_RE.search(s[:m.start()]):
            s = s[:m.start()].strip()
            continue
        break
    return s


def extract_episode_full(name):
    """提取集数，返回 (起始集 或 None, 是否多集打包, 结束集 或 None)。
    结束集只在区间写法（第1-7集 / ep1-4 / 1-4.mp4）时有值。
    区间模式优先于单集模式；捕获组不含前导零。"""
    stem = strip_copy_tail(os.path.splitext(os.path.basename(name))[0])
    # 区间标记「第1_6集」/「第1.6集」（下划线/点分隔）：
    # 末尾带 _N 尾巴（如 ..._第1_6集_..._3.mp4）时，N 才是真实集数；
    # 没尾巴则整包都是同一区间，按区间处理。
    m = re.search(r'第\s*(\d{1,4})\s*[_．.、]\s*(\d{1,4})\s*[集话話回期]', stem)
    if m:
        tail = re.search(r'[\s._\-](\d{1,3})\s*$', stem)
        if tail:
            return int(tail.group(1)), False, None
        return int(m.group(1)), True, int(m.group(2))
    # ---- 区间优先 ----
    m = re.search(r'第\s*(\d{1,4})\s*[-~到至]\s*(\d{1,4})\s*[集话話回期]', stem)
    if m:
        return int(m.group(1)), True, int(m.group(2))
    m = re.search(r'(?<!全)(?<!\d)(\d{1,4})\s*[-~]\s*(\d{1,4})\s*集', stem)
    if m:
        return int(m.group(1)), True, int(m.group(2))
    # 英文区间：ep1-4 / EP01-04
    m = re.search(r'(?<![0-9A-Za-z])(?i:ep)\.?[\s_-]*(?<!\d)(\d{1,4})\s*[-~]\s*(\d{1,4})\b', stem)
    if m:
        return int(m.group(1)), True, int(m.group(2))
    # 词尾黏连区间：示例剧A1-4 / 第1-6
    m = re.search(r'(?<=[0-9A-Za-z\u4e00-\u9fff])(?<!\d)[\s._\-]*(\d{1,4})\s*[-~]\s*(\d{1,4})\s*$', stem)
    if m:
        return int(m.group(1)), True, int(m.group(2))
    # 裸尾区间：1-4.mp4 / 20-29.mp4
    m = re.search(r'(?<!\d)(\d{1,4})\s*[-~]\s*(\d{1,4})(?!\d)\s*$', stem)
    if m:
        return int(m.group(1)), True, int(m.group(2))
    # ---- 单集 ----
    m = re.search(r'第\s*(\d{1,4})\s*[集话話回期]', stem)
    if m:
        return int(m.group(1)), False, None
    m = re.search(r'第\s*([一二三四五六七八九十百零]{1,6})\s*[集话話回期]', stem)
    if m:
        n = _cn2num(m.group(1))
        if n is not None:
            return n, False, None
    m = re.search(r'(?<![0-9A-Za-z])(?:EP?|ep?)\.?[\s_-]*(\d{1,4})(?!\d)', stem)
    if m:
        return int(m.group(1)), False, None
    m = re.search(r'(?i)(?<![0-9A-Za-z])S\d{1,2}\s*E\s*(\d{1,4})\b', stem)
    if m:
        return int(m.group(1)), False, None
    m = re.search(r'(?<!全)(?<!\d)(\d{1,4})\s*集(?!\d)', stem)
    if m:
        return int(m.group(1)), False, None
    m = re.fullmatch(r'\s*(\d{1,4})\s*', stem)
    if m:
        return int(m.group(1)), False, None
    m = re.search(r'[\s\-_.·](\d{1,4})\s*$', stem)
    if m:
        return int(m.group(1)), False, None
    m = re.match(r'^\s*(\d{1,4})[\s\-_.·]', stem)
    if m:
        return int(m.group(1)), False, None
    # 中文字后面直接跟小数字（如 完整版01），排除年份/大编号
    if '集' not in stem and '话' not in stem:
        m = re.search(r'[\u4e00-\u9fff](\d{1,3})\s*$', stem)
        if m and int(m.group(1)) <= 300:
            return int(m.group(1)), False, None
    return None, False, None


def extract_episode(name):
    """向后兼容：只取 (集数, 是否多集打包)"""
    ep, rng, _end = extract_episode_full(name)
    return ep, rng


# 尾部紧跟数字也不能当集数的词（版本号、分卷、季、CD 之类）
_TAIL_NOT_EP = {
    'v', 'ver', 'version', 'part', 'pt', 'vol', 'volume',
    'cd', 'disc', 'disk', 'season', 's', 'no', 'num', 'bit',
}
# 明确的集数标记：有这些写法就按 extract_episode_full 的结果走
_MARK_RE = re.compile(
    r'第\s*(?:\d{1,4}|[一二三四五六七八九十百零]{1,6})\s*(?:[-~到至_．.]\s*'
    r'(?:\d{1,4}|[一二三四五六七八九十百零]{1,6}))?\s*[集话話回期]'
    r'|(?<![0-9A-Za-z])(?i:ep)\.?[\s_-]*\d{1,4}'
    r'|(?i:(?<![0-9A-Za-z])s\d{1,2}\s*e\s*\d{1,4})'
    r'|(?<!全)(?<!\d)\d{1,4}\s*[-~]\s*\d{1,4}\s*集'
    r'|(?<=[0-9A-Za-z\u4e00-\u9fff])[\s._\-]*\d{1,4}\s*[-~]\s*\d{1,4}\s*$')
# 花絮/预告这类非正片
_SPECIAL_RE = re.compile(r'花絮|预告|彩蛋|幕后|番外|特辑|片花|先导|片头|片尾')
# 明显不是正片的名字（没有集数标记时，里面的数字别当集号）
_NOT_MAIN_RE = re.compile(r'花絮|预告|彩蛋|幕后|番外|特辑|片花|先导|片头|片尾'
                          r'|完整版|未删减|合集|抢先|片名|海报|封面')


def _tail_episode(stem):
    """没有集数标记时，从右往左找「以 1-3 位数字结尾」的段当集号。
    返回 (集号, 那一段原文)，找不到返回 None。
    排除：年份、画质/编码、版本词（v2/part2/cd1）、花絮/预告这类非正片。"""
    parts = [p for p in re.split(r'[\s\-_.·|/~—–,，、\[\]【】()（）]+', stem) if p.strip()]
    for tok in reversed(parts):
        m = re.search(r'(?<!\d)(\d{1,3})$', tok)
        if not m:
            continue
        n = int(m.group(1))
        core = tok[:m.start()].strip()
        low = core.lower()
        if core and (low in _TAIL_NOT_EP or low.endswith(('part', 'vol', 'version'))):
            return None
        if core and _is_noise_group(tok):
            return None
        if 1900 <= n <= 2099 or n == 0 or n > 300:
            return None
        return n, tok
    return None


def extract_episode_loose(name, with_confidence=False):
    """整理页改名用的宽松版：有集数标记走标记规则；没有就从尾部数字里挑一个。
    查重页仍用 extract_episode_full（不影响既有分组）。
    with_confidence=True 时多返回一项：True=有明确集数标记，False=从尾部数字推测。"""
    stem = strip_copy_tail(os.path.splitext(os.path.basename(name))[0])
    ep, rng, end = extract_episode_full(name)
    if ep is not None:
        # 「完整版2」「花絮2」这类没有集数标记的，不当作正片集号
        if not _MARK_RE.search(stem) and _NOT_MAIN_RE.search(stem):
            return (None, False, None, False) if with_confidence else (None, False, None)
        # 1080/2160 这种没写单位的分辨率，别当集号
        if ep > 300 and not _MARK_RE.search(stem):
            return (None, False, None, False) if with_confidence else (None, False, None)
        return (ep, rng, end, True) if with_confidence else (ep, rng, end)
    got = _tail_episode(stem)
    if not got:
        return (None, False, None, False) if with_confidence else (None, False, None)
    n, tok = got
    if _SPECIAL_RE.search(tok):
        return (None, False, None, False) if with_confidence else (None, False, None)
    return (n, False, None, False) if with_confidence else (n, False, None)


def clean_title(raw):
    """从文件/文件夹名提取剧名候选"""
    s = raw or ''
    stem, ext = os.path.splitext(s)
    if ext and len(ext) <= 6:
        s = stem
    # 《》书名号：第一个非干扰的书名号内容就是标题本体（多书名号取第一个）
    groups = re.findall(r'《([^《》]*)》', s)
    picked = next((g for g in groups if g.strip() and not _is_noise_group(g)), None)
    if picked is not None:
        s = picked
    else:
        s = s.replace('《', ' ').replace('》', ' ')
    # emoji / 装饰符号剥离
    s = EMOJI_RE.sub(' ', s)

    # 1) 括号组：干扰内容的整体去掉，剧名类的保留内容
    def _repl(m):
        content = m.group(1) if m.group(1) is not None else m.group(2)
        if _is_noise_group(content):
            return ' '
        return ' ' + (content or '') + ' '
    s = BRACKET_RE.sub(_repl, s)

    # 2) 集数模式（含中文数字：第三集/第二十三集）
    s = re.sub(r'第\s*(?:0*\d{1,4}|[一二三四五六七八九十百零]{1,6})\s*'
               r'(?:[-~到至]\s*(?:0*\d{1,4}|[一二三四五六七八九十百零]{1,6}))?\s*'
               r'[集话話回期]', ' ', s)
    s = re.sub(r'(?<![0-9A-Za-z])(?:EP?|ep?)\.?[\s_-]*0*\d{1,4}(?!\d)集?', ' ', s)
    s = re.sub(r'(?i)(?<![0-9A-Za-z])S\d{1,2}\s*E\s*0*\d{1,4}\b', ' ', s)
    s = re.sub(r'(?i)(?<![0-9A-Za-z])(?:part|vol(?:ume)?)\.?\s*\d*(?![0-9A-Za-z])', ' ', s)
    s = re.sub(r'(?<!全)\b0*\d{1,4}\s*[-~]\s*0*\d{1,4}\s*集', ' ', s)
    s = re.sub(r'全\s*0*\d{1,4}\s*(?:[-~到至]\s*0*\d{1,4})?\s*集', ' ', s)
    s = re.sub(r'(?<!全)(?<!\d)0*\d{1,4}\s*集(?!\d)', ' ', s)
    # 裸区间：示例剧A20-29 / 示例赛事1-8
    s = re.sub(r'(?<![0-9A-Za-z])0*\d{1,4}\s*[-~]\s*0*\d{1,4}(?![0-9A-Za-z])', ' ', s)
    # 季数词/部数词/计数词：第一季 / 第2季 / 三季全 / 第二部 / 26部
    s = re.sub(r'第\s*[一二三四五六七八九十百零\d]+\s*季', ' ', s)
    s = re.sub(r'[一二三四五六七八九十\d]+\s*季\s*全', ' ', s)
    s = re.sub(r'第\s*[一二三四五六七八九十百零\d]+\s*部', ' ', s)
    s = re.sub(r'(?<![0-9A-Za-z])\d{1,4}\s*部(?![0-9A-Za-z])', ' ', s)
    # 罗马数字卷号 Ⅰ Ⅱ Ⅲ
    s = re.sub(r'[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+', ' ', s)

    # 3) 质量词 1080P 等
    s = QUALITY_RE.sub(' ', s)

    # 4) 干扰词（用生效词表：默认内置，可被设置页覆盖）
    #    长的先剥：否则「网盘」会把「百度网盘」剥成「百度」，「短剧」把「微短剧」剥成「微」
    cn_noise = _CN_EFFECTIVE if _CN_EFFECTIVE is not None else NOISE_CN
    for w in sorted(cn_noise, key=len, reverse=True):
        s = s.replace(w, ' ')
    for w in (_EN_EFFECTIVE if _EN_EFFECTIVE is not None else NOISE_EN):
        s = re.sub(r'(?<![0-9A-Za-z])' + re.escape(w) + r'(?![0-9A-Za-z])',
                   ' ', s, flags=re.I)

    # 尾部黏连集数区间（示例剧A1-4 / 示例剧A 5-7）—— 必须在孤立数字规则之前
    s = re.sub(r'(?<=[0-9A-Za-z\u4e00-\u9fff])[\s._\-]*0*\d{1,4}\s*[-~]\s*0*\d{1,4}\s*$', ' ', s)
    # 英文词尾黏连单集数（示例ABC2 → 示例ABC；se7en、mp3、年份等不受影响）
    s = re.sub(r'(?<=[0-9A-Za-z]{3})(?<!\d)0*\d{1,3}\s*$', ' ', s)
    # 5) 独立的孤立数字（前后都是分隔符/首尾）
    s = re.sub(r'(^|(?<=[\s\-_.· ]))\d{1,4}(?=$|[\s\-_.· ])', ' ', s)
    # 黏在中文剧名尾部的集数（示例剧B1 / 示例剧C2），保留 4 位数年份
    s = re.sub(r'(?<=[\u4e00-\u9fff])0*\d{1,3}\s*$', ' ', s)
    # 尾部上下部标记（示例剧甲 上）
    s = re.sub(r'(?<=[\u4e00-\u9fff\s])[上下]\s*$', ' ', s)
    # 尾部分部标记（示例剧乙 上集 / 下篇 / 上下部 / 中集）
    s = re.sub(r'(?<=[\u4e00-\u9fff])[\s\-_.·]*(?:上中下|上下|上|下|中)\s*[集篇部]\s*$', ' ', s)
    # 尾部孤立的「第X / 第X-Y / 第二 / 第」（示例剧丁 第1-6 / 示例剧戊 第二）
    s = re.sub(r'(?<=[\u4e00-\u9fff\s])[第]\s*[0-9一二三四五六七八九十百零]{0,4}'
               r'(?:\s*[-~到至]\s*[0-9一二三四五六七八九十百零]{1,4})?\s*$', ' ', s)

    # 6) 规整
    s = SEP_RE.sub(' ', s)
    s = re.sub(r'\s+', ' ', s).strip()
    return s.strip(' -_.·–—')


def normalize_key(title):
    """聚类 key：去掉空格与标点，ascii 小写"""
    return re.sub(r'[\W_]+', '', title or '', flags=re.UNICODE).lower()
