"""
阿里国际站主图去重工具 GUI 版 v2.3
Alibaba Image Dedup Tool GUI v2.3

GUI 界面,支持:
  - 拖拽批量添加图片(整个窗口任意位置均可拖入)
  - 缩略图列表预览
  - 设置输出文件夹
  - 每种变换独立开关 + 程度范围设置(弹出对话框)
  - 变体数量/pHash验证选项
  - 进度条 + 日志输出

v2.1 修复: 单变体输出文件名缺失 .jpg 后缀导致保存失败;拖拽支持扩展到整个主窗口。
v2.2 新增: 9种变换+水印全部支持独立开关和强度调节,配置自动记忆。
v2.3 新增: 水印支持自定义文字;旋转范围扩到 ±180 度;多变体间互相去重(每个变体
      与原图及之前所有变体的感知哈希差都 >= 阈值,不触发平台重复检测)。
v2.4 新增: 水印增加透明度/数量/大小三个调节项(真正的 alpha 合成透明度)。
v2.5 调整: 哈希差异阈值 12 -> 10;单个变体最多重试 5 次,仍不达标则跳过整张图;
      exe 文件名带版本号(如 ImageDedupTool_v2.5.exe),保留历史版本。
v2.6 调整: 哈希差异阈值回调到 12;变体间两两互检日志明细化(显示每个变体与原图
      及每个已有变体的具体哈希差),差异 <12 的重新生成并循环复检直到全部达标。
v2.7 新增: 随机色相旋转功能(HSV 通道偏移,默认关闭,可调 5~180 度)。
v2.8 调整: 单个变体最大重试次数 5 -> 10,仍不达标才跳过整张图。
v2.9 调整: 跳过机制改为逐变体剔除——某个变体重试 10 次不达标仅剔除该变体,
      继续生成下一个变体,不再跳过整张图。
v3.0 调整: 单个变体最大重试次数 10 -> 3,仍不达标才剔除该变体。
v3.1 新增: 输出文件名限制在 30 字符以内(含 .jpg),超长自动截断(阿里国际站上传规范)。

打包: pyinstaller --onefile --windowed image_dedup_gui.py
"""

import os
import sys
import random

from PySide6.QtCore import Qt, Signal, QThread, QSize, QUrl, QSettings
from PySide6.QtGui import QPixmap, QImageReader, QIcon, QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QListWidget, QListWidgetItem, QLabel, QPushButton, QLineEdit,
    QSpinBox, QCheckBox, QProgressBar, QPlainTextEdit, QFileDialog,
    QMessageBox, QGroupBox, QAbstractItemView, QDialog, QGridLayout,
    QDialogButtonBox
)

try:
    from PIL import Image, ImageEnhance, ImageOps, ImageDraw, ImageFont
except ImportError:
    Image = None

# ============================================================
# 核心变换逻辑(每项支持开关 + 强度)
# ============================================================

IMAGE_EXTS = ('.jpg', '.jpeg', '.png', '.webp', '.bmp', '.tiff', '.tif')

# 默认配置: strength 单位见 TRANSFORM_ROWS 说明
DEFAULT_CONFIG = {
    'border':     {'enabled': True,  'strength': 50},
    'crop':       {'enabled': True,  'strength': 10},
    'brightness': {'enabled': True,  'strength': 30},
    'contrast':   {'enabled': True,  'strength': 25},
    'color':      {'enabled': True,  'strength': 15},
    'hue':        {'enabled': False, 'strength': 30},
    'rotation':   {'enabled': True,  'strength': 5},
    'mirror':     {'enabled': True,  'strength': 0},
    'sharpness':  {'enabled': True,  'strength': 12},
    'jpeg':       {'enabled': True,  'strength': 92},
    'watermark':  {'enabled': False, 'strength': 0, 'text': '',
                   'opacity': 50, 'count': 1, 'size': 24},
}

# 变换行定义: (key, 显示名, 强度范围或None, 单位后缀, 说明)
TRANSFORM_ROWS = [
    ('border',     '加边框',      (2, 100), ' px',   '白色边框宽度,改变宽高比和缩放映射'),
    ('crop',       '随机裁剪',    (1, 15),  ' %',    '裁掉边缘百分比,改变构图'),
    ('brightness', '亮度调整',    (5, 50),  ' %',    '变亮或变暗的最大幅度'),
    ('contrast',   '对比度调整',  (5, 50),  ' %',    '增强或减弱对比度的最大幅度'),
    ('color',      '色温/饱和度', (3, 30),  ' %',    '色彩饱和度的最大调整幅度'),
    ('hue',        '色相旋转',    (5, 180), ' 度',   '随机旋转色相(如红变蓝),注意会改变产品颜色'),
    ('rotation',   '旋转',        (0, 180), ' 度',   '旋转角度(正负随机,白边填充)'),
    ('mirror',     '水平镜像',    None,     '',      '35%概率左右翻转'),
    ('sharpness',  '锐度调整',    (2, 30),  ' %',    '锐化或柔化的最大幅度'),
    ('jpeg',       'JPEG重压缩',  (55, 100), '',     '目标JPEG质量(越低压缩越狠)'),
    ('watermark',  '水印文字',    None,     '',      '叠加自定义文字水印(可调透明度/数量/大小,留空随机)'),
]


