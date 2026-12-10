"""Build the app icons and the transparent header/PDF logo from assets/DOMONO_Logo.png.

The source is a small (220 px) RGB image: white "DOM/ONO" letters on a blue square. The letters
are separated from the background, upscaled 8x with smooth edges, and redrawn on a rounded tile
at each size, so the 256 px Windows icon stays sharp. Small icon sizes crop tighter, so the
letters stay as large as possible.

Run from the repo root: uv run --no-project --with pillow python scripts/make-icons.py
"""

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "assets" / "DOMONO_Logo.png"
FRONTEND = ROOT / "frontend"

SUPERSAMPLE = 8


def letters_mask() -> Image.Image:
    """Alpha mask of the white letters, upscaled with crisp edges, cropped to the letters."""
    src = Image.open(SOURCE).convert("RGB")
    bg = src.getpixel((0, 0))
    # Red channel goes from the background's value (blue) to 255 (white letters).
    red = src.getchannel("R").point(
        lambda v: max(0, min(255, round((v - bg[0]) * 255 / (255 - bg[0]))))
    )
    big = red.resize((src.width * SUPERSAMPLE, src.height * SUPERSAMPLE), Image.Resampling.BICUBIC)

    # Narrow smoothstep around 50 %: removes the blur of the upscale but keeps a soft edge.
    def sharpen(v: int) -> int:
        t = min(1.0, max(0.0, (v / 255 - 0.4) / 0.2))
        return round(255 * t * t * (3 - 2 * t))

    mask = big.point(sharpen)
    return mask.crop(mask.getbbox())


def tile(
    size: int,
    mask: Image.Image,
    color: tuple[int, int, int],
    *,
    margin: float,
    radius: float,
    letters: float,
) -> Image.Image:
    """A rounded square in the logo blue with the letters centered.

    margin: transparent border, radius: corner radius, letters: width of the letters;
    all as fractions of size.
    """
    ss = 4  # draw the tile larger, then downsample, for smooth corners
    big = size * ss
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    m = round(big * margin)
    ImageDraw.Draw(img).rounded_rectangle(
        (m, m, big - m - 1, big - m - 1), radius=round(big * radius), fill=(*color, 255)
    )
    w = round(big * letters)
    h = round(w * mask.height / mask.width)
    scaled = mask.resize((w, h), Image.Resampling.LANCZOS)
    white = Image.new("RGBA", (w, h), (255, 255, 255, 255))
    img.paste(white, ((big - w) // 2, (big - h) // 2), scaled)
    return img.resize((size, size), Image.Resampling.LANCZOS)


def transparent(mask: Image.Image, height: int | None = None) -> Image.Image:
    """The white letters alone on a transparent background, cropped to the letters."""
    if height is not None:
        mask = mask.resize(
            (round(height * mask.width / mask.height), height), Image.Resampling.LANCZOS
        )
    img = Image.new("RGBA", mask.size, (255, 255, 255, 0))
    img.putalpha(mask)
    return img


def main() -> None:
    mask = letters_mask()
    color = Image.open(SOURCE).convert("RGB").getpixel((0, 0))

    def app_icon(size: int) -> Image.Image:
        if size <= 32:  # tiny: almost no margin, letters as wide as possible
            return tile(size, mask, color, margin=0.0, radius=0.18, letters=0.86)
        return tile(size, mask, color, margin=0.04, radius=0.2, letters=0.66)

    icon512 = app_icon(512)
    icon512.save(FRONTEND / "build" / "icon.png")
    icon512.save(FRONTEND / "resources" / "icon.png")

    sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    frames = [app_icon(s) for s in sizes]
    frames[-1].save(
        FRONTEND / "build" / "icon.ico",
        sizes=[(s, s) for s in sizes],
        append_images=frames[:-1],
    )

    # Transparent logo: full resolution for other uses, and 3x of the 36 px header height.
    transparent(mask).save(ROOT / "assets" / "DOMONO_Logo_transparent.png")
    transparent(mask, 108).save(FRONTEND / "resources" / "logo.png")
    print(
        "wrote frontend/build/icon.{png,ico}, frontend/resources/{icon,logo}.png,"
        " assets/DOMONO_Logo_transparent.png"
    )


if __name__ == "__main__":
    main()
