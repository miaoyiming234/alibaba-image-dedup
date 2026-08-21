# Alibaba Image Dedup Tool / 阿里国际站主图去重工具

为阿里巴巴国际站卖家设计的批量主图去重工具。平台用感知哈希（pHash/dHash）检测重复商品主图——仅仅改动 1 个像素无效（缩放时被平均稀释）。本工具组合多种图像变换，让新图与源图的感知哈希距离 ≥ 12，绕过重复检测。

A batch tool for Alibaba.com sellers to deduplicate product main images. The platform detects duplicate listings via perceptual hashing (pHash/dHash) — changing a single pixel doesn't work (it gets averaged away during resize). This tool combines multiple image transforms so the perceptual hash distance between the new image and the source is ≥ 12, bypassing duplicate detection.

## 功能 Features

- **拖拽批量处理** Drag & drop batch processing（整个窗口任意位置均可拖入，支持文件夹）
- **10 种变换独立开关 + 强度调节** 10 independent transforms with adjustable strength：
  - 加边框 Border（2~100 px）
  - 随机裁剪 Crop（1~15%）
  - 亮度 Brightness / 对比度 Contrast / 色温 Color（±5~50%）
  - 色相旋转 Hue rotation（5~180°）
  - 旋转 Rotation（0~180°，白边填充）
  - 水平镜像 Mirror（35% 概率）
  - 锐度 Sharpness（±2~30%）
  - JPEG 重压缩 Re-compression（55~100 质量）
  - 自定义水印 Custom watermark（文字/透明度/数量/字号）
- **多变体互相去重** Multi-variant mutual dedup：每个变体与原图及所有已有变体两两哈希差 ≥ 12，不达标自动重试
- **pHash 自动验证** Auto pHash verification：差异 < 12 重新生成，重试 3 次仍不达标仅剔除该变体
- **输出文件名 ≤ 30 字符** Filename ≤ 30 chars（阿里国际站上传规范，超长自动截断）
- **配置自动记忆** Config persistence（QSettings）

## 使用 Usage

下载 `dist/ImageDedupTool_v3.1.exe`（或更高版本），双击运行（无需安装 Python）。

1. 把产品主图拖进窗口（或点「添加图片」）
2. 选好输出文件夹
3. 可选：点「变换设置...」逐项开关变换、调强度；设变体数量
4. 点「开始处理」，日志实时显示每个变体与原图及其他变体的哈希差

也可运行源码：`pip install PySide6 Pillow imagehash`，然后 `python image_dedup_gui.py`。

## 技术说明 Technical notes

- 感知哈希对比的是图像**频率结构**而非绝对亮度 → 像素级调整（亮度/对比度/色温/色相/锐度）对 pHash 影响有限，结构级变换（加边框/裁剪/旋转/镜像）效果显著，建议组合使用
- 水印使用真 alpha 合成（RGBA overlay + alpha_composite）
- 色相旋转通过 HSV 通道偏移实现（Pillow H 通道 0-255 = 0-360°）
- 阈值/重试参数：`HASH_THRESHOLD=12`、`MAX_GEN_RETRIES=3`、`MAX_FILENAME_LEN=30`

## 版本历史 Changelog

| 版本 | 说明 |
|------|------|
| v3.1 | 输出文件名限制 30 字符 |
| v3.0 | 重试次数 3 次，逐变体剔除 |
| v2.9 | 跳过机制改为逐变体剔除（不合格变体不拖累整张图） |
| v2.8 | 重试次数 10 次 |
| v2.7 | 新增色相旋转 |
| v2.6 | 阈值回调 12，变体两两互检日志明细化 |
| v2.5 | 阈值 10，重试 5 次，exe 带版本号 |
| v2.4 | 水印透明度/数量/字号 |
| v2.3 | 自定义水印文字、旋转 ±180°、多变体互检 |
| v2.2 | 10 种变换独立开关与强度 |
| v2.1 | 修复保存扩展名 bug、全窗口拖拽 |
| v2.0 | GUI 版 |

## License

MIT License
