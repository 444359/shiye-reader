"""Generate legacy launcher PNGs from the same book design as the vector."""

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent / "app" / "src" / "main" / "res"
SIZES = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}
ACCENT = (169, 78, 57, 255)
CREAM = (251, 243, 228, 255)
CREAM_DARK = (243, 227, 200, 255)
SPINE = (216, 190, 157, 255)
INK_LINE = (169, 78, 57, 255)
MUTED_LINE = (185, 161, 131, 255)


def render(size: int) -> Image.Image:
    scale = 4
    s = size * scale
    image = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((0, 0, s - 1, s - 1), radius=int(s * 0.22), fill=ACCENT)

    def p(x: float, y: float) -> tuple[int, int]:
        return int(x * s), int(y * s)

    draw.polygon(
        [p(0.27, 0.30), p(0.47, 0.36), p(0.47, 0.75), p(0.27, 0.69)],
        fill=CREAM,
    )
    draw.polygon(
        [p(0.53, 0.36), p(0.73, 0.30), p(0.73, 0.69), p(0.53, 0.75)],
        fill=CREAM_DARK,
    )
    draw.line([p(0.50, 0.35), p(0.50, 0.76)], fill=SPINE, width=max(2, int(s * 0.012)))

    line_width = max(2, int(s * 0.018))
    for y in (0.44, 0.51, 0.58):
        draw.line([p(0.31, y), p(0.44, y + 0.006)], fill=INK_LINE, width=line_width)
    for y in (0.44, 0.51, 0.58):
        draw.line([p(0.56, y + 0.006), p(0.69, y)], fill=MUTED_LINE, width=line_width)

    return image.resize((size, size), Image.LANCZOS)


def main() -> None:
    for density, size in SIZES.items():
        target = ROOT / f"mipmap-{density}"
        target.mkdir(parents=True, exist_ok=True)
        icon = render(size)
        icon.save(target / "ic_launcher.png")
        icon.save(target / "ic_launcher_round.png")
        print(density, size)


if __name__ == "__main__":
    main()