def _signed_factor(seed_gen, strength):
    """±strength% 幅度内随机,整体取变强或变弱方向"""
    amp = seed_gen.uniform(strength * 0.006, strength * 0.01)
    if seed_gen.random() < 0.5:
        return 1 - amp
    return 1 + amp


def apply_border(img, seed_gen, strength):
    border = seed_gen.randint(max(2, int(strength * 0.6)), max(2, strength))
    r = seed_gen.randint(220, 255)
    g = seed_gen.randint(220, 255)
    b = seed_gen.randint(220, 255)
    return ImageOps.expand(img, border=border, fill=(r, g, b))


def apply_crop(img, seed_gen, strength):
    w, h = img.size
    pct = seed_gen.uniform(strength * 0.006, strength * 0.01)
    left = int(w * pct)
    top = int(h * pct)
    right = int(w * (1 - pct))
    bottom = int(h * (1 - pct))
    return img.crop((left, top, right, bottom))


def apply_brightness(img, seed_gen, strength):
    return ImageEnhance.Brightness(img).enhance(_signed_factor(seed_gen, strength))


def apply_contrast(img, seed_gen, strength):
    return ImageEnhance.Contrast(img).enhance(_signed_factor(seed_gen, strength))


def apply_color_shift(img, seed_gen, strength):
    return ImageEnhance.Color(img).enhance(_signed_factor(seed_gen, strength))


def apply_hue_shift(img, seed_gen, strength):
    """随机旋转色相 ±strength 度(0~180)

    Pillow 的 HSV 模式中 H 通道为 0~255(对应 0~360 度),
    对 H 通道整体偏移并取模 256 实现色相旋转。
    """
    max_offset = int(strength * 255 / 360)
    lo = max(1, int(max_offset * 0.6))
    offset = seed_gen.choice([-1, 1]) * seed_gen.randint(lo, max(lo, max_offset))
    hsv = img.convert('HSV')
    h, s, v = hsv.split()
    h = h.point(lambda x: (x + offset) % 256)
    hsv = Image.merge('HSV', (h, s, v))
    return hsv.convert('RGB')


def apply_rotation(img, seed_gen, strength):
    """旋转 ±strength 度,expand 保留完整画面,白边填充"""
    lo = strength * 0.3
    hi = max(strength, lo)
    angle = seed_gen.choice([-1, 1]) * seed_gen.uniform(lo, hi)
    return img.rotate(angle, expand=True, fillcolor=(255, 255, 255))


def apply_mirror(img, seed_gen, strength=None):
    if seed_gen.random() < 0.35:
        return ImageOps.mirror(img)
    return img


def apply_sharpness(img, seed_gen, strength):
    return ImageEnhance.Sharpness(img).enhance(_signed_factor(seed_gen, strength))


def apply_jpeg_noise(img, seed_gen, strength):
    import io
    buf = io.BytesIO()
    quality = seed_gen.randint(max(55, strength - 25), strength)
    img.save(buf, format='JPEG', quality=quality)
    buf.seek(0)
    return Image.open(buf).convert('RGB')


def apply_watermark_text(img, seed_gen, text=None, opacity=50, count=1, size=24):
    """叠加水印文字(支持自定义文字/透明度/数量/字号)

    - text 为空时从默认列表随机选
    - opacity: 0~100 的透明度百分比(真 alpha 合成)
    - count: 水印数量
    - size: 字号(px)
    """
    w, h = img.size
    if text and text.strip():
        texts = [text.strip()]
    else:
        texts = ["", "SKU", "NEW", "HOT", "TOP", "SALE", "BEST"]
    font_size = max(8, int(size))
    try:
        font = ImageFont.truetype("arial.ttf", font_size)
    except Exception:
        font = ImageFont.load_default()
    alpha = max(10, min(255, int(255 * opacity / 100)))

    overlay = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    for _ in range(max(1, int(count))):
        chosen = seed_gen.choice(texts)
        if not chosen:
            continue
        tw = d.textlength(chosen, font=font)
        x = seed_gen.randint(0, max(0, int(w - tw)))
        y = seed_gen.randint(0, max(0, h - font_size))
        d.text((x, y), chosen, fill=(70, 70, 70, alpha), font=font)

    base = img.convert('RGBA')
    merged = Image.alpha_composite(base, overlay)
    return merged.convert('RGB')


