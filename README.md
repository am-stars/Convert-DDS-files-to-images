# DDS2Img — DDS 图片批量转换器

一个基于 Tkinter + Pillow 的 Windows 桌面小工具，用来把 `.dds` 纹理批量转换成常见图片格式（PNG / JPG / WEBP / BMP / TIFF），支持旋转、翻转、递归子目录、保留目录结构等选项。

主窗口、文件列表和输出目录框都支持**拖拽文件和文件夹**。

## 功能

- 批量转换 `.dds` 到 PNG / JPG / WEBP / BMP / TIFF
- 拖入文件或文件夹，或用按钮添加
- 右侧预览面板：选中列表中的文件即可预览，并实时套用旋转/翻转效果
- 递归搜索子目录
- 保留相对目录结构输出
- 顺时针 0/90/180/270° 旋转，水平/垂直翻转
- JPG / WEBP 质量可调，PNG 自动 `optimize`
- 覆盖或跳过已有文件
- 独立后台线程转换，可随时取消
- 实时日志与进度条

## 直接使用

下载 [`DDS2Img.exe`](DDS2Img.exe) 双击运行即可，无需安装 Python。

## 从源码运行

```powershell
py -3.13 -m venv build_env
.\build_env\Scripts\python.exe -m pip install pillow tkinterdnd2
.\build_env\Scripts\python.exe src\dds2img_gui.py
```

## 重新打包

```powershell
.\build_env\Scripts\python.exe -m pip install pyinstaller
cd src
..\build_env\Scripts\python.exe -m PyInstaller --noconfirm --onefile --windowed `
    --name DDS2Img --collect-all tkinterdnd2 dds2img_gui.py
```

产物在 `src\dist\DDS2Img.exe`。

## 依赖

- Python 3.13
- Pillow
- tkinterdnd2（拖拽支持，可选；缺失时会自动降级为按钮模式）

## License

MIT
