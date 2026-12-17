# 片库整理助手

这是一个本地视频库整理与查重工具。把下载、收藏来的视频包整理进自己的片库，并清理重复内容。
适用于短剧、网剧、动画、影视合集、课程视频等各类本地视频，不绑定某一种内容类型。

整理和删除都是「先预览 → 确认 → 执行」：整理可回退，删除进回收站。

## 功能

- **按剧名聚类整理**：识别剧名、集数、季数、上下部，合并分散的文件夹，去掉多余中间层
- **按类型 / 关键词归类**：按扩展名分类，或使用「目标文件夹=关键词1|关键词2」规则
- **查重清理**：内容指纹、时长指纹、画面帧比对、跨剧重复、同剧补漏、整包覆盖检测
- **安全兜底**：目标空间预检、整理清单可回退、删除走系统回收站、后台异常写日志

## 快速使用

1. 前往本项目的 **Releases** 页面，下载解压最新压缩包
3. 双击 `片库整理助手.exe` 运行即可

### 环境要求

以下内容仅从源码运行或自行打包时需要。

- Windows 10 / 11（64 位）
- Python 3.10+
- [FFmpeg](https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip) 预编译包，下载解压后，把 `bin` 目录里的 `ffmpeg.exe`、`ffprobe.exe` 放到项目根目录或 `tools/` 子目录。本项目打包产物里也有该工具。

### 从源码运行

```bash
pip install -r requirements.txt
python app.py
```

自检：

```bash
python app.py --selftest
```

### 打包

```bash
pip install pyinstaller
pyinstaller 片库整理助手.spec --noconfirm
```

产物为 `dist/片库整理助手.exe`。发布时与 `ffmpeg.exe`、`ffprobe.exe` 一起打包压缩即可。

### 测试

```bash
python tests/run_tests.py
```

测试会用 FFmpeg 合成中性的示例视频，覆盖整理、改名、关键词、查重分组、回退等核心逻辑。
运行结束后会在 `testdata/` 留下测试素材，可直接删除。

## 目录结构

```
app.py            启动入口
core/             核心逻辑：整理、查重、文件解析、配置
ui/               界面：整理页、查重页、设置页、历史记录
tests/            自动测试与测试素材生成
片库整理助手.spec  PyInstaller 打包配置
```

## 数据与隐私

- 配置、日志、撤销记录和查重缓存保存在 `%APPDATA%\片库整理助手\`
- 从旧版本 `%APPDATA%\整理助手\` 升级时，首次启动会自动迁移配置和查重缓存
- 所有处理都在本地完成，不上传文件、文件名或统计信息
