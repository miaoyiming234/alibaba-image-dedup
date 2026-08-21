"""
阿里国际站主图去重工具 v1.1
Alibaba International Station Main Image Deduplication Tool v1.1

阿里国际站用感知哈希(pHash/dHash)或深度学习特征检测主图重复。
单靠改1个像素无效——缩放到32x32时,1像素变化被625个像素平均稀释。
本工具组合多种变换,让Hamming距离>12,绕过重复检测。
v1.1新增: 自动验证pHash距离,不达标自动重试。

用法 Usage:
  python image_dedup.py input.jpg              # 单张 -> output_dedup.jpg
  python image_dedup.py input.jpg -n 5         # 生成5个不同变体
  python image_dedup.py input1.jpg input2.jpg  # 批量处理多张
  python image_dedup.py input.jpg -o result.jpg  # 指定输出路径
  python image_dedup.py input.jpg --aggressive  # 激进模式(更大改动+水印)
  python image_dedup.py input.jpg --verify     # 处理后验证pHash距离

依赖 Dependencies:
  pip install Pillow imagehash
"""

import argparse
import io
import os
import sys
import random

try:
    from PIL import Image, ImageEnhance, ImageOps, ImageDraw, ImageFont
except ImportError:
    print("缺少 Pillow 库,请先安装: pip install Pillow")
    print("Missing Pillow. Install with: pip install Pillow")
    sys.exit(1)


# ============================================================
# 核心变换函数
# ============================================================

def apply_border(img, seed_gen):
    border = seed_gen.randint(15, 50)
    r = seed_gen.randint(220, 255)
    g = seed_gen.randint(220, 255)
    b = seed_gen.randint(220, 255)
    return ImageOps.expand(img, border=border, fill=(r, g, b))


def apply_crop(img, seed_gen):
    w, h = img.size
    pct = seed_gen.uniform(0.04, 0.10)
    left = int(w * pct)
    top = int(h * pct)
    right = int(w * (1 - pct))
    bottom = int(h * (1 - pct))
    return img.crop((left, top, right, bottom))


def apply_brightness(img, seed_gen):
    factor = seed_gen.uniform(0.70, 1.30)
    return ImageEnhance.Brightness(img).enhance(factor)


def apply_contrast(img, seed_gen):
    factor = seed_gen.uniform(0.75, 1.25)
    return ImageEnhance.Contrast(img).enhance(factor)


def apply_color_shift(img, seed_gen):
    factor = seed_gen.uniform(0.85, 1.15)
    return ImageEnhance.Color(img).enhance(factor)


def apply_rotation(img, seed_gen):
    angle = seed_gen.uniform(-2.5, 2.5)
    bg = ImageOps.expand(img, border=2, fill=(255, 255, 255))
    bg = bg.rotate(angle, expand=False, fillcolor=(255, 255, 255))
    w, h = bg.size
    return bg.crop((2, 2, w - 2, h - 2))


def apply_mirror(img, seed_gen):
    if seed_gen.random() < 0.35:
        return ImageOps.mirror(img)
    return img


def apply_sharpness(img, seed_gen):
    factor = seed_gen.uniform(0.88, 1.12)
    return ImageEnhance.Sharpness(img).enhance(factor)


def apply_jpeg_noise(img, seed_gen):
    buf = io.BytesIO()
    quality = seed_gen.randint(72, 92)
    img.save(buf, format='JPEG', quality=quality)
    buf.seek(0)
    return Image.open(buf).convert('RGB')


