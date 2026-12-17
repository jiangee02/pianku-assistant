# -*- coding: utf-8 -*-
"""生成模拟测试数据（全部使用中性示例名，不含真实资源名）"""
import os
import shutil
import subprocess
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from core import fftools

DL = os.path.join(BASE, 'testdata', '下载')


def have_ffmpeg():
    return fftools.have_ffmpeg()


def gen(path, dur, size='640x360', crf=None):
    cmd = [fftools.FFMPEG, '-y', '-v', 'error', '-f', 'lavfi',
           '-i', f'testsrc=duration={dur}:size={size}:rate=10',
           '-pix_fmt', 'yuv420p']
    if crf:
        cmd += ['-crf', str(crf), '-preset', 'veryfast']
    cmd.append(path)
    subprocess.run(cmd, check=True, capture_output=True, timeout=120)


def dummy(path, n=64):
    with open(path, 'wb') as f:
        f.write(bytes(range(256)) * n)


def build():
    if os.path.isdir(DL):
        shutil.rmtree(DL)
    os.makedirs(DL)
    ff = have_ffmpeg()
    durs = {1: 10.0, 2: 12.0, 3: 14.0, 4: 16.0, 5: 18.0, 6: 20.0}

    # 合集 1：正常命名的 4K 合集（6 集）
    d1 = os.path.join(DL, '【4K高清】示例剧集 全100集')
    os.makedirs(d1)
    for ep, dur in durs.items():
        p = os.path.join(d1, f'示例剧集第{ep:02d}集.mp4')
        gen(p, dur) if ff else dummy(p)

    # 合集 2：同一部剧的另一来源，纯数字命名 + 部分转码
    d2 = os.path.join(DL, '示例剧集·完整版')
    os.makedirs(d2)
    for ep in durs:
        p = os.path.join(d2, f'{ep:02d}.mp4')
        if not ff or ep == 1:
            shutil.copyfile(os.path.join(d1, f'示例剧集第{ep:02d}集.mp4'), p)
        elif ep == 2:
            gen(p, durs[ep], size='320x180', crf=45)
        else:
            gen(p, durs[ep], crf=45)

    # 合集 3：另一部剧（应独立成夹）
    d3 = os.path.join(DL, '第二示例剧合集')
    os.makedirs(d3)
    for ep, dur in {1: 11.0, 2: 13.0, 3: 15.0}.items():
        p = os.path.join(d3, f'第二示例剧第{ep}集.mp4')
        gen(p, dur) if ff else dummy(p)

    # 散装单集：与合集内容重复但命名不同
    p = os.path.join(DL, '示例剧集第03集.mp4')
    gen(p, 14.0, crf=45) if ff else shutil.copyfile(os.path.join(d1, '示例剧集第03集.mp4'), p)
    p = os.path.join(DL, '示例剧集第02集(转码).mp4')
    gen(p, 12.0, size='320x180', crf=45) if ff else shutil.copyfile(os.path.join(d1, '示例剧集第02集.mp4'), p)

    # 识别不出的文件（纯数字名 → 待指定）
    p = os.path.join(DL, '999.mp4')
    gen(p, 9.0) if ff else dummy(p)

    # 合集 4：多层嵌套合集包（剧名在子文件夹、文件名纯数字或水印）
    d4 = os.path.join(DL, '示例合集 26部 完结合集')
    os.makedirs(d4)
    sub1 = os.path.join(d4, '《示例剧集三》1~9集完结')
    os.makedirs(sub1)
    for n in (1, 2, 3):
        p = os.path.join(sub1, f'{n}.mp4')
        gen(p, 5.0) if ff else dummy(p)
    sub2 = os.path.join(d4, '示例剧集四 三季全合集')
    os.makedirs(sub2)
    for n in ('1-2', '3-4', '5', '特别篇1', '特别篇7'):
        p = os.path.join(sub2, f'【UPLOADER】{n}.mp4')
        gen(p, 6.0) if ff else dummy(p)
    sub3 = os.path.join(d4, '【示例合集】示例剧集五[第一季完结版]')
    os.makedirs(sub3)
    for n in (11, 12):
        p = os.path.join(sub3, f'{n}.mp4')
        gen(p, 7.0) if ff else dummy(p)
    sub4 = os.path.join(d4, '《示例剧集六》第一季全31集 完结')
    os.makedirs(sub4)
    eps = ['示例剧集六1 附篇甲', '示例剧集六2 附篇乙',
           '示例剧集六10', '示例剧集六11', '示例剧集六16_wm', '示例剧集六17_wm',
           '示例剧集六20-29']
    for i, n in enumerate(eps):
        p = os.path.join(sub4, f'{n}.mp4')
        gen(p, 9.0 + i) if ff else dummy(p)
    sub5 = os.path.join(d4, '示例剧集七合集')
    os.makedirs(sub5)
    for n in ('示例剧集七 8', '示例剧集七 第10集', '示例剧集七 第13集_new',
              '示例剧集七1', '示例剧集七11_new'):
        p = os.path.join(sub5, f'{n}.mp4')
        gen(p, 4.0) if ff else dummy(p)

    # 合集 5：中文数字集数 / 上下部标记
    dw = os.path.join(DL, 'up主甲')
    os.makedirs(dw, exist_ok=True)
    for n, dur in (('《样例剧甲》 第三集_new', 21.0),
                   ('《样例剧甲》 第七集_new', 22.0),
                   ('样例剧乙（上）_new', 23.0),
                   ('样例剧乙（下）_new', 24.0)):
        p = os.path.join(dw, f'{n}.mp4')
        gen(p, dur) if ff else dummy(p)
    d7 = os.path.join(DL, 'AI真人短剧 二')
    os.makedirs(d7)
    for n in ('第一集', '第二集', '第三集', '第四集（完结）'):
        p = os.path.join(d7, f'样例剧丙 {n}.mp4')
        gen(p, 25.0) if ff else dummy(p)

    # 合集 6：资源整合包（英文剧名 + 集数区间，多包覆盖）
    pkgA = os.path.join(DL, '资源整合包A', 'drama1-4')
    os.makedirs(pkgA)
    dursJ = {1: 5.0, 2: 6.0, 3: 7.0, 4: 8.0}
    for ep, dur in dursJ.items():
        p = os.path.join(pkgA, f'{ep}.mp4')
        gen(p, dur) if ff else dummy(p)
    pkgB1 = os.path.join(DL, '资源整合包B', 'drama1-7')
    os.makedirs(pkgB1)
    for ep in dursJ:
        p = os.path.join(pkgB1, f'{ep}.mp4')
        if ff:
            shutil.copyfile(os.path.join(pkgA, f'{ep}.mp4'), p)
        else:
            dummy(p)
    for ep, dur in {5: 9.0, 6: 10.0, 7: 11.0}.items():
        p = os.path.join(pkgB1, f'{ep}.mp4')
        gen(p, dur) if ff else dummy(p)
    pkgB2 = os.path.join(DL, '资源整合包B', 'drama5-7')
    os.makedirs(pkgB2)
    for ep, dur in {5: 9.0, 6: 10.0, 7: 11.0}.items():
        p = os.path.join(pkgB2, f'{ep}.mp4')
        gen(p, dur, crf=45) if ff else dummy(p)

    # 合集 7：散装文件公共前缀归并（两集不同副标题）
    dy = os.path.join(DL, '来源包乙')
    os.makedirs(dy)
    for n, dur in (('样例系列A SampleA作品系列 三 战斗篇 第一人称视角 上', 30.0),
                   ('样例系列A SampleA作品系列 二 宫廷篇 第一人称视角 下', 31.0)):
        p = os.path.join(dy, f'{n}.mp4')
        gen(p, dur) if ff else dummy(p)

    # 合集 12：目录名是文件名的干净前缀形态（mp4/独播 碎片污染）
    dE1 = os.path.join(DL, '来源包丁', '样例剧A_第7-10集')
    os.makedirs(dE1)
    for n, dur in (('样例剧A mp4 7', 50.0), ('样例剧A mp4 8', 51.0)):
        p = os.path.join(dE1, f'{n}.mp4')
        gen(p, dur) if ff else dummy(p)
    dE2 = os.path.join(DL, '来源包丁', '样例剧A')
    os.makedirs(dE2)
    for n, dur in (('样例剧A 独播 7', 52.0), ('样例剧A 独播 8', 53.0)):
        p = os.path.join(dE2, f'{n}.mp4')
        gen(p, dur) if ff else dummy(p)

    # 合集 13：目录名与子夹名公共前缀（缺前书名号）
    pkg_c = os.path.join(DL, '来源包丙', 'B中样例剧2-小熊篇')
    os.makedirs(os.path.join(pkg_c, 'B中样例剧3-5小林篇'))
    os.makedirs(os.path.join(pkg_c, 'B中样例剧6-11'))
    p = os.path.join(pkg_c, 'B中样例剧2-小熊篇.mp4.mp4')
    gen(p, 40.0) if ff else dummy(p)
    for n, dur in ((r'B中样例剧3-5小林篇\1.mp4', 41.0),
                   (r'B中样例剧3-5小林篇\2.mp4', 42.0),
                   (r'B中样例剧6-11\3.mp4', 43.0)):
        p = os.path.join(pkg_c, n)
        gen(p, dur) if ff else dummy(p)

    # 合集 14：深层嵌套（三层）
    dd = os.path.join(DL, '深层合集包', '新建文件夹2', '示例剧集八合集')
    os.makedirs(dd)
    for ep, dur in {1: 32.0, 2: 33.0}.items():
        p = os.path.join(dd, f'示例剧集八{ep}.mp4')
        gen(p, dur) if ff else dummy(p)

    # 非视频文件
    with open(os.path.join(DL, '单据模板.pdf'), 'wb') as f:
        f.write(b'%PDF-1.4 test')
    with open(os.path.join(DL, '说明.txt'), 'w', encoding='utf-8') as f:
        f.write('test')
    from PIL import Image
    Image.new('RGB', (64, 64), 'red').save(os.path.join(DL, '截图01.png'))

    # 类型模式测试文件夹
    t = os.path.join(BASE, 'testdata', '类型测试')
    if os.path.isdir(t):
        shutil.rmtree(t)
    os.makedirs(os.path.join(t, '子目录'))
    shutil.copyfile(os.path.join(DL, '单据模板.pdf'), os.path.join(t, '单据模板.pdf'))
    shutil.copyfile(os.path.join(DL, '截图01.png'), os.path.join(t, '子目录', '截图01.png'))
    return {'ffmpeg': ff, 'download': DL}


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    info = build()
    print('testdata ready, ffmpeg =', info['ffmpeg'])
