# -*- coding: utf-8 -*-
"""片库整理助手 核心逻辑自动测试（无 GUI；全部使用中性示例名）"""
import os
import shutil
import sys

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import make_testdata
from make_testdata import gen, dummy
from core.nameparse import (clean_title, normalize_key, extract_episode,
                       extract_episode_loose, extract_episode_full)
from core import organize
from core import dedup
from core import fftools
import subprocess
from core import collate_zh
from core import errlog
from ui import ui_records
from core import history

FAILS = []


def check(cond, msg):
    print(('  PASS ' if cond else '  FAIL ') + msg)
    if not cond:
        FAILS.append(msg)


def find_item(items, **kw):
    for it in items:
        if all(it.get(k) == v for k, v in kw.items()):
            return it
    return None


def main():
    info = make_testdata.build()
    print('== 0) 名字排序（拼音 / 数字） ==')
    _s = sorted(['样例剧乙', '样例剧甲', '样例剧丙', 'B中样例剧', 'drama'],
                key=collate_zh.sort_key)
    check(_s == ['B中样例剧', 'drama', '样例剧丙', '样例剧甲', '样例剧乙'],
          f'汉字按拼音排：{_s}')
    _s = sorted(['第10集', '第2集', '第1集', '完整版'], key=collate_zh.sort_key)
    check(_s[:3] == ['第1集', '第2集', '第10集'], f'数字按大小排：{_s}')
    check(collate_zh._cmp('同一个名字.mp4', '同一个名字.mp4') == 0, '相同名字判等')
    print('== 0b) 工程：模块拆分 / 崩溃日志 ==')
    check(hasattr(ui_records.RecordsPanelMixin, '_open_undo_panel')
          and hasattr(ui_records.RecordsPanelMixin, '_show_undo_detail'),
          '整理记录面板已抽到 ui_records 独立模块')
    import tempfile
    old_log = errlog.LOG_DIR
    tmp_log = os.path.join(tempfile.gettempdir(), 'zhengli_crash_test')
    try:
        errlog.LOG_DIR = tmp_log
        path = errlog.write_crash('测试异常堆栈', '单元测试')
        ok = bool(path and os.path.isfile(path)
                  and '测试异常堆栈' in open(path, encoding='utf-8').read())
        check(ok, f'崩溃写到日志文件：{path}')
    finally:
        errlog.LOG_DIR = old_log

    print('== 0c) 历史清理策略 ==')
    import tempfile
    old_log_dir, old_undo_dir = history.LOG_DIR, history.UNDO_DIR
    with tempfile.TemporaryDirectory(prefix='zhengli_history_') as td:
        lg = os.path.join(td, 'logs')
        ud = os.path.join(td, 'undo')
        os.makedirs(lg); os.makedirs(ud)
        now = __import__('time').time()
        for i in range(50):
            p = os.path.join(ud, f'manifest_test{i}.json')
            open(p, 'w').write('{}')
            os.utime(p, (now - (60 - i) * 3600,) * 2)
        for i in range(4):
            p = os.path.join(lg, f'整理_test{i}.log')
            open(p, 'w').write('x')
            age = 100 * 86400 if i < 3 else 2 * 86400
            os.utime(p, (now - age,) * 2)
        crash = os.path.join(lg, 'crash.log')
        open(crash, 'w').write('keep')
        os.utime(crash, (now - 200 * 86400,) * 2)
        history.LOG_DIR, history.UNDO_DIR = lg, ud
        try:
            plan = history.preview(keep_undo=2, keep_days=90, now=now)
            check(len(plan['undo']) == 48 and len(plan['logs']) == 3,
                  f'预览出 48 条旧清单 + 3 个旧日志：{len(plan["undo"])}/{len(plan["logs"])}')
            res = history.cleanup(plan, recycle=False)
            check(res['deleted'] == 51 and not res['failed'], '确认后删掉 51 个旧文件')
            check(len(os.listdir(ud)) == 2 and sorted(os.listdir(lg)) == ['crash.log', '整理_test3.log'],
                  '保留最近 2 条清单、90 天内日志与 crash.log')
        finally:
            history.LOG_DIR, history.UNDO_DIR = old_log_dir, old_undo_dir

    print('== 1) 文件名解析 ==')
    check(clean_title('【4K高清】示例剧集 全100集') == '示例剧集', '剥干扰词')
    check(normalize_key(clean_title('示例剧集·完整版')) == normalize_key('示例剧集'),
          '「完整版」文件夹与剧名同 key')
    check(extract_episode('示例剧集第03集.mp4') == (3, False), '第03集')
    check(extract_episode('01.mp4') == (1, False), '纯数字命名')
    check(extract_episode('第二示例剧第12集.mp4') == (12, False), '中文+集数')
    check(extract_episode('EP05.mp4') == (5, False), 'EP05')
    check(extract_episode('S01E04.mkv') == (4, False), 'S01E04')
    check(extract_episode('样例剧第3-5集.mp4') == (3, True), '范围集数')
    check(extract_episode('全100集.mp4')[0] is None, '「全100集」不是集数')
    check(extract_episode('样例剧1998.mp4')[0] is None, '年份不是集数')
    check(clean_title('示例剧集第02集(转码)') == '示例剧集', '括号干扰词')
    check(clean_title('样例剧第3-5集') == '样例剧', '第N-M集剥离')
    check(clean_title('穿过清晨的早晨[双季合集完结版]第一季') == '穿过清晨的早晨', '季数词剥离')
    check(clean_title('《示例剧集三》1~9集完结') == '示例剧集三', '书名号与范围集数')
    check(clean_title('样例剧 第13集_new') == '样例剧', 'new 标记词剥离')
    check(clean_title('样例剧20-29') == '样例剧', '裸区间剥离')
    check(clean_title('样例剧2') == '样例剧', '尾部黏连集数剥离')
    check(clean_title('【示例合集】样例剧 大奖赛1-8完结') == '样例剧 大奖赛',
          '水印词+区间+完结剥离')
    check(clean_title('样例剧1998') == '样例剧1998', '年份不被误剥')
    check(clean_title('样例剧 第三集_new') == '样例剧', '中文数字集数剥离')
    check(clean_title('样例剧 第四集（完结）') == '样例剧', '完结括号+中文集数')
    check(clean_title('样例剧（上）_new') == '样例剧', '上下部括号标记剥离')
    check(clean_title('样例剧 下') == '样例剧', '尾部上下标记剥离')
    check(extract_episode('样例剧丙 第三集.mp4') == (3, False), '中文数字集数提取')
    check(extract_episode('第二十三集.mp4') == (23, False), '二十三')
    check(extract_episode('第十二集.mp4') == (12, False), '十二')
    check(clean_title('样例剧4\uFE0F\u20E3') == '样例剧', 'keycap emoji 尾数剥离')
    check(clean_title('【\u2705样例剧 \u2705】第3-5集') == '样例剧', 'emoji 装饰剥离')
    check(clean_title('《样例剧》第1-6') == '样例剧', '书名号本体+尾序号')
    check(clean_title('《样例剧》EP1集') == '样例剧', 'EP+集数尾巴')
    check(clean_title('样例剧EP-5') == '样例剧', 'EP-数字残尾')
    check(clean_title('样例剧EP-12') == '样例剧', 'EP-数字残尾2')
    check(clean_title('样例剧集》） EP1集') == '样例剧集', '缺前书名号+双残尾')
    check(clean_title('样例剧集》 EP1集') == '样例剧集', '缺前书名号')
    check(clean_title('样例剧2 小熊胸 mp4') == '样例剧2 小熊胸', 'mp4 字样剥离')
    check(clean_title('样例剧 全网 7') == '样例剧', '全网词剥离')
    check(extract_episode('样例剧EP-12.mp4') == (12, False), 'EP-12 提取')

    # 整理页改名用的宽松识别：尾部数字也能当集号
    for nm, want in [('test2.mp4', 2), ('剧A03.mp4', 3), ('sample2.mp4', 2),
                     ('剧名 03 4K.mp4', 3), ('测试2-4K.mp4', 2),
                     ('剧名.03.1080p.mp4', 3), ('剧名120.mp4', 120)]:
        got = extract_episode_loose(nm)[0]
        check(got == want, f'宽松集号 {nm} → {got}（期望 {want}）')
    for nm in ('剧名2024.mp4', '剧名.1080.mp4', 'v2.mp4', 'part2.mp4',
               '完整版2.mp4', '花絮2.mp4', '预告03.mp4', 'test.mp4',
               '剧名 第3季.mp4', 'xxx S02.mp4'):
        got = extract_episode_loose(nm)[0]
        check(got is None, f'不该认成集号 {nm} → {got}')
    check(extract_episode_loose('第1-7集.mp4') == (1, True, 7), '宽松版仍认区间')

    # 括号里的数字：可能是副本号，也可能是集号，得看前面还有没有别的集号线索
    check(extract_episode_loose('剧名 (2).mp4')[0] == 2,
          '光秃秃的「剧名 (2)」仍按第2集')
    check(extract_episode_loose('剧名【3】.mp4')[0] == 3,
          '「剧名【3】」仍按第3集')
    check(extract_episode_loose('剧名 01 (2).mp4')[:3] == (1, False, None)
          and extract_episode_full('剧名 01 (2).mp4') == (1, False, None),
          '「01 (2)」把 (2) 当副本号，集号仍是 1')
    check(extract_episode_loose('剧名 01 - 副本.mp4')[:3] == (1, False, None),
          '「01 - 副本」集号仍是 1')
    check(extract_episode_loose('剧名 01-04 (2).mp4')[:3] == (1, True, 4),
          '「01-04 (2)」区间不受副本号影响')

    # 置信度：明确写法算「确定」，尾部数字兜底算「推测」
    for nm in ('1.mp4', '10.mp4', '剧A第3集.mp4', 'EP05.mp4'):
        ep, _r, _e, sure = extract_episode_loose(nm, with_confidence=True)
        check(ep is not None and sure is True, f'明确集号算确定：{nm} → {ep}/{sure}')
    for nm in ('test2.mp4', '剧A03.mp4', '剧名 03 4K.mp4'):
        ep, _r, _e, sure = extract_episode_loose(nm, with_confidence=True)
        check(ep is not None and sure is False, f'尾部数字算推测：{nm} → {ep}/{sure}')
    for nm in ('完整版2.mp4', '花絮2.mp4', '预告03.mp4', '剧名2024.mp4'):
        ep, _r, _e, sure = extract_episode_loose(nm, with_confidence=True)
        check(ep is None and sure is False, f'非正片/年份不认：{nm} → {ep}/{sure}')

    check(clean_title('81\U0001F232\U0001F232\U0001F232 样例剧名') == '样例剧名', 'emoji 前缀剥离')
    check(clean_title('《样例剧一》《样例剧二》《样例剧三 Within the dream 上》') == '样例剧一',
          '多书名号取第一个')
    check(clean_title('样例剧 第二') == '样例剧', '中文序号尾巴剥离')
    check(clean_title('样例剧 无第三方水印\u2660') == '样例剧', '水印词剥离')
    check(clean_title('样例剧 9原档 一场戏') == '样例剧 一场戏', '原档词剥离')
    check(clean_title('drama1-4') == 'drama', '英文词尾区间剥离')
    check(clean_title('drama1-7') == 'drama', '区间不同同归一')
    check(clean_title('drama5-7') == 'drama', '部分区间同归一')
    check(clean_title('Drama 5-7 完结') == 'Drama', '区间+完结剥怼')
    check(clean_title('se7en') == 'se7en', '短词尾数不误剥')
    check(extract_episode('drama1-4.mp4') == (1, True), '英文词尾区间提取')
    check(extract_episode('ep1-4.mp4') == (1, True), 'ep 区间提取')
    check(extract_episode('20-29.mp4') == (20, True), '裸区间提取')

    print('== 2) 按文件类型整理 ==')
    tsrc = os.path.join(BASE, 'testdata', '类型测试')
    tdst = os.path.join(BASE, 'testdata', '类型库')
    if os.path.isdir(tdst):
        shutil.rmtree(tdst)
    items = organize.plan_type_mode([tsrc], tdst, organize.default_categories())
    check(find_item(items, label='文档', src=os.path.join(tsrc, '单据模板.pdf')) is not None,
          'pdf → 文档')
    check(find_item(items, label='图片', src=os.path.join(tsrc, '子目录', '截图01.png')) is not None,
          'png → 图片')
    sel = [i for i, it in enumerate(items) if it['status'] == 'ready']
    rep = organize.execute_plan(items, sel, 'test-type')
    check(os.path.isfile(os.path.join(tdst, '文档', '单据模板.pdf')), 'pdf 已归档')
    check(os.path.isfile(os.path.join(tdst, '图片', '截图01.png')), 'png 已归档')
    rep2 = organize.undo_manifest(rep['manifest'])
    check(os.path.isfile(os.path.join(tsrc, '单据模板.pdf')), '撤销：pdf 回到来源')
    doc_dir = os.path.join(tdst, '文档')
    check(not os.path.isdir(doc_dir) or not os.listdir(doc_dir), '撤销：目标已清空')

    print('== 3) 关键词规则（快速验证） ==')
    kdst = os.path.join(BASE, 'testdata', '关键词库')
    if os.path.isdir(kdst):
        shutil.rmtree(kdst)
    items = organize.plan_keyword_mode([tsrc], kdst,
                                       [{'pattern': '单据', 'target': '单据'}])
    check(find_item(items, label='单据', src=os.path.join(tsrc, '单据模板.pdf')) is not None,
          '关键词命中 → 单据')
    check(find_item(items, label='其他', src=os.path.join(tsrc, '子目录', '截图01.png')) is not None,
          '未命中 → 其他（通用归属）')
    items = organize.plan_keyword_mode(
        [tsrc], kdst,
        [{'pattern': '单据', 'target': '单据'},
         {'pattern': '单据模板', 'target': '单据模板'}])
    it = find_item(items, src=os.path.join(tsrc, '单据模板.pdf'))
    check(it is not None and it['label'] == '单据模板',
          '多条命中取匹配词最长的那条')
    check(it is not None and '多规则命中' in it['note'],
          '多条命中在说明里提示')
    parsed = organize.parse_keyword_lines(
        '学习资料=课程|教程\n花絮=课程花絮｜幕后')
    check(parsed == [{'pattern': '课程', 'target': '学习资料'},
                     {'pattern': '教程', 'target': '学习资料'},
                     {'pattern': '课程花絮', 'target': '花絮'},
                     {'pattern': '幕后', 'target': '花絮'}],
          '关键词行：目标在等号前，| 分隔多个词')
    check(organize.format_keyword_lines(parsed) ==
          '学习资料=课程|教程\n花絮=课程花絮|幕后',
          '关键词规则按目标合并回显')
    _t = os.path.join(BASE, 'testdata', '路径覆盖库')
    _items = [
        {'kind': 'folder', 'name': '包名', 'label': '剧名',
         'drama_root': True, 'flatten': False, 'src': os.path.join(tsrc, '包名'),
         'parent': None, 'children': ['n1']},
        {'kind': 'file', 'name': '1.mp4', 'label': '剧名',
         'flatten': False, 'src': os.path.join(tsrc, '包名', '1.mp4'),
         'parent': 'n0', 'children': []},
    ]
    organize._recalc_dst(_items, _t)
    _items[0]['dst_override'] = os.path.join(_t, '自定义', '新剧名')
    organize._recalc_dst(_items, _t)
    check(_items[1]['dst'] == os.path.join(_t, '自定义', '新剧名', '1.mp4'),
          '最终位置覆盖：文件夹改路径后子文件跟着走')

    print('== 4) 按剧名聚类 ==')
    dl = info['download']
    lib = os.path.join(BASE, 'testdata', '短剧库')
    if os.path.isdir(lib):
        shutil.rmtree(lib)
    items = organize.plan_drama_mode([dl], lib)
    check(find_item(items, kind='folder', label='示例剧集',
                    src=os.path.join(dl, '【4K高清】示例剧集 全100集')) is not None,
          '4K 合集识别为整包单元（文件夹名正常）')
    check(find_item(items, kind='folder', label='示例剧集',
                    src=os.path.join(dl, '示例剧集·完整版')) is not None,
          '「完整版」合并进同一剧')
    check(find_item(items, kind='folder', label='第二示例剧',
                    src=os.path.join(dl, '第二示例剧合集')) is not None,
          '第二部剧独立成夹')
    check(find_item(items, kind='file', label='示例剧集',
                    src=os.path.join(dl, '示例剧集第03集.mp4')) is not None,
          '散装单集识别归属')
    check(find_item(items, kind='file', label='示例剧集',
                    src=os.path.join(dl, '示例剧集第02集(转码).mp4')) is not None,
          '「(转码)」散装单集识别归属')
    check(find_item(items, status='unassigned', src=os.path.join(dl, '999.mp4')) is not None,
          '识别不出 → 待指定')
    nested = os.path.join(dl, '示例合集 26部 完结合集')
    check(find_item(items, kind='folder', label='示例剧集三',
                    src=os.path.join(nested, '《示例剧集三》1~9集完结')) is not None,
          '嵌套合集：剧名在子文件夹 → 整包识别')
    check(find_item(items, kind='folder', label='示例剧集四',
                    src=os.path.join(nested, '示例剧集四 三季全合集')) is not None,
          '水印命名【UPLOADER】不误当剧名（按文件夹名归类）')
    check(find_item(items, kind='folder', label='示例剧集五',
                    src=os.path.join(nested, '【示例合集】示例剧集五[第一季完结版]')) is not None,
          '季数后缀剥离 → 示例剧集五')
    check(find_item(items, kind='folder', label='示例剧集六',
                    src=os.path.join(nested, '《示例剧集六》第一季全31集 完结')) is not None,
          '每集副标题/水印标记 → 公共前缀归并示例剧集六')
    check(find_item(items, kind='folder', label='示例剧集七',
                    src=os.path.join(nested, '示例剧集七合集')) is not None,
          '黏连集数/new → 归并示例剧集七')
    check(not any((it.get('label') or '').strip().upper().startswith('UPLOADER') for it in items),
          '无上传者水印垃圾剧名')
    check(not any('特别篇' in (it.get('label') or '') for it in items),
          '无「水印+特别篇」碎片段落')
    pkg_a = os.path.join(dl, '资源整合包A')
    pkg_b = os.path.join(dl, '资源整合包B')
    check(find_item(items, kind='folder', label='drama',
                    src=os.path.join(pkg_a, 'drama1-4')) is not None,
          '整合包：drama1-4 → 归入 drama')
    check(find_item(items, kind='folder', label='drama',
                    src=os.path.join(pkg_b, 'drama1-7')) is not None,
          '整合包：drama1-7 同名合并')
    check(find_item(items, kind='folder', label='drama',
                    src=os.path.join(pkg_b, 'drama5-7')) is not None,
          '整合包：drama5-7 同名合并')
    check(find_item(items, kind='folder', label='资源整合包A') is None,
          '整合包容器不误判为剧')
    pkg_d = os.path.join(dl, '来源包丁')
    check(find_item(items, kind='folder', label='样例剧A',
                    src=pkg_d) is not None,
          '文件名碎片污染 → 容器以文件共识名整包归并')
    _sub = find_item(items, label='样例剧A',
                     src=os.path.join(pkg_d, '样例剧A_第7-10集'))
    check(_sub is not None and _sub.get('flatten') is True,
          '深层子夹保留在树里，但不单独占目标层')
    pkg_c = os.path.join(dl, '来源包丙')
    check(find_item(items, kind='folder', label='B中样例剧',
                    src=pkg_c) is not None,
          '目录/子夹名公共前缀 → B中样例剧')
    deep = os.path.join(dl, '深层合集包')
    check(find_item(items, kind='folder', label='示例剧集八', src=deep) is not None,
          '深层嵌套 → 容器以文件共识名整包示例剧集八')
    check(find_item(items, kind='folder', label='样例剧丙',
                    src=os.path.join(dl, 'AI真人短剧 二')) is not None,
          '中文集数文件夹 → 整包样例剧丙')
    check(find_item(items, kind='file', label='样例剧甲',
                    src=os.path.join(dl, 'up主甲', '《样例剧甲》 第三集_new.mp4')) is not None,
          '中文数字集数散装 → 归并样例剧甲')
    check(find_item(items, kind='file', label='样例剧乙',
                    src=os.path.join(dl, 'up主甲', '样例剧乙（上）_new.mp4')) is not None,
          '上下部散装 → 归并样例剧乙')
    check(sum(1 for it in items if it.get('label') == '样例系列A SampleA作品系列') == 2,
          '散装文件公共前缀归并（样例系列A）')
    check(not any('第' in (it.get('label') or '') and '集' in (it.get('label') or '')
                  for it in items),
          '无「剧名 第X集」碎片段落')
    check(not any(it['kind'] == 'file' and it['src'].endswith('单据模板.pdf') for it in items),
          '非视频文件不处理')
    sel = [i for i, it in enumerate(items) if it['status'] == 'ready']
    rep = organize.execute_plan(items, sel, 'test-drama')
    d1 = os.path.join(lib, '示例剧集')
    check(os.path.isdir(os.path.join(d1, '【4K高清】示例剧集 全100集')),
          '来源文件夹原样保留')
    check(os.path.isfile(os.path.join(d1, '示例剧集第03集.mp4')), '散装文件入剧夹')
    check(os.path.isdir(os.path.join(lib, '第二示例剧', '第二示例剧合集')),
          '第二部剧就位')
    check(os.path.isfile(os.path.join(dl, '999.mp4')), '待指定文件未移动')
    rep2 = organize.undo_manifest(rep['manifest'])
    check(os.path.isdir(os.path.join(dl, '【4K高清】示例剧集 全100集')),
          '撤销：合集回到下载')
    print('  DBG-A', sorted(os.listdir(os.path.join(lib, '示例剧集'))) if os.path.isdir(os.path.join(lib, '示例剧集')) else 'MISSING')
    # 重新整理，供查重测试
    items = organize.plan_drama_mode([dl], lib)
    sel = [i for i, it in enumerate(items) if it['status'] == 'ready']
    organize.execute_plan(items, sel, 'test-drama2')

    print('  DBG-B', sorted(os.listdir(os.path.join(lib, '示例剧集'))) if os.path.isdir(os.path.join(lib, '示例剧集')) else 'MISSING')
    print('== 4b) 上下集并入同名剧 ==')
    import tempfile
    troot = tempfile.mkdtemp(prefix='og_updown_')
    tsrc = os.path.join(troot, '源')
    tlib = os.path.join(troot, '库')
    os.makedirs(tlib)
    p1 = os.path.join(tsrc, '[1fdsfxxGFFF] 《示例剧乙》上下集')
    p2 = os.path.join(tsrc, '[1Ai-89AXL-XCCC] 示例剧乙_上集')
    os.makedirs(p1)
    os.makedirs(p2)
    for f in ('上.mp4', '下.mp4'):
        open(os.path.join(p1, f), 'wb').write(b'x')
    for f in ('示例剧乙_上集_1.mp4', '示例剧乙_上集_2.mp4'):
        open(os.path.join(p2, f), 'wb').write(b'x')
    its = organize.plan_drama_mode([tsrc], tlib)
    labels = {it.get('label') for it in its if it.get('label')}
    check(labels == {'示例剧乙'}, f'「上下集 / 上集」并入同一个剧名：{labels}')
    _folders = [it for it in its
                if it['kind'] == 'folder' and not it.get('flatten')]
    _files = [it for it in its if it['kind'] == 'file']
    check(bool(_folders) and bool(_files)
          and all(it.get('note') == '整包移动' for it in _folders)
          and all(it.get('note') == '新建文件夹' for it in _files),
          f'夹未创建：整包行「整包移动」，文件行「新建文件夹」：'
          f'{sorted({it.get("note") for it in its})}')
    # 目标夹真存在时，所有行都只写「已存在文件夹」
    os.makedirs(os.path.join(tlib, '示例剧乙'), exist_ok=True)
    its2 = organize.plan_drama_mode([tsrc], tlib)
    notes = {it.get('note') for it in its2 if it.get('label') == '示例剧乙'}
    check(notes <= {'已存在文件夹', '目标同名，合并'},
          f'夹已存在：都标明目标已存在：{notes}')
    shutil.rmtree(troot, ignore_errors=True)

    print('== 4c) 同名整包合并 ==')
    mroot = tempfile.mkdtemp(prefix='og_merge_')
    msrc = os.path.join(mroot, '下载')
    mlib = os.path.join(mroot, '库')
    mpack = os.path.join(msrc, '转性后我祸乱修仙界')
    os.makedirs(mpack)
    for k in (24, 25):
        open(os.path.join(mpack, f'转性后我祸乱修仙界 第{k}集.mp4'), 'wb').write(b'new')
    mexist = os.path.join(mlib, '转性后我祸乱修仙界', '转性后我祸乱修仙界')
    os.makedirs(mexist)
    open(os.path.join(mexist, '转性后我祸乱修仙界 第24集.mp4'), 'wb').write(b'old')
    mitems = organize.plan_drama_mode([msrc], mlib)
    check(any((it.get('note') or '').startswith('目标同名，合并') for it in mitems),
          '预览阶段就标出同名整包')
    _mn = [it.get('note') for it in mitems
           if it['kind'] == 'folder'
           and (it.get('note') or '').startswith('目标同名')]
    check(_mn and all(n == '目标同名，合并（跳过 1 个）' for n in _mn),
          f'合并说明带上会跳过的数量：{_mn}')
    mrep = organize.execute_plan(
        mitems, [i for i, it in enumerate(mitems) if it['status'] == 'ready'], 'test-merge')
    got = sorted(os.listdir(mexist))
    check('转性后我祸乱修仙界 第25集.mp4' in got, f'同名整包合并进已有剧夹：{got}')
    check('转性后我祸乱修仙界 第24集.mp4' in got, '同名内层文件不覆盖')
    organize.undo_manifest(mrep['manifest'])
    check(os.path.isfile(os.path.join(mpack, '转性后我祸乱修仙界 第25集.mp4')),
          '撤销把合并进去的文件搬回原处')
    shutil.rmtree(mroot, ignore_errors=True)

    print('== 4c2) 清单逐条落盘（崩溃可恢复）==')
    CR = tempfile.mkdtemp(prefix='og_crash_')
    csrc = os.path.join(CR, 'src')
    clib = os.path.join(CR, 'lib')
    os.makedirs(csrc); os.makedirs(clib)
    for k in (1, 2, 3):
        open(os.path.join(csrc, f'样例剧第{k}集.mp4'), 'wb').write(b'x' * 1024)
    citems = organize.plan_drama_mode([csrc], clib)
    csel = [i for i, it in enumerate(citems) if it['status'] == 'ready']

    # 模拟搬到第二个文件时进程被杀：第2次调用直接抛异常（不走正常收尾）
    orig_move = organize._move_with_progress
    calls = [0]
    def crashing_move(*a, **kw):
        calls[0] += 1
        if calls[0] >= 2:
            raise KeyboardInterrupt('模拟崩溃')
        return orig_move(*a, **kw)
    organize._move_with_progress = crashing_move
    old_undo = organize.UNDO_DIR
    try:
        before = set(os.listdir(old_undo)) if os.path.isdir(old_undo) else set()
        try:
            organize.execute_plan(citems, csel, 'test-crash')
        except KeyboardInterrupt:
            pass
        after = set(os.listdir(old_undo)) if os.path.isdir(old_undo) else set()
        new = [n for n in after - before if n.startswith('manifest_') and n.endswith('.json')]
        check(bool(new), f'崩溃后磁盘上已有清单：{new}')
        if new:
            mf = organize.load_manifest(os.path.join(old_undo, new[0]))
            check(bool(mf) and len(mf.get('moves') or []) >= 1,
                  f'清单里有崩溃前已完成的文件：{len(mf.get("moves") or []) if mf else 0} 项')
            check(mf is not None and all(os.path.isfile(m.get('dst', ''))
                                         for m in mf.get('moves') or []),
                  '清单里的文件确实已搬到目标')
    finally:
        organize._move_with_progress = orig_move
        shutil.rmtree(CR, ignore_errors=True)

    print('== 4c3) 同名整包合并也逐条落盘 ==')
    MR = tempfile.mkdtemp(prefix='og_mergecrash_')
    msrc = os.path.join(MR, 'src')
    mlib = os.path.join(MR, 'lib')
    mpack = os.path.join(msrc, '合并测试剧')
    mexist = os.path.join(mlib, '合并测试剧', '合并测试剧')
    os.makedirs(mpack); os.makedirs(mexist)
    for k in (1, 2, 3):
        open(os.path.join(mpack, f'合并测试剧 第{k}集.mp4'), 'wb').write(b'new')
    open(os.path.join(mexist, '合并测试剧 第1集.mp4'), 'wb').write(b'old')
    mitems = organize.plan_drama_mode([msrc], mlib)
    msel = [i for i, it in enumerate(mitems) if it['status'] == 'ready']

    orig_move = organize._move_with_progress
    calls = [0]
    def crashing_move2(*a, **kw):
        calls[0] += 1
        if calls[0] >= 2:
            raise KeyboardInterrupt('模拟崩溃')
        return orig_move(*a, **kw)
    organize._move_with_progress = crashing_move2
    try:
        before = set(os.listdir(organize.UNDO_DIR)) if os.path.isdir(organize.UNDO_DIR) else set()
        try:
            organize.execute_plan(mitems, msel, 'test-merge-crash')
        except KeyboardInterrupt:
            pass
        after = set(os.listdir(organize.UNDO_DIR)) if os.path.isdir(organize.UNDO_DIR) else set()
        new = [n for n in after - before if n.startswith('manifest_') and n.endswith('.json')]
        check(bool(new), f'合并中途崩溃后磁盘上已有清单：{new}')
        if new:
            mf = organize.load_manifest(os.path.join(organize.UNDO_DIR, new[0]))
            nmoves = len(mf.get('moves') or []) if mf else 0
            check(nmoves >= 1, f'清单含崩溃前已并入的文件：{nmoves} 项')
            check(mf is not None and all(os.path.isfile(m.get('dst', ''))
                                         for m in mf.get('moves') or []),
                  '清单里的文件确实已在目标夹')
    finally:
        organize._move_with_progress = orig_move
        shutil.rmtree(MR, ignore_errors=True)

    print('== 4c4) 撤销清单不可写时拒绝执行 ==')
    ZR = tempfile.mkdtemp(prefix='og_nomanifest_')
    zsrc = os.path.join(ZR, 'src')
    zlib = os.path.join(ZR, 'lib')
    os.makedirs(zsrc); os.makedirs(zlib)
    for k in (1, 2):
        open(os.path.join(zsrc, f'熔断测试剧第{k}集.mp4'), 'wb').write(b'x' * 1024)
    zitems = organize.plan_drama_mode([zsrc], zlib)
    zsel = [i for i, it in enumerate(zitems) if it['status'] == 'ready']
    orig_mp = organize._manifest_path
    organize._manifest_path = lambda tag: None
    try:
        zrep = organize.execute_plan(zitems, zsel, 'test-no-manifest')
        check(bool(zrep.get('error')), '返回明确错误，而不是静默继续')
        check(not zrep.get('moved') and not zrep.get('manifest'),
              '没有搬任何文件，也没有假清单')
        check(all(os.path.isfile(os.path.join(zsrc, f'熔断测试剧第{k}集.mp4'))
                  for k in (1, 2)), '来源文件全部原封不动')
    finally:
        organize._manifest_path = orig_mp
        shutil.rmtree(ZR, ignore_errors=True)

    print('== 4d) 执行进度（跨盘复制）==')
    droot = tempfile.mkdtemp(prefix='og_prog_')
    dsrc = os.path.join(droot, '下载')
    dlib = os.path.join(droot, '库')
    os.makedirs(dlib)
    dpack = os.path.join(dsrc, '示例剧集')
    os.makedirs(os.path.join(dpack, '正片'))
    blob = os.urandom(2 * 1024 * 1024)
    for k in range(1, 4):
        open(os.path.join(dpack, '正片', f'示例剧集第{k}集.mp4'), 'wb').write(blob)
    ditems = organize.plan_drama_mode([dsrc], dlib)
    calls = []
    real_rename = os.rename

    def fake_rename(a, b):
        raise OSError(18, 'Invalid cross-device link')

    os.rename = fake_rename
    try:
        drep = organize.execute_plan(
            ditems, [i for i, it in enumerate(ditems) if it['status'] == 'ready'],
            'test-prog', progress=lambda t, f: calls.append((f, t)))
    finally:
        os.rename = real_rename
    check(len(calls) >= 3, f'跨盘移动持续回报进度：{len(calls)} 次')
    fr = [c[0] for c in calls]
    check(fr[0] >= 0 and fr[-1] == 1.0, f'进度从 0 走到 100%：{fr[0]}→{fr[-1]}')
    check(all(fr[i] <= fr[i + 1] + 1e-9 for i in range(len(fr) - 1)), '进度只增不减')
    check(all('正在整理' in c[1] for c in calls), '进度文案带「正在整理 N/M」')
    # 计划里「正片」是同剧分组（不占层），执行必须照计划来：文件直接落在剧夹里
    dk = os.path.join(dlib, '示例剧集')
    names = sorted(os.listdir(dk)) if os.path.isdir(dk) else []
    check(len([n for n in names if n.endswith('.mp4')]) == 3,
          f'跨盘复制后文件齐全：{names}')
    check(all(os.path.getsize(os.path.join(dk, n)) == len(blob)
              for n in names if n.endswith('.mp4')), '复制后大小一致')
    organize.cleanup_empty_dirs([dsrc], keep=[dsrc, dlib])   # 界面执行后会自动清空壳
    organize.cleanup_empty_dirs([dsrc], keep=[dsrc, dlib])   # 界面执行后会自动清空壳
    check(not os.path.exists(dpack), '复制完成后来源已删除')
    organize.undo_manifest(drep['manifest'])
    check(os.path.isdir(dpack), '跨盘移动也能撤销')
    shutil.rmtree(droot, ignore_errors=True)

    print('== 4e) 停止 / 空间预检 / 复制校验 ==')
    eroot = tempfile.mkdtemp(prefix='og_stop_')
    esrc = os.path.join(eroot, '下载')
    elib = os.path.join(eroot, '库')
    os.makedirs(esrc)
    os.makedirs(elib)
    open(os.path.join(esrc, '剧乙第1集.mp4'), 'wb').write(os.urandom(1024 * 1024))
    os.makedirs(os.path.join(esrc, '剧甲'))
    open(os.path.join(esrc, '剧甲', '剧甲第1集.mp4'), 'wb').write(os.urandom(1024 * 1024))
    eitems = organize.plan_drama_mode([esrc], elib)
    estate = {'n': 0}

    def eprog(t, f):
        estate['n'] += 1

    real_rn = os.rename
    os.rename = lambda a, b: (_ for _ in ()).throw(OSError(18, 'cross-device'))
    try:
        erep = organize.execute_plan(
            eitems, [i for i, it in enumerate(eitems) if it['status'] == 'ready'],
            'test-stop', progress=eprog,
            should_stop=lambda: estate['n'] >= 3)
    finally:
        os.rename = real_rn
    check(erep['cancelled'] is True, '点停止后 cancelled=True')
    check(len(erep['moved']) == 1 and erep['remaining'] == 1,
          f'第一项搬完才停：搬了 {len(erep["moved"])}，剩 {erep["remaining"]}')
    left_src = [f for _r, _d, fs in os.walk(esrc) for f in fs]
    check(len(left_src) == 1, f'没搬的仍在来源：{left_src}')
    organize.undo_manifest(erep['manifest'])
    check(len([f for _r, _d, fs in os.walk(esrc) for f in fs]) == 2, '停止后已搬的那项能撤销')

    # 空间预检：够 / 不够
    need_items = organize.plan_drama_mode([esrc], elib)
    sel2 = [i for i, it in enumerate(need_items) if it['status'] == 'ready']
    real_free = organize.free_space
    real_drive = organize._drive_of
    try:
        organize._drive_of = lambda p: 'x:' if '下载' in str(p) else 'y:'
        organize.free_space = lambda p: 10 ** 12
        check(organize.check_space(need_items, sel2, elib) is None, '空间够时预检放行')
        organize.free_space = lambda p: 100
        msg = organize.check_space(need_items, sel2, elib)
        check(bool(msg) and any('还差' in x for x in msg), f'空间不够时给出差额：{msg and msg[0]}')
    finally:
        organize.free_space = real_free
        organize._drive_of = real_drive

    # 复制后大小校验：不一致就删目标、保留来源
    fsrc = os.path.join(eroot, '校验源.mp4')
    fdst = os.path.join(eroot, '校验目标.mp4')
    open(fsrc, 'wb').write(b'x' * 4096)
    real_gs = os.path.getsize

    def fake_gs(p):
        if os.path.abspath(p) == os.path.abspath(fdst):
            return 1
        return real_gs(p)

    real_rn2 = os.rename
    os.rename = lambda a, b: (_ for _ in ()).throw(OSError(18, 'cross-device'))
    os.path.getsize = fake_gs
    err = None
    try:
        organize._move_with_progress(fsrc, fdst)
    except Exception as e:
        err = e
    finally:
        os.path.getsize = real_gs
        os.rename = real_rn2
    check(err is not None, '复制后大小不一致会报错')
    check(os.path.isfile(fsrc) and not os.path.exists(fdst), '校验失败时保留来源、删掉半成品')
    shutil.rmtree(eroot, ignore_errors=True)

    print('== 4f) 树形预览 / 单文件拍平 / 分层执行 ==')
    TR = tempfile.mkdtemp(prefix='og_tree2_')
    tsrc2 = os.path.join(TR, '源')
    tlib2 = os.path.join(TR, '库')
    os.makedirs(tlib2)

    def _mk(parts, name):
        d = os.path.join(tsrc2, *parts)
        os.makedirs(d, exist_ok=True)
        open(os.path.join(d, name), 'wb').write(b'x' * 64)

    _mk(('剧甲', '第一季'), '1.mp4')
    _mk(('剧甲', '第一季'), '2.mp4')
    _mk(('剧甲', '第二季'), '1.mp4')
    _mk(('某某合集',), '剧乙 全集.mp4')      # 夹里只有一个有意义的文件 → 拍平
    _mk(('剧丙', '第二季'), '1.mp4')         # 单文件但纯集号 → 保留季目录
    _mk(('剧丁', '剧丁'), '剧丁第01集.mp4')   # 剧名\剧名 双层下载结构 → 只占一层
    _mk(('剧丁', '剧丁'), '剧丁第02集.mp4')

    titems = organize.plan_drama_mode([tsrc2], tlib2)
    by_src = {it['src']: it for it in titems}

    top = by_src.get(os.path.join(tsrc2, '剧甲'))
    check(top is not None and top.get('parent') is None, '「剧甲」是顶层节点')
    s1 = by_src.get(os.path.join(tsrc2, '剧甲', '第一季'))
    check(s1 is not None and s1.get('parent') is not None,
          '「剧甲\\第一季」是树里的子节点，不是被摊平')
    ep = by_src.get(os.path.join(tsrc2, '剧甲', '第一季', '1.mp4'))
    check(ep is not None and ep['status'] == 'ready'
          and os.path.normpath(ep['dst']) == os.path.normpath(
              os.path.join(tlib2, '剧甲', '第一季', '1.mp4')),
          f'任意层级的文件都有自己的目标路径：{ep.get("dst") if ep else None}')

    flat = by_src.get(os.path.join(tsrc2, '某某合集', '剧乙 全集.mp4'))
    check(flat is not None and flat['kind'] == 'file'
          and os.path.normpath(flat['dst']) == os.path.normpath(
              os.path.join(tlib2, '剧乙', '剧乙 全集.mp4')),
          f'单文件文件夹拍平成文件、不多一层：{flat.get("dst") if flat else None}')

    dup = by_src.get(os.path.join(tsrc2, '剧丁', '剧丁'))
    check(dup is not None and dup.get('flatten') is True,
          f'剧名\\剧名 双层只占一层：{dup.get("flatten") if dup else None}')

    keep_ep = by_src.get(os.path.join(tsrc2, '剧丙', '第二季', '1.mp4'))
    check(keep_ep is not None
          and '第二季' in os.path.normpath(keep_ep['dst'] or ''),
          f'纯集号的单文件不拍平，保留季目录：{keep_ep.get("dst") if keep_ep else None}')

    idx = titems.index(keep_ep)
    hrep = organize.execute_plan(titems, [idx], 'test-half')
    check(os.path.isfile(os.path.join(tlib2, '剧丙', '第二季', '1.mp4')),
          '半勾只搬勾中的那一个文件，并按原相对目录落地')
    check(os.path.isfile(os.path.join(tsrc2, '剧甲', '第一季', '1.mp4')),
          '没勾的项还在来源，一点没动')
    organize.undo_manifest(hrep['manifest'])

    allidx = [i for i, it in enumerate(titems) if it['status'] == 'ready']
    wrep = organize.execute_plan(titems, allidx, 'test-whole')
    check(os.path.isfile(os.path.join(tlib2, '剧甲', '第一季', '2.mp4')),
          '整包勾选后按原结构整目录搬过去')
    check(os.path.isfile(os.path.join(tlib2, '剧乙', '剧乙 全集.mp4')),
          '拍平出来的文件也搬到位')
    organize.undo_manifest(wrep['manifest'])

    # v2.39 回归：界面只传「顶层勾选」（子孙在 _checked 里但没进 sel）也必须整包搬，
    # 曾经因为 _subtree_fully_selected 判否 → 递归到子孙 → 子孙不在 sel → 一声不响什么都不做
    tsel = [i for i, it in enumerate(titems) if it.get('parent') is None
            and it['status'] == 'ready']
    trep = organize.execute_plan(titems, tsel, 'test-tops-only')
    check(bool(trep['moved']) and not trep['failed'],
          f'只传顶层勾选也整包搬（不静默失败）：moved={len(trep["moved"])} '
          f'skipped={len(trep["skipped"])} failed={len(trep["failed"])}')
    check(all(os.path.isdir(os.path.join(tlib2, d)) for d in ('剧甲', '剧丙', '剧丁'))
          and os.path.isfile(os.path.join(tlib2, '剧乙', '剧乙 全集.mp4')),
          '只传顶层时每个顶层都到位（含带容器的剧丁）')
    check(os.path.isfile(os.path.join(tlib2, '剧甲', '第一季', '1.mp4')),
          '只传顶层时子层文件也跟着搬到位')
    check(os.path.isfile(os.path.join(tlib2, '剧丁', '剧丁第01集.mp4')),
          '容器层在整包执行时被吃掉，文件直接落到剧夹')
    organize.undo_manifest(trep['manifest'])
    shutil.rmtree(TR, ignore_errors=True)

    print('== 5) 查重 ==')
    plan = dedup.build_dedup_plan(lib, '清晰度最高', info['ffmpeg'], True, None)
    pack_full = os.path.join(d1, '示例剧集·完整版')
    if info['ffmpeg']:
        check(any(os.path.normpath(p['path']) == os.path.normpath(pack_full)
                  for p in plan['pack_items'] if p['suggested']),
              '「完整版」整包重复建议')
        check(len(plan['groups']) >= 5,
              f'单集重复组数量 {len(plan["groups"])} ≥ 5')
        g_ep1 = [g for g in plan['groups'] if g['desc'].startswith('示例剧集 第1集')]
        if g_ep1:
            members = g_ep1[0]['members']
            check(any(m['is_keep'] and '【4K高清】' in m['item']['path'] for m in members),
                  '第1集保留 4K 原版')
        drama_packs = {os.path.basename(p['path'].rstrip('\\/'))
                       for p in plan['pack_items'] if p['suggested']
                       and os.path.basename(p['path'].rstrip('\\/')).startswith('drama')}
        check(drama_packs == {'drama1-4', 'drama5-7'},
              f'整合包覆盖建议 = {drama_packs}')
        nd = sum(1 for g in plan['groups'] if g['desc'].startswith('drama'))
        has7 = any(os.path.basename(m['item']['path']) == '7.mp4'
                   for g in plan['groups'] for m in g['members'])
        # 同剧多组可能因共用成员被 _merge_groups 合并；只要 1-7 集的内容仍出现在
        # 组里就算覆盖到了（不再硬性要求 7 条独立组）。
        check(nd >= 6 and has7,
              f'drama 集数组 {nd}（≥6）且第7集仍在组内：{has7}')
    else:
        print('  (无 ffmpeg，跳过时长类断言)')
        check(len(plan['groups']) >= 1, '精确重复组检出')
    paths = [p['path'] for p in plan['pack_items'] if p['suggested']]
    if paths:
        deleted, failed = dedup.recycle_delete(paths)
        check(bool(deleted) and not failed, '整包清理进回收站')
        check(not os.path.isdir(pack_full), '「完整版」已清走')
    dummyf = os.path.join(BASE, 'testdata', '回收站自测.txt')
    with open(dummyf, 'w', encoding='utf-8') as f:
        f.write('x')
    deleted, failed = dedup.recycle_delete([dummyf])
    check(bool(deleted) and not os.path.exists(dummyf), '单文件回收站删除')

    print('== 5b) 剧名归因：上层目录不能把不同剧串成一部 ==')
    check(dedup._drama_of(os.path.join('R', '新建文件夹', '剧甲', '第1集.mp4'), 'R')
          == '剧甲', '只有集数的文件名 → 用父目录当剧名')
    check(dedup._drama_of(os.path.join('R', '新建文件夹', '剧甲', '剧甲 第1集.mp4'), 'R')
          == '剧甲', '文件名带剧名 → 优先用文件名')
    check(dedup._drama_of(os.path.join('R', '新建文件夹', '剧甲', '花絮', '第1集.mp4'), 'R')
          == '剧甲', '噪声子目录会被跳过，继续往上找剧名')

    # 不同剧、同集号、时长差 1 秒：以前会被判「疑似转码」并建议删
    PR = tempfile.mkdtemp(prefix='og_platform_')
    for drama, dur in (('剧甲', 20), ('剧乙', 21)):
        d = os.path.join(PR, '某某剧场', drama)
        os.makedirs(d)
        gen(os.path.join(d, f'{drama} 第1集.mp4'), dur)
    pplan = dedup.build_dedup_plan(PR, enable_frames=False, enable_pack=False)
    check(not pplan['groups'],
          f'不同剧的第1集不因时长接近判重复：{[g["desc"] for g in pplan["groups"]]}')
    shutil.rmtree(PR, ignore_errors=True)

    # 整合版不能认领别的剧的分集（截图里的「新建文件夹」场景）
    NR = tempfile.mkdtemp(prefix='og_range_')
    pack = os.path.join(NR, '新建文件夹')
    for sub in ('逃婚姐妹花', '剧甲', '剧乙'):
        os.makedirs(os.path.join(pack, sub))
    gen(os.path.join(pack, '逃婚姐妹花', '逃婚姐妹花 第1-3集.mp4'), 60)
    gen(os.path.join(pack, '剧甲', '剧甲 第1集.mp4'), 20)
    gen(os.path.join(pack, '剧乙', '剧乙 第2集.mp4'), 30)
    nplan = dedup.build_dedup_plan(NR, enable_frames=False, enable_pack=False)
    check(not nplan['groups'],
          f'整合版不认领别的剧：{[g["desc"] for g in nplan["groups"]]}')
    shutil.rmtree(NR, ignore_errors=True)

    # 纯数字命名（01.mp4 / 01-04.mp4，文件夹叫 11）：文件名读不出剧名时按目录兜底，
    # 整合版要能和同目录的单集对上
    JR = tempfile.mkdtemp(prefix='og_range_num_')
    jd = os.path.join(JR, '示例剧', '11')
    os.makedirs(jd)
    gen(os.path.join(jd, '01.mp4'), 40)
    gen(os.path.join(jd, '05.mp4'), 30)
    gen(os.path.join(jd, '01-04.mp4'), 130)
    jplan = dedup.build_dedup_plan(JR, enable_frames=False, enable_pack=False)
    check(any(g['kind'] == 'range' for g in jplan['groups']),
          f'纯数字命名的整合版要和同目录单集对上：'
          f'{[g["desc"] for g in jplan["groups"]]}')
    shutil.rmtree(JR, ignore_errors=True)

    # 跨剧重复：不同剧文件夹里的同一份内容——剧名、集数、文件名全对不上，
    # 只能靠画面认（一边是纯集号 01-04.mp4，另一边是「剧名+第N集」）
    if info['ffmpeg']:
        def gen_roll(path, dur, src='smptebars'):
            """静态彩条缓慢横移：相邻 1~2 秒画面几乎不变，接近真实镜头"""
            os.makedirs(os.path.dirname(path), exist_ok=True)
            subprocess.run([fftools.FFMPEG, '-y', '-v', 'error',
                            '-f', 'lavfi', '-i', f'{src}=size=800x360:rate=10',
                            '-t', str(dur),
                            '-vf', "crop=640:360:x='t*2':y=0",
                            '-pix_fmt', 'yuv420p', path],
                           check=True, capture_output=True, timeout=180)

        XR = tempfile.mkdtemp(prefix='og_cross_')
        xa = os.path.join(XR, '某某剧', '11', '01-04.mp4')
        xb = os.path.join(XR, '另一部剧', '另一部剧第六集', '另一部剧第六集.mp4')
        # 用户实测场景：时长完全相同、体积差十几倍（06.mp4 30MB vs 第六集 433MB）
        # 用高熵源压成两档码率，画面结构相同但体积拉开
        os.makedirs(os.path.dirname(xa))
        src = os.path.join(XR, '_src.mp4')
        subprocess.run([fftools.FFMPEG, '-y', '-v', 'error', '-f', 'lavfi',
                        '-i', 'life=s=640x360:mold=10:r=10:ratio=0.15:seed=42',
                        '-t', '40', '-pix_fmt', 'yuv420p', src],
                       check=True, capture_output=True, timeout=180)
        os.makedirs(os.path.dirname(xb))
        for out, crf in ((xa, '40'), (xb, '10')):
            subprocess.run([fftools.FFMPEG, '-y', '-v', 'error', '-i', src,
                            '-c:v', 'libx264', '-crf', crf,
                            '-preset', 'veryfast', '-pix_fmt', 'yuv420p', out],
                           check=True, capture_output=True, timeout=180)
        os.remove(src)
        ratio = os.path.getsize(xb) / os.path.getsize(xa)
        check(ratio > 1.4 or ratio < 0.7,
              f'测试样本确实是「时长相同、体积差很多」：体积比 {ratio:.1f}x')
        xplan = dedup.build_dedup_plan(XR, enable_pack=False)
        xg = [g for g in xplan['groups'] if g['kind'] == 'cross']
        check(bool(xg), '跨剧重复（剧名/集号/文件名全不同、体积差十几倍）要能查出来：'
                        f'{[g["kind"] for g in xplan["groups"]]}')
        check(bool(xg) and not any(m['suggested'] for m in xg[0]['members']
                                   if not m['is_keep']),
              '跨剧重复默认不勾（画面一致也要人工确认）')
        check(len(xplan['dramas']) >= 2
              and all(d['n_dup'] >= 1 for d in xplan['dramas']),
              '跨剧重复在两部剧下都显示')
        xoff = dedup.build_dedup_plan(XR, enable_pack=False, enable_cross=False)
        check(not any(g['kind'] == 'cross' for g in xoff['groups']),
              '关掉跨剧开关后整段跳过（其他查重照常）')
        shutil.rmtree(XR, ignore_errors=True)

        # 反例：不同剧、时长相同、画面完全不同 → 不能报
        YR = tempfile.mkdtemp(prefix='og_cross_no_')
        gen_roll(os.path.join(YR, '剧甲', '剧甲第1集.mp4'), 40, 'smptebars')
        gen_roll(os.path.join(YR, '剧乙', '剧乙第1集.mp4'), 40, 'rgbtestsrc')
        yplan = dedup.build_dedup_plan(YR, enable_pack=False)
        check(not [g for g in yplan['groups'] if g['kind'] == 'cross'],
              '不同剧、时长相同但画面不同，不算重复：'
              f'{[g["desc"] for g in yplan["groups"]]}')
        shutil.rmtree(YR, ignore_errors=True)

        # 跨剧副本差几秒（片头片尾被剪）也必须查出。
        # v2.50 曾把时长窗口从 6s 收到 1.5s，用户库「47 部剧有重复」直接掉到「2 部」。
        ZR = tempfile.mkdtemp(prefix='og_cross_gap_')
        za = os.path.join(ZR, '甲剧', '甲剧第1集.mp4')
        zb = os.path.join(ZR, '乙剧', '乙剧第2集.mp4')
        gen_roll(za, 45, 'smptebars')
        os.makedirs(os.path.dirname(zb))
        subprocess.run([fftools.FFMPEG, '-y', '-v', 'error', '-ss', '4',
                        '-i', za, '-c:v', 'libx264', '-crf', '28',
                        '-preset', 'veryfast', '-pix_fmt', 'yuv420p', zb],
                       check=True, capture_output=True, timeout=180)
        zplan = dedup.build_dedup_plan(ZR, enable_pack=False)
        check(any(g['kind'] == 'cross' for g in zplan['groups']),
              '跨剧副本差 4 秒（片头被剪）也要查出：'
              f'{[g["desc"] for g in zplan["groups"]]}')
        shutil.rmtree(ZR, ignore_errors=True)

        # 同剧补漏：一份有集号、一份没有集号，名字不同但内容相同。
        # 以前会被分进两个互不相通的桶，谁都碰不到谁。
        WR = tempfile.mkdtemp(prefix='og_same_')
        wa = os.path.join(WR, '剧丙', '剧丙第1集.mp4')
        wb = os.path.join(WR, '剧丙', '剧丙 合集.mp4')
        gen_roll(wa, 20, 'smptebars')
        subprocess.run([fftools.FFMPEG, '-y', '-v', 'error', '-i', wa,
                        '-c:v', 'libx264', '-crf', '28', '-preset', 'veryfast',
                        '-pix_fmt', 'yuv420p', wb],
                       check=True, capture_output=True, timeout=180)
        wplan = dedup.build_dedup_plan(WR, enable_pack=False)
        same = [g for g in wplan['groups'] if g['kind'] == 'same']
        check(bool(same), '同剧「有集号 vs 无集数」的相同内容要补查出来：'
                          f'{[g["desc"] for g in wplan["groups"]]}')
        check(bool(same) and not any(m['suggested'] for m in same[0]['members']
                                     if not m['is_keep']),
              '同剧补漏默认不勾（需人工确认）')
        shutil.rmtree(WR, ignore_errors=True)

        check(dedup._name_sim('夏日海岸线.mp4', '海岸线夏日.mp4') >= 0.30,
              '片名换序仍能算相似（低置信候选不被误滤）')
        check(dedup._name_sim('旅途失界.mp4', '回到你身边.mp4') < 0.30,
              '无关片名不会被低置信提示带上')

    print('== 6) 库内新增合集归位 ==')
    newpack = os.path.join(lib, '第二示例剧', '新包')
    os.makedirs(newpack)
    np1 = os.path.join(newpack, '第二示例剧第4集.mp4')
    gen(np1, 16.0) if info['ffmpeg'] else dummy(np1)
    loose = os.path.join(lib, '新散包')
    os.makedirs(loose)
    np2 = os.path.join(loose, '示例剧集第07集.mp4')
    gen(np2, 20.0) if info['ffmpeg'] else dummy(np2)
    items = organize.plan_drama_mode([lib], lib)
    i1 = find_item(items, kind='folder', label='第二示例剧',
                   src=os.path.join(lib, '第二示例剧'))
    check(i1 is not None and i1['status'] == 'skip'
          and '已就位' in (i1.get('note') or ''),
          '库内已就位（剧夹内新包）→ 跳过')
    # 单文件容器会被拍平成文件行（不多套一层），所以这里找 file 行
    i2 = find_item(items, kind='file', label='示例剧集',
                   src=os.path.join(loose, '示例剧集第07集.mp4'))
    check(i2 is not None and i2['status'] == 'ready',
          '库内散包 → 归入已有示例剧集')
    sel = [i for i, it in enumerate(items) if it['status'] == 'ready']
    organize.execute_plan(items, sel, 'test-inplace')
    check(os.path.isfile(os.path.join(lib, '示例剧集', '示例剧集第07集.mp4')),
          '库内散包归位（文件直接落进剧夹）')
    check(os.path.isdir(newpack), '剧夹内新包保持原位')

    print('== 7) 失败路径与配置导入导出 ==')
    import json
    import ast
    from core import config as cfgmod
    from core import history as histmod

    # 7a config 读写（全程 monkeypatch 到临时目录，绝不碰本机配置）
    T7 = tempfile.mkdtemp(prefix='og_cfg_')
    real_cfg_path = cfgmod.CONFIG_PATH
    cfgmod.CONFIG_PATH = os.path.join(T7, 'config.json')
    try:
        c = cfgmod.load_config()
        c['keyword_rules'] = [{'pattern': '发票', 'target': '报销'}]
        check(cfgmod.save_config(c) is True, '配置写入成功时返回 True')
        check(cfgmod.load_config()['keyword_rules'] == c['keyword_rules'], '配置可回读')
        exp = os.path.join(T7, 'export.json')
        check(cfgmod.write_config_file(exp, c) is True, '导出配置成功')
        with open(exp, encoding='utf-8') as f:
            exported = json.load(f)
        check('last_scope' not in exported and 'type_categories' in exported,
              '导出只含规则，不含本机路径记录')
        back, note = cfgmod.read_config_file(exp)
        check(back is not None and back['keyword_rules'] == c['keyword_rules'],
              f'导入配置可还原规则：{note}')
        bad = os.path.join(T7, 'bad.json')
        with open(bad, 'w', encoding='utf-8') as f:
            json.dump({'type_categories': 123, 'keyword_rules': [{'pattern': 1}],
                       'last_scope': 'C:////x'}, f)
        clean2, note2 = cfgmod.read_config_file(bad)
        check(clean2 is None or 'type_categories' not in clean2,
              f'类型不符的规则被拒绝：{note2}')
        broken = os.path.join(T7, 'broken.json')
        with open(broken, 'w', encoding='utf-8') as f:
            f.write('{ not json')
        check(cfgmod.read_config_file(broken)[0] is None, '损坏的配置被拒绝')
        cfgmod.CONFIG_PATH = os.path.join(T7, 'missing_dir', 'config.json')
        check(cfgmod.save_config(c) is False, '目录不存在时配置写入返回 False')
    finally:
        cfgmod.CONFIG_PATH = real_cfg_path
        shutil.rmtree(T7, ignore_errors=True)

    # 7b 回收站不可用时绝不永久删除撤销清单
    H7 = tempfile.mkdtemp(prefix='og_recycle_')
    keep = os.path.join(H7, 'manifest_test.json')
    with open(keep, 'w', encoding='utf-8') as f:
        f.write('{"moves":[]}')
    real_windll = histmod.ctypes.windll

    class _FakeShell:
        @staticmethod
        def SHFileOperationW(op):
            return 1   # 模拟回收站 API 失败

    class _FakeWindll:
        shell32 = _FakeShell()

    histmod.ctypes.windll = _FakeWindll()
    try:
        failed = histmod._to_recycle_bin([keep])
        check(os.path.isfile(keep), '回收站 API 失败时撤销清单没被永久删除')
        check(keep in failed, '失败路径被如实报告')
    finally:
        histmod.ctypes.windll = real_windll
        shutil.rmtree(H7, ignore_errors=True)

    # 7c 查重取消与扫描错误
    D7 = tempfile.mkdtemp(prefix='og_cancel_')
    os.makedirs(os.path.join(D7, '剧A'))
    for k in (1, 2):
        with open(os.path.join(D7, '剧A', f'剧A 第{k}集.mp4'), 'wb') as f:
            f.write(b'x' * 1024)
    cplan = dedup.build_dedup_plan(D7, enable_frames=False,
                                   should_stop=lambda: True)
    check(cplan.get('cancelled') is True, '点停止后返回 cancelled 标记')
    check(not cplan.get('groups') and not cplan.get('dramas'),
          '停止后不产生可删结果')
    check('scan_errors' in cplan and 'ffmpeg_ok' in cplan,
          '结果带回扫描错误与 ffmpeg 状态')
    errs2 = []
    dedup.scan_videos(os.path.join(D7, '不存在'), errors=errs2)
    check(len(errs2) >= 1, f'读不到的目录被记录：{len(errs2)} 条')
    shutil.rmtree(D7, ignore_errors=True)

    # 7d 拆分后的关键入口不能漏
    for fn, names in (('ui/ui_organize.py', ('_on_org_key', '_on_scan_done')),
                      ('ui/ui_dedup.py', ('_on_dedup_key', '_stop_ded_scan')),
                      ('ui/ui_settings.py', ('export_settings', 'import_settings'))):
        with open(os.path.join(BASE, fn), encoding='utf-8') as f:
            tree = ast.parse(f.read())
        defs = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
        check(all(n in defs for n in names), f'{fn} 入口齐全')

    # 7e 互为重复的剧要挨着排；资源管理器定位不能用参数列表（含空格会跑回「文档」）
    print('== 7e) 重复剧相邻 / 资源管理器定位 ==')
    from ui import ui_dedup
    from ui import ui_widgets
    md = ui_dedup.DedupMixin.__new__(ui_dedup.DedupMixin)
    plan8 = {'dramas': [
        {'name': '丙剧', 'locs': [], 'loose': []},
        {'name': '甲剧', 'locs': [{'rel': '甲剧', 'short': '甲剧',
                                   'files': [], 'size': 1}], 'loose': []},
        {'name': '乙剧', 'locs': [{'rel': '乙剧\\乙剧EP1-2', 'short': '乙剧EP1-2',
                                   'files': [], 'size': 1}], 'loose': []},
    ], 'groups': [{'members': [{'item': {'drama': '甲剧'}},
                               {'item': {'drama': '乙剧'}}]}]}
    md.ded_plan = plan8
    md._sort_ded_plan('name', False)
    order = [d['name'] for d in plan8['dramas']]
    check(abs(order.index('甲剧') - order.index('乙剧')) == 1,
          f'互为重复的两部剧挨着展示：{order}')
    check(ui_widgets.open_in_explorer(os.path.join(BASE, '不存在的路径_x'), True) is False,
          '路径不存在时不开资源管理器')
    for fn in ('ui/ui_dedup.py', 'ui/ui_organize.py', 'ui/ui_widgets.py'):
        with open(os.path.join(BASE, fn), encoding='utf-8') as f:
            code = f.read()
        check("subprocess.Popen(['explorer'" not in code,
              f'{fn} 的 /select, 不再用参数列表传')

    # 7f 干扰词长词优先（否则「网盘」把「百度网盘」剥成「百度」）；坏配置要备份
    print('== 7f) 干扰词长词优先 / 配置损坏备份 ==')
    check(clean_title('百度网盘 我的剧 第02集.mp4') == '我的剧',
          '百度网盘 不被剥成 百度')
    check(clean_title('微短剧 我的剧 第1集.mp4') == '我的剧',
          '微短剧 不被剥成 微')
    from core import config as _config
    import tempfile as _tempfile
    old_cfg_path = _config.CONFIG_PATH
    td = _tempfile.mkdtemp(prefix='cfg_test_')
    try:
        _config.CONFIG_PATH = os.path.join(td, 'config.json')
        with open(_config.CONFIG_PATH, 'w', encoding='utf-8') as f:
            f.write('{ 坏掉的 json ')
        bad_cfg = _config.load_config()
        baks = [n for n in os.listdir(td) if n.endswith('.bak')]
        check(bad_cfg.get('enable_frame_check') is True and bool(baks)
              and bool(_config.load_issue()), '坏配置回退默认值并备份、提示')
    finally:
        _config.CONFIG_PATH = old_cfg_path
        shutil.rmtree(td, ignore_errors=True)

    print()
    if FAILS:
        print(f'共 {len(FAILS)} 项失败：')
        for m in FAILS:
            print(' -', m)
        sys.exit(1)
    print('全部测试通过 ✅')


if __name__ == '__main__':
    main()
