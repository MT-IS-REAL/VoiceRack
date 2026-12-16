# 开发与测试

[返回首页](../README.md) · [使用指南](guide.md)

在 64 位 Windows 上使用带 Tk 的 CPython 3.13。项目通过 Windows API 管理插件窗口和快捷键，音频使用 WASAPI。下面的命令在仓库根目录的 PowerShell 中执行。

## 安装和运行

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: -r requirements.txt
.\.venv\Scripts\python.exe -I -X utf8 rack.py
```

没有安装 Python Launcher 时，可以用 `python --version` 确认版本，再将第一行中的 `py -3.13` 换成 `python`。运行过程中请保留源码目录的写权限，软件会在此保存本地配置。

## 验证

```powershell
.\Start-VoiceRack.cmd --check
.\.venv\Scripts\python.exe -m pip check
```

也可以直接执行 `.\.venv\Scripts\python.exe -I -X utf8 -m unittest discover -s tests -v`。测试使用生成的音频块和临时目录，模拟无虚拟声卡的设备列表。测试需要 Windows 的 Tk 环境，不录制麦克风，不加载第三方插件。

在提交涉及设备或插件的改动前，建议用耳机手动检查仅监听、传输、静音和停止。涉及 FL 导入时，用自己有权使用的预设测试，并确认有不支持的插件时能在预览中跳过。

## 模块

| 文件 | 职责 |
| --- | --- |
| `rack.py` | 混音器、音频回调、设备选择、预设和导入预览 |
| `chain_files.py` | 读写单条效果链，解析 FL 混音器状态，匹配本地插件 |
| `catalog.py` | 扫描和筛选本地插件目录与 FL 安装记录 |
| `shortcuts.py` | 注册和释放 Windows 全局热键 |
| `editor_window.py` | 管理 VST3 原生编辑器的位置和标题 |

问题报告可以写明 Windows 与 Python 版本、软件内的缓冲大小、出问题的插件版本、复现步骤及现象。截图和错误信息请先遮去用户名、文件路径等私人内容。