# 变换调度表: key -> (函数, 是否有强度)
TRANSFORM_FUNCS = {
    'border':     (apply_border, True),
    'crop':       (apply_crop, True),
    'brightness': (apply_brightness, True),
    'contrast':   (apply_contrast, True),
    'color':      (apply_color_shift, True),
    'hue':        (apply_hue_shift, True),
    'rotation':   (apply_rotation, True),
    'mirror':     (apply_mirror, False),
    'sharpness':  (apply_sharpness, True),
    'jpeg':       (apply_jpeg_noise, True),
    'watermark':  (apply_watermark_text, False),
}


def transform_image(img, seed=None, config=None):
    """按配置应用启用的变换"""
    cfg = config or DEFAULT_CONFIG
    seed_gen = random.Random(seed) if seed is not None else random.Random()
    result = img.copy()
    for key, item in cfg.items():
        if not item.get('enabled'):
            continue
        fn, has_strength = TRANSFORM_FUNCS[key]
        try:
            if key == 'watermark':
                wm = cfg.get('watermark', {})
                result = fn(result, seed_gen,
                            text=wm.get('text', ''),
                            opacity=wm.get('opacity', 50),
                            count=wm.get('count', 1),
                            size=wm.get('size', 24))
            elif has_strength:
                result = fn(result, seed_gen, item.get('strength', 0))
            else:
                result = fn(result, seed_gen)
        except Exception:
            pass
    result = result.resize((800, 800), Image.LANCZOS)
    return result


def compute_phash(img):
    try:
        import imagehash
        return imagehash.phash(img)
    except Exception:
        return None


# 哈希差异阈值: 差异小于该值视为重复,重新生成
HASH_THRESHOLD = 12
# 单个变体最大生成尝试次数: 超限仍未达标则剔除该变体
MAX_GEN_RETRIES = 3
# 输出文件名最大长度(含扩展名),阿里国际站上传限制 30 字符
MAX_FILENAME_LEN = 30
OUTPUT_EXT = '.jpg'


def transform_with_verify(img, seed=None, config=None, max_retries=MAX_GEN_RETRIES, threshold=HASH_THRESHOLD):
    """变换 + pHash 验证,不达标自动重试"""
    result = transform_image(img, seed=seed, config=config)
    dist = None
    for attempt in range(max_retries):
        s = (seed + attempt * 997) if seed is not None else None
        result = transform_image(img, seed=s, config=config)
        dist = _distance(img, result)
        if dist is None:
            return result, None
        if dist >= threshold:
            return result, dist
    return result, dist


def generate_variants(img, num_variants, config, threshold=HASH_THRESHOLD, max_retries=MAX_GEN_RETRIES):
    """生成多个变体,保证每个变体与原图及之前所有变体都互不重复

    某变体连续 max_retries 次生成都未达标时,剔除该变体(不输出),继续生成下一个变体。
    返回 (variants, rejected):
      - variants: [(image, [与原图及已有变体的哈希距离列表]), ...],可能少于 num_variants
      - rejected: 被剔除的变体序号列表(0 起始)
    """
    orig_hash = compute_phash(img)
    hashes = [orig_hash]
    variants = []
    rejected = []
    for v in range(num_variants):
        achieved = False
        best = None
        best_dists = []
        for attempt in range(max_retries):
            seed = v * 1000 + attempt * 997 + 1
            cand = transform_image(img, seed=seed, config=config)
            ch = compute_phash(cand)
            if ch is None:
                best, best_dists = cand, []
                hashes.append(None)
                achieved = True
                break
            dists = [orig_hash - ch] + [h - ch for h in hashes[1:] if h is not None]
            best, best_dists = cand, dists
            if min(dists) >= threshold:
                hashes.append(ch)
                achieved = True
                break
        if not achieved:
            rejected.append(v)
            continue
        variants.append((best, best_dists))
    return variants, rejected


def _distance(orig, variant):
    oh = compute_phash(orig)
    vh = compute_phash(variant)
    if oh is None or vh is None:
        return None
    return oh - vh


# ============================================================
# 拖拽列表控件
# ============================================================

def collect_dropped_paths(event):
    """从拖拽事件中收集图片路径(支持文件与文件夹)"""
    paths = []
    for url in event.mimeData().urls():
        path = url.toLocalFile()
        if not path:
            continue
        if path.lower().endswith(IMAGE_EXTS):
            paths.append(path)
        elif os.path.isdir(path):
            for root, _, files in os.walk(path):
                for f in files:
                    if f.lower().endswith(IMAGE_EXTS):
                        paths.append(os.path.join(root, f))
    return paths


