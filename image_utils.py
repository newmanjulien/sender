import io

from PIL import Image

import config


def _encode_png(img):
    """Quantize to a 256-color palette and encode as an optimized PNG."""
    quantized = img.quantize(colors=256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    buffer = io.BytesIO()
    quantized.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def _to_rgb(img):
    """Flatten transparency onto white and convert to RGB."""
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.split()[-1])
        return background
    return img.convert("RGB")


def _resize_to_width(img, width):
    if img.width <= width:
        return img
    height = round(img.height * width / img.width)
    return img.resize((width, height), Image.Resampling.LANCZOS)


def optimize_image(path):
    """Return (png_bytes, width_px, height_px) for an email-ready version of `path`.

    The original file is never modified. The optimized copy is cached in
    config.OPTIMIZED_IMAGES_DIR and reused while it's newer than the source.
    """
    cache_path = config.OPTIMIZED_IMAGES_DIR / f"{path.name}.png"
    if cache_path.exists() and cache_path.stat().st_mtime >= path.stat().st_mtime:
        data = cache_path.read_bytes()
        with Image.open(io.BytesIO(data)) as cached:
            return data, cached.width, cached.height

    with Image.open(path) as source:
        base = _to_rgb(source)

    width = min(base.width, config.IMAGE_MAX_WIDTH_PX)
    while True:
        resized = _resize_to_width(base, width)
        data = _encode_png(resized)
        if len(data) <= config.IMAGE_MAX_BYTES:
            break
        next_width = int(width * 0.85)
        if next_width < config.IMAGE_MIN_WIDTH_PX or next_width >= width:
            print(
                f"Warning: {path.name} is {len(data) // 1000} KB after compression "
                f"(target {config.IMAGE_MAX_BYTES // 1000} KB); sending anyway"
            )
            break
        width = next_width

    config.OPTIMIZED_IMAGES_DIR.mkdir(parents=True, exist_ok=True)
    cache_path.write_bytes(data)
    return data, resized.width, resized.height
