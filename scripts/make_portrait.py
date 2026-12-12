import base64
import io
from pathlib import Path

import cv2
import numpy as np
from PIL import Image
from rembg import remove

ROOT_DIR = Path(__file__).resolve().parent.parent

RAMP = " .`:-=+*#%@"
COLS = 90
CHAR_W = 7.74
CHAR_H = 16.0
ROW_ASPECT = 0.48


def _map_to_ramp(grid, mask, ramp=RAMP):
    rows, cols = grid.shape
    ramp_len = len(ramp)
    lines = []
    for r in range(rows):
        chars = []
        for c in range(cols):
            if not mask[r, c]:
                chars.append(" ")
            else:
                val = int(np.clip(grid[r, c], 0, 255))
                idx = min(ramp_len - 1, max(0, int((val / 256.0) * ramp_len)))
                chars.append(ramp[idx])
        lines.append("".join(chars))
    return lines


def _escape_xml(text):
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _prepare_contrast(gray_img, cols, rows):
    resized = cv2.resize(gray_img, (cols, rows), interpolation=cv2.INTER_AREA)
    blur = cv2.GaussianBlur(resized, (0, 0), 1.2)
    sharp = cv2.addWeighted(resized, 1.35, blur, -0.35, 0)
    clahe = cv2.createCLAHE(clipLimit=1.9, tileGridSize=(8, 8))
    contrast = clahe.apply(sharp).astype(np.float32)

    sobelx = cv2.Sobel(resized, cv2.CV_64F, 1, 0, ksize=3)
    sobely = cv2.Sobel(resized, cv2.CV_64F, 0, 1, ksize=3)
    edges = np.clip(cv2.magnitude(sobelx, sobely), 0, 255).astype(np.float32)
    return contrast, edges


def generate_ascii_svg(image_path, font_path, output_svg):
    image_path = Path(image_path)
    font_path = Path(font_path)
    output_svg = Path(output_svg)

    if not image_path.is_file():
        raise FileNotFoundError(f"Cannot load image: {image_path}")
    if not font_path.is_file():
        raise FileNotFoundError(f"Cannot load font: {font_path}")

    # 1. Remove background cleanly so only the subject silhouette is drawn
    with open(image_path, "rb") as f:
        no_bg_bytes = remove(f.read())

    no_bg = Image.open(io.BytesIO(no_bg_bytes)).convert("RGBA")
    alpha = np.array(no_bg.split()[3])

    # Composite onto white for light mode and black for dark mode to prevent edge halos
    white_bg = Image.new("RGBA", no_bg.size, (255, 255, 255, 255))
    white_bg.paste(no_bg, mask=no_bg.split()[3])
    light_gray = np.array(white_bg.convert("L"))

    black_bg = Image.new("RGBA", no_bg.size, (0, 0, 0, 255))
    black_bg.paste(no_bg, mask=no_bg.split()[3])
    dark_gray = np.array(black_bg.convert("L"))

    # 2. Compute grid dimensions preserving monospace character aspect ratio
    h, w = light_gray.shape
    rows = int(COLS * (h / w) * ROW_ASPECT)
    alpha_r = cv2.resize(alpha, (COLS, rows), interpolation=cv2.INTER_AREA)
    subject_mask = alpha_r >= 40

    mask_u8 = subject_mask.astype(np.uint8) * 255
    eroded = cv2.erode(mask_u8, np.ones((3, 3), np.uint8), iterations=1)
    silhouette_edge = (mask_u8 > 0) & (eroded == 0)

    # 3. Light-mode shading: dark features map to dense characters
    light_contrast, light_edges = _prepare_contrast(light_gray, COLS, rows)
    light_tone = np.power((255.0 - light_contrast) / 255.0, 1.35) * 255.0
    light_tone = np.clip(light_tone + light_edges * 0.25, 0, 255)
    light_tone[silhouette_edge] = np.maximum(light_tone[silhouette_edge], 45.0)
    light_rows = _map_to_ramp(light_tone, subject_mask)

    # 4. Dark-mode shading: bright features map to dense characters
    dark_contrast, dark_edges = _prepare_contrast(dark_gray, COLS, rows)
    dark_tone = np.power(dark_contrast / 255.0, 0.95) * 255.0
    suit_start = int(rows * 0.56)
    dark_tone[suit_start:] = np.maximum(
        dark_tone[suit_start:], 32.0 + dark_edges[suit_start:] * 0.28
    )
    dark_tone[:suit_start] = np.maximum(dark_tone[:suit_start], 28.0)
    dark_tone[silhouette_edge] = np.maximum(dark_tone[silhouette_edge], 42.0)
    dark_rows = _map_to_ramp(dark_tone, subject_mask)

    # 5. Embed JetBrains Mono subset font
    with open(font_path, "rb") as f:
        font_b64 = base64.b64encode(f.read()).decode("ascii")

    svg_w = round(COLS * CHAR_W, 2)
    svg_h = round(rows * CHAR_H, 2)
    clip_w = round(svg_w + 8, 2)

    # 6. Build SVG with preserved whitespace, disabled ligatures, and SMIL reveal
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" xml:space="preserve" viewBox="0 0 {svg_w} {svg_h}" width="{svg_w}" height="{svg_h}">',
        "  <defs>",
        "    <style>",
        "      @font-face {",
        '        font-family: "JetBrainsMonoSubset";',
        f"        src: url(data:font/woff2;base64,{font_b64}) format('woff2');",
        "      }",
        "      text {",
        '        font-family: "JetBrainsMonoSubset", monospace;',
        "        font-size: 12.9px;",
        "        white-space: pre;",
        "        font-variant-ligatures: none;",
        '        font-feature-settings: "liga" 0, "calt" 0;',
        "      }",
        "      .light-art { display: inline; fill: #24292f; }",
        "      .dark-art { display: none; fill: #f0f6fc; }",
        "      @media (prefers-color-scheme: dark) {",
        "        .light-art { display: none; }",
        "        .dark-art { display: inline; }",
        "      }",
        "    </style>",
    ]

    for i in range(rows):
        start_t = f"{i * 0.06:.2f}s"
        y_top = round(i * CHAR_H - 1, 2)
        rect_h = round(CHAR_H + 2, 2)
        svg.append(f'    <clipPath id="c_{i}">')
        svg.append(
            f'      <rect x="0" y="{y_top}" width="0" height="{rect_h}">'
        )
        svg.append(
            f'        <animate attributeName="width" from="0" to="{clip_w}" dur="0.28s" begin="{start_t}" fill="freeze" />'
        )
        svg.append("      </rect>")
        svg.append("    </clipPath>")

    svg.append("  </defs>")

    for cls, art_rows in (("light-art", light_rows), ("dark-art", dark_rows)):
        svg.append(f'  <g class="{cls}">')
        for i, row in enumerate(art_rows):
            y = round((i + 1) * CHAR_H - 3, 2)
            svg.append(
                f'    <text x="0" y="{y}" xml:space="preserve" clip-path="url(#c_{i})">{_escape_xml(row)}</text>'
            )
        svg.append("  </g>")

    svg.append("</svg>")

    with open(output_svg, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(svg) + "\n")


if __name__ == "__main__":
    generate_ascii_svg(
        ROOT_DIR / "photo.jpg",
        ROOT_DIR / "ramp.woff2",
        ROOT_DIR / "ascii.svg",
    )
    print("Generated ascii.svg successfully!")