class DropListWidget(QListWidget):
    files_dropped = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setIconSize(QSize(64, 64))
        self.setViewMode(QListWidget.IconMode)
        self.setMovement(QListWidget.Static)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setSpacing(6)
        self.setStyleSheet(
            "QListWidget { border: 2px dashed #534AB7; border-radius: 8px;"
            " background: #EEEDFE; padding: 8px; }"
            "QListWidget::item { border: 1px solid #CECBF6; border-radius: 6px;"
            " background: white; padding: 4px; }"
            "QListWidget::item:selected { background: #CECBF6; }"
        )

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.setDropAction(Qt.CopyAction)
            event.accept()

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.setDropAction(Qt.CopyAction)
            event.accept()

    def dropEvent(self, event):
        paths = collect_dropped_paths(event)
        if paths:
            self.files_dropped.emit(paths)
            event.acceptProposedAction()


# ============================================================
# 变换设置对话框
# ============================================================

class TransformDialog(QDialog):
    def __init__(self, config, parent=None):
        super().__init__(parent)
        self.setWindowTitle("变换设置")
        self.setMinimumWidth(560)
        self._checkboxes = {}
        self._spinboxes = {}
        self._text_edits = {}

        root = QVBoxLayout(self)
        tip = QLabel(
            "勾选要启用的变换,并调节强度。强度越大,与原图的差异越大,"
            "越容易绕过重复检测,但画面变化也越明显。\n"
            "提示: 亮度/对比度/色温/锐度属于像素级调整,对感知哈希影响较小;"
            "加边框/裁剪/旋转/镜像属于结构级变换,效果更明显,建议组合使用。")
        tip.setWordWrap(True)
        tip.setStyleSheet(
            "background: #EEEDFE; color: #3C3489; border-radius: 8px;"
            "padding: 8px 12px; font-size: 12px;")
        root.addWidget(tip)

        grid = QGridLayout()
        grid.setSpacing(8)
        grid.addWidget(QLabel("变换"), 0, 0)
        grid.addWidget(QLabel("强度/文字"), 0, 1)
        grid.addWidget(QLabel("说明"), 0, 2)

        for row, (key, name, srange, suffix, desc) in enumerate(TRANSFORM_ROWS, 1):
            chk = QCheckBox(name)
            chk.setChecked(config[key]['enabled'])
            self._checkboxes[key] = chk
            grid.addWidget(chk, row, 0)

            if key == 'watermark':
                edit = QLineEdit(config[key].get('text', ''))
                edit.setPlaceholderText("输入自定义水印文字...")
                edit.setEnabled(chk.isChecked())
                chk.toggled.connect(edit.setEnabled)
                self._text_edits[key] = edit
                grid.addWidget(edit, row, 1)
            elif srange is not None:
                spin = QSpinBox()
                spin.setRange(*srange)
                spin.setValue(config[key]['strength'])
                if suffix:
                    spin.setSuffix(suffix)
                spin.setEnabled(chk.isChecked())
                chk.toggled.connect(spin.setEnabled)
                self._spinboxes[key] = spin
                grid.addWidget(spin, row, 1)
            else:
                lbl = QLabel("—")
                lbl.setStyleSheet("color: #888780;")
                grid.addWidget(lbl, row, 1)

            lbl_desc = QLabel(desc)
            lbl_desc.setStyleSheet("color: #888780; font-size: 12px;")
            lbl_desc.setWordWrap(True)
            grid.addWidget(lbl_desc, row, 2)

        # 水印参数子行(透明度/数量/字号),跟随水印开关
        if 'watermark' in config:
            wm_chk = self._checkboxes['watermark']
            wm_row = len(TRANSFORM_ROWS) + 1
            lbl_wm = QLabel("水印参数:")
            lbl_wm.setStyleSheet("color: #888780; font-size: 12px;")
            grid.addWidget(lbl_wm, wm_row, 0)

            self._wm_opacity = QSpinBox()
            self._wm_opacity.setRange(1, 100)
            self._wm_opacity.setValue(config['watermark'].get('opacity', 50))
            self._wm_opacity.setSuffix(" %")
            self._wm_opacity.setToolTip("水印文字透明度(100=不透明)")
            self._wm_count = QSpinBox()
            self._wm_count.setRange(1, 10)
            self._wm_count.setValue(config['watermark'].get('count', 1))
            self._wm_count.setSuffix(" 个")
            self._wm_count.setToolTip("图片上叠加的水印数量")
            self._wm_size = QSpinBox()
            self._wm_size.setRange(10, 60)
            self._wm_size.setValue(config['watermark'].get('size', 24))
            self._wm_size.setSuffix(" px")
            self._wm_size.setToolTip("水印文字字号")
            for s in (self._wm_opacity, self._wm_count, self._wm_size):
                s.setEnabled(wm_chk.isChecked())
                wm_chk.toggled.connect(s.setEnabled)

            wm_box = QHBoxLayout()
            wm_box.setSpacing(6)
            for lbl, spin in (("透明度", self._wm_opacity), ("数量", self._wm_count), ("字号", self._wm_size)):
                wm_box.addWidget(QLabel(lbl))
                wm_box.addWidget(spin)
            wm_box.addStretch()
            wm_widget = QWidget()
            wm_widget.setLayout(wm_box)
            grid.addWidget(wm_widget, wm_row, 1, 1, 2)

        grid.setColumnStretch(2, 1)
        root.addLayout(grid)

        btn_box = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel | QDialogButtonBox.RestoreDefaults)
        btn_box.button(QDialogButtonBox.Ok).setText("确定")
        btn_box.button(QDialogButtonBox.Cancel).setText("取消")
        btn_box.button(QDialogButtonBox.RestoreDefaults).setText("恢复默认")
        btn_box.accepted.connect(self.accept)
        btn_box.rejected.connect(self.reject)
        btn_box.button(QDialogButtonBox.RestoreDefaults).clicked.connect(
            self._restore_defaults)
        root.addWidget(btn_box)

    def _restore_defaults(self):
        for key, item in DEFAULT_CONFIG.items():
            self._checkboxes[key].setChecked(item['enabled'])
            if key in self._spinboxes:
                self._spinboxes[key].setValue(item['strength'])
            if key in self._text_edits:
                self._text_edits[key].setText(item.get('text', ''))
        if hasattr(self, '_wm_opacity'):
            self._wm_opacity.setValue(DEFAULT_CONFIG['watermark'].get('opacity', 50))
            self._wm_count.setValue(DEFAULT_CONFIG['watermark'].get('count', 1))
            self._wm_size.setValue(DEFAULT_CONFIG['watermark'].get('size', 24))

    def get_config(self):
        cfg = {}
        for key, item in DEFAULT_CONFIG.items():
            entry = {
                'enabled': self._checkboxes[key].isChecked(),
                'strength': self._spinboxes[key].value() if key in self._spinboxes else 0,
            }
            if key in self._text_edits:
                entry['text'] = self._text_edits[key].text().strip()
            if key == 'watermark' and hasattr(self, '_wm_opacity'):
                entry['opacity'] = self._wm_opacity.value()
                entry['count'] = self._wm_count.value()
                entry['size'] = self._wm_size.value()
            cfg[key] = entry
        return cfg