def apply_watermark_text(img, seed_gen):
    draw = ImageDraw.Draw(img)
    w, h = img.size
    texts = ["", "SKU", "NEW", "HOT", "TOP", "SALE", "BEST"]
    text = seed_gen.choice(texts)
    if text:
        x = seed_gen.randint(w // 4, w * 3 // 4)
        y = seed_gen.randint(h // 4, h * 3 // 4)
        try:
            font = ImageFont.truetype("arial.ttf", seed_gen.randint(16, 28))
        except Exception:
            font = ImageFont.load_default()
        opacity = seed_gen.randint(25, 75)
        color = (opacity, opacity, opacity)
        draw.text((x, y), text, fill=color, font=font)
    return img


# ============================================================
# 变换策略
# ============================================================

STANDARD_TRANSFORMS = [
    apply_border,
    apply_crop,
    apply_brightness,
    apply_contrast,
    apply_color_shift,
    apply_rotation,
    apply_mirror,
    apply_sharpness,
    apply_jpeg_noise,
]

AGGRESSIVE_TRANSFORMS = STANDARD_TRANSFORMS + [apply_watermark_text]


def transform_image(img, seed=None, aggressive=False):
    seed_gen = random.Random(seed) if seed is not None else random.Random()
    transforms = AGGRESSIVE_TRANSFORMS if aggressive else STANDARD_TRANSFORMS
    result = img.copy()
    for fn in transforms:
        try:
            result = fn(result, seed_gen)
        except Exception as e:
            print(f"  ! {fn.__name__} skipped: {e}")
    target_size = (800, 800)
    result = result.resize(target_size, Image.LANCZOS)
    return result


# ============================================================
# pHash 验证
# ============================================================

def compute_phash(img):
    try:
        import imagehash
        return imagehash.phash(img)
    except ImportError:
        return None


def verify_distance(original_img, variant_img, threshold=12):
    orig_hash = compute_phash(original_img)
    var_hash = compute_phash(variant_img)
    if orig_hash is None or var_hash is None:
        return None
    return orig_hash - var_hash


def transform_with_verify(img, seed=None, aggressive=False, max_retries=5, threshold=12):
    """变换 + 验证: 如果pHash距离不够,自动重试"""
    for attempt in range(max_retries):
        s = (seed + attempt * 1000) if seed is not None else None
        result = transform_image(img, seed=s, aggressive=aggressive)
        dist = verify_distance(img, result, threshold)
        if dist is None:
            return result, None
        if dist >= threshold:
            return result, dist
    return result, dist


# ============================================================
# 命令行入口
# ============================================================

def process_single(input_path, output_path, num_variants=1, aggressive=False, verify=False):
    img = Image.open(input_path).convert('RGB')
    w, h = img.size
    print(f"  input: {input_path} ({w}x{h})")

    if num_variants == 1:
        if verify:
            result, dist = transform_with_verify(img, aggressive=aggressive)
            if dist is not None:
                status = "PASS" if dist >= 12 else "WARN"
                print(f"  pHash Hamming: {dist} [{status}]")
            result.save(output_path, quality=92)
        else:
            result = transform_image(img, aggressive=aggressive)
            result.save(output_path, quality=92)
        print(f"  output: {output_path}")
    else:
        base, ext = os.path.splitext(output_path)
        for i in range(num_variants):
            if verify:
                result, dist = transform_with_verify(img, seed=i + 1, aggressive=aggressive)
                if dist is not None:
                    status = "PASS" if dist >= 12 else "WARN"
                    print(f"  variant {i+1} pHash Hamming: {dist} [{status}]")
            else:
                result = transform_image(img, seed=i + 1, aggressive=aggressive)
            out = f"{base}_{i + 1}{ext}"
            result.save(out, quality=92)
            print(f"  output: {out}")


def main():
    parser = argparse.ArgumentParser(
        description="Alibaba Image Dedup Tool v1.1 / aliyun guojizhan zhantu quchong gongju v1.1"
    )
    parser.add_argument("inputs", nargs="+", help="input image path(s)")
    parser.add_argument("-o", "--output", default=None, help="output path (single image)")
    parser.add_argument("-n", "--num", type=int, default=1, help="number of variants")
    parser.add_argument("--aggressive", action="store_true", help="aggressive mode (watermark + stronger)")
    parser.add_argument("--verify", action="store_true", help="verify pHash distance after transform")
    args = parser.parse_args()

    print("=" * 50)
    print("  Alibaba Image Dedup Tool v1.1")
    print("  aliyun guojizhan zhantu quchong v1.1")
    print("=" * 50)

    for input_path in args.inputs:
        if not os.path.exists(input_path):
            print(f"  !! file not found: {input_path}")
            continue
        if args.output and len(args.inputs) == 1:
            out_path = args.output
        else:
            base, ext = os.path.splitext(input_path)
            out_path = f"{base}_dedup{ext}"
        print(f"\nprocessing: {input_path}")
        process_single(input_path, out_path, args.num, args.aggressive, args.verify)

    print(f"\ndone! {len(args.inputs)} image(s) processed")


if __name__ == "__main__":
    main()