# ============================================================
# 后台处理线程
# ============================================================

class Worker(QThread):
    progress = Signal(int, int, str)      # 当前序号, 总数, 消息
    log = Signal(str)                     # 日志行
    finished_all = Signal(int, int, int)  # 成功数, 失败数, 跳过数

    def __init__(self, tasks, output_dir, num_variants, config, verify, parent=None):
        super().__init__(parent)
        self.tasks = tasks                # [(input_path, output_base), ...]
        self.output_dir = output_dir
        self.num_variants = num_variants
        self.config = config
        self.verify = verify

    def run(self):
        total = sum(self.num_variants for _ in self.tasks)
        done = 0
        ok = 0
        fail = 0
        discarded = 0
        for idx, (in_path, out_base) in enumerate(self.tasks, 1):
            try:
                img = Image.open(in_path).convert('RGB')
                w, h = img.size
                self.log.emit(f"[{idx}/{len(self.tasks)}] {os.path.basename(in_path)} ({w}x{h})")
                variants, rejected = generate_variants(img, self.num_variants, self.config)
                for v_idx in rejected:
                    discarded += 1
                    self.log.emit(f"   variant {v_idx+1}: 重试 {MAX_GEN_RETRIES} 次,哈希差异仍小于 {HASH_THRESHOLD},已剔除该变体")
                if not variants:
                    self.log.emit("  !! 该图所有变体均被剔除,无输出")
                    self.log.emit("     建议: 增大变换强度,或启用更多结构级变换(加边框/裁剪/旋转/镜像)")
                    self.progress.emit(done, total, "")
                    continue
                for v, (result, dists) in enumerate(variants):
                    if self.verify and dists:
                        md = min(dists)
                        detail = "、".join(
                            f"vs{'原图' if i == 0 else '变体' + str(i)}={d}"
                            for i, d in enumerate(dists))
                        if md >= HASH_THRESHOLD:
                            self.log.emit(f"   variant {v+1}: 最小哈希差={md} [{detail}] [OK]")
                        else:
                            self.log.emit(f"   variant {v+1}: 最小哈希差={md} [{detail}] [警告:差异不足]")
                            self.log.emit("     提示: 建议增大强度,或启用结构级变换(加边框/裁剪/旋转/镜像)")
                    out_path = self._unique_path(out_base, v)
                    result.save(out_path, quality=92)
                    done += 1
                    self.progress.emit(done, total, out_path)
                ok += 1
            except Exception as e:
                fail += 1
                self.log.emit(f"  !! 处理失败: {in_path} -> {e}")
            self.progress.emit(done, total, "")
        self.finished_all.emit(ok, fail, discarded)

    def _unique_path(self, out_base, v):
        if self.num_variants == 1:
            base = self._fit_name(out_base)
        else:
            base = self._fit_name(f"{out_base}_{v + 1}")
        path = os.path.join(self.output_dir, base + ".jpg")
        if not os.path.exists(path):
            return path
        n = 1
        while True:
            suffix = f"_{n}"
            b2 = self._fit_name_with_suffix(base, suffix)
            p2 = os.path.join(self.output_dir, b2 + ".jpg")
            if not os.path.exists(p2):
                return p2
            n += 1

    def _fit_name(self, base):
        """把文件名主体截断到 30 字符以内(含 .jpg 扩展名)"""
        limit = MAX_FILENAME_LEN - len(OUTPUT_EXT)
        if len(base) > limit:
            return base[:limit]
        return base

    def _fit_name_with_suffix(self, base, suffix):
        """截断 base 以容纳后缀,保证最终文件名 <= 30 字符"""
        limit = MAX_FILENAME_LEN - len(OUTPUT_EXT) - len(suffix)
        return base[:limit] + suffix


# ============================================================
# 主窗口
# ============================================================

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("阿里国际站主图去重工具 v3.1")
        self.setMinimumSize(900, 620)
        self.setAcceptDrops(True)
        self.image_paths = []
        self.worker = None
        self.settings = QSettings("MeikoPlastics", "ImageDedupTool")
        self.config = self._load_config()
        self._build_ui()
        self._update_transform_summary()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.setDropAction(Qt.CopyAction)
            event.accept()

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.setDropAction(Qt.CopyAction)
            event.accept()

    def dropEvent(self, event):
        paths = collect_dropped_paths(event)
        if paths:
            self.add_paths(paths)
            event.acceptProposedAction()

    # ---------- 配置持久化 ----------

    def _load_config(self):
        cfg = {k: dict(v) for k, v in DEFAULT_CONFIG.items()}
        self.settings.beginGroup('transforms')
        for key in cfg:
            for field, default in cfg[key].items():
                if isinstance(default, bool):
                    cfg[key][field] = self.settings.value(
                        f'{key}/{field}', default, type=bool)
                elif isinstance(default, int):
                    cfg[key][field] = self.settings.value(
                        f'{key}/{field}', default, type=int)
                else:
                    cfg[key][field] = self.settings.value(
                        f'{key}/{field}', default, type=str)
        self.settings.endGroup()
        return cfg

    def _save_config(self):
        self.settings.beginGroup('transforms')
        for key, item in self.config.items():
            for field, value in item.items():
                self.settings.setValue(f'{key}/{field}', value)
        self.settings.endGroup()

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        # 顶部说明
        tip = QLabel(
            "把产品主图直接拖进窗口任意位置(支持拖文件夹),或点击「添加图片」批量选择。"
            "工具会按右侧的变换设置生成与原图感知哈希不同的新图片,绕过平台重复检测。"
            "点「变换设置...」可逐项开关和调节每种变换的强度。")
        tip.setWordWrap(True)
        tip.setStyleSheet(
            "background: #EEEDFE; color: #3C3489; border-radius: 8px;"
            "padding: 10px 14px; font-size: 13px;")
        root.addWidget(tip)

        # 中部: 列表 + 设置
        mid = QHBoxLayout()
        mid.setSpacing(12)
        root.addLayout(mid, 1)

        # 左侧: 图片列表
        left = QVBoxLayout()
        left.setSpacing(8)
        self.list_widget = DropListWidget()
        self.list_widget.files_dropped.connect(self.add_paths)
        left.addWidget(self.list_widget)

        btn_row = QHBoxLayout()
        self.btn_add = QPushButton("添加图片")
        self.btn_add.clicked.connect(self.add_images_dialog)
        self.btn_remove = QPushButton("移除选中")
        self.btn_remove.clicked.connect(self.remove_selected)
        self.btn_clear = QPushButton("清空")
        self.btn_clear.clicked.connect(self.clear_list)
        for b in (self.btn_add, self.btn_remove, self.btn_clear):
            b.setMinimumHeight(30)
            btn_row.addWidget(b)
        left.addLayout(btn_row)
        mid.addLayout(left, 3)

        # 右侧: 设置面板
        right = QVBoxLayout()
        right.setSpacing(10)

        g_out = QGroupBox("输出设置")
        g_out.setStyleSheet("QGroupBox { font-weight: 500; }")
        v_out = QVBoxLayout(g_out)
        self.out_edit = QLineEdit()
        self.out_edit.setPlaceholderText("选择输出文件夹...")
        self.out_edit.setReadOnly(True)
        row_out = QHBoxLayout()
        row_out.addWidget(self.out_edit, 1)
        self.btn_browse = QPushButton("浏览...")
        self.btn_browse.clicked.connect(self.choose_output)
        row_out.addWidget(self.btn_browse)
        v_out.addLayout(row_out)
        right.addWidget(g_out)

        g_opt = QGroupBox("处理选项")
        g_opt.setStyleSheet("QGroupBox { font-weight: 500; }")
        v_opt = QVBoxLayout(g_opt)

        row_num = QHBoxLayout()
        row_num.addWidget(QLabel("每张生成变体数:"))
        self.spin_num = QSpinBox()
        self.spin_num.setRange(1, 10)
        self.spin_num.setValue(1)
        row_num.addWidget(self.spin_num)
        row_num.addStretch()
        v_opt.addLayout(row_num)

        row_tf = QHBoxLayout()
        self.btn_settings = QPushButton("变换设置...")
        self.btn_settings.setToolTip("逐项开关变换并调节强度")
        self.btn_settings.clicked.connect(self.open_transform_settings)
        row_tf.addWidget(self.btn_settings)
        self.lbl_transform_summary = QLabel("")
        self.lbl_transform_summary.setStyleSheet("color: #888780; font-size: 12px;")
        self.lbl_transform_summary.setWordWrap(True)
        row_tf.addWidget(self.lbl_transform_summary, 1)
        v_opt.addLayout(row_tf)

        self.chk_verify = QCheckBox("自动验证 pHash 距离(推荐)")
        self.chk_verify.setToolTip("处理后计算与原图的感知哈希距离,不达标自动重试")
        self.chk_verify.setChecked(True)
        v_opt.addWidget(self.chk_verify)

        right.addWidget(g_opt)

        self.btn_run = QPushButton("开始处理")
        self.btn_run.setMinimumHeight(44)
        self.btn_run.setStyleSheet(
            "QPushButton { background: #534AB7; color: white; border-radius: 8px;"
            " font-size: 15px; font-weight: 500; }"
            "QPushButton:hover { background: #3C3489; }"
            "QPushButton:disabled { background: #AFA9EC; }")
        self.btn_run.clicked.connect(self.start_processing)
        right.addWidget(self.btn_run)

        self.progress = QProgressBar()
        self.progress.setValue(0)
        right.addWidget(self.progress)

        self.btn_open_out = QPushButton("打开输出文件夹")
        self.btn_open_out.setEnabled(False)
        self.btn_open_out.clicked.connect(self.open_output_dir)
        right.addWidget(self.btn_open_out)

        right.addStretch()
        mid.addLayout(right, 2)

        # 底部: 日志
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumHeight(150)
        self.log_view.setPlaceholderText("处理日志会显示在这里...")
        root.addWidget(self.log_view)

        self.statusBar().showMessage("就绪")

    def open_transform_settings(self):
        dlg = TransformDialog(self.config, self)
        if dlg.exec() == QDialog.Accepted:
            self.config = dlg.get_config()
            self._save_config()
            self._update_transform_summary()
            self._log("变换设置已更新")

    def _update_transform_summary(self):
        enabled = [name for key, name, *_ in TRANSFORM_ROWS
                   if self.config[key]['enabled']]
        total = len(TRANSFORM_ROWS)
        self.lbl_transform_summary.setText(
            f"已启用 {len(enabled)}/{total} 项: {'、'.join(enabled) if enabled else '无'}")

    # ---------- 文件添加 ----------

    def add_paths(self, paths):
        added = 0
        for p in paths:
            ap = os.path.abspath(p)
            if ap not in self.image_paths:
                self.image_paths.append(ap)
                self._add_list_item(ap)
                added += 1
        if added:
            self.statusBar().showMessage(f"已添加 {added} 张图片,共 {len(self.image_paths)} 张")
            self._log(f"已添加 {added} 张图片(共 {len(self.image_paths)} 张)")

    def _add_list_item(self, path):
        item = QListWidgetItem()
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        reader.setScaledSize(QSize(120, 120))
        img = reader.read()
        if img and not img.isNull():
            pix = QPixmap.fromImage(img)
            item.setIcon(QIcon(pix))
        name = os.path.basename(path)
        item.setText(name[:20])
        item.setToolTip(path)
        item.setData(Qt.UserRole, path)
        self.list_widget.addItem(item)

    def add_images_dialog(self):
        files, _ = QFileDialog.getOpenFileNames(
            self, "选择图片", "", "图片文件 (*.jpg *.jpeg *.png *.webp *.bmp *.tiff)")
        if files:
            self.add_paths(files)

    def remove_selected(self):
        items = self.list_widget.selectedItems()
        for it in items:
            p = it.data(Qt.UserRole)
            if p in self.image_paths:
                self.image_paths.remove(p)
            self.list_widget.takeItem(self.list_widget.row(it))
        self.statusBar().showMessage(f"剩余 {len(self.image_paths)} 张")

    def clear_list(self):
        self.list_widget.clear()
        self.image_paths.clear()
        self.statusBar().showMessage("已清空")

    # ---------- 输出目录 ----------

    def choose_output(self):
        d = QFileDialog.getExistingDirectory(self, "选择输出文件夹")
        if d:
            self.out_edit.setText(os.path.abspath(d))

    def open_output_dir(self):
        d = self.out_edit.text()
        if d and os.path.isdir(d):
            QDesktopServices.openUrl(QUrl.fromLocalFile(d))

    # ---------- 处理 ----------

    def start_processing(self):
        if self.worker and self.worker.isRunning():
            return
        if not self.image_paths:
            QMessageBox.warning(self, "提示", "请先添加要处理的图片")
            return
        out_dir = self.out_edit.text().strip()
        if not out_dir:
            QMessageBox.warning(self, "提示", "请先选择输出文件夹")
            return
        os.makedirs(out_dir, exist_ok=True)

        num = self.spin_num.value()
        tasks = []
        for p in self.image_paths:
            base = os.path.splitext(os.path.basename(p))[0]
            tasks.append((p, base))

        self.btn_run.setEnabled(False)
        self.btn_add.setEnabled(False)
        self.btn_remove.setEnabled(False)
        self.btn_clear.setEnabled(False)
        self.progress.setValue(0)
        self.progress.setMaximum(num * len(tasks))
        enabled = [name for key, name, *_ in TRANSFORM_ROWS
                   if self.config[key]['enabled']]
        self._log(f"开始处理 {len(tasks)} 张图片 × {num} 个变体 → {out_dir}")
        self._log(f"启用变换: {'、'.join(enabled) if enabled else '无'}")
        self._log("=" * 46)

        self.worker = Worker(
            tasks, out_dir, num,
            self.config,
            self.chk_verify.isChecked())
        self.worker.progress.connect(self._on_progress)
        self.worker.log.connect(self._log)
        self.worker.finished_all.connect(self._on_finished)
        self.worker.start()

    def _on_progress(self, done, total, out_path):
        self.progress.setValue(done)
        self.progress.setFormat(f"{done}/{total}")
        if out_path:
            self._log(f"  已保存: {os.path.basename(out_path)}")

    def _on_finished(self, ok, fail, discarded):
        self.btn_run.setEnabled(True)
        self.btn_add.setEnabled(True)
        self.btn_remove.setEnabled(True)
        self.btn_clear.setEnabled(True)
        self.btn_open_out.setEnabled(True)
        self._log("=" * 46)
        msg = f"处理完成: 成功 {ok} 张,失败 {fail} 张"
        if discarded:
            msg += f",剔除不达标变体 {discarded} 个"
        self._log(msg)
        self.statusBar().showMessage(msg)
        if fail == 0 and discarded == 0:
            QMessageBox.information(self, "完成", f"全部处理完成!\n输出目录: {self.out_edit.text()}")
        elif discarded > 0 and fail == 0:
            QMessageBox.warning(self, "完成", f"处理完成,但有 {discarded} 个变体因重试 {MAX_GEN_RETRIES} 次仍未达到哈希差异阈值而被剔除(不输出)。\n建议增大变换强度或启用更多结构级变换。")

    def _log(self, msg):
        self.log_view.appendPlainText(msg)
        self.log_view.verticalScrollBar().setValue(
            self.log_view.verticalScrollBar().maximum())

    def closeEvent(self, event):
        if self.worker and self.worker.isRunning():
            self.worker.requestInterruption()
            self.worker.wait(3000)
        event.accept()


def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
