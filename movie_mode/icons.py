"""Shared icon rendering and asset path resolution (dev + PyInstaller frozen)."""

import sys
from pathlib import Path
from PIL import Image, ImageDraw


def get_asset_path(filename: str) -> Path:
    """Resolve a bundled asset inside movie_mode/assets in source or PyInstaller builds."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidate = Path(meipass) / "movie_mode" / "assets" / filename
        if candidate.exists():
            return candidate
    return Path(__file__).resolve().parent / "assets" / filename


def render_brand_icon(active: bool = True, size: int = 256) -> Image.Image:
    """Render a crisp K617 Movie Mode icon image at any square pixel size."""
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(canvas)
    s = size / 256.0

    # Ambient screen glow ring behind keyboard chassis
    if active:
        d.rounded_rectangle(
            [int(10 * s), int(34 * s), int(246 * s), int(222 * s)],
            radius=int(40 * s),
            fill=(14, 30, 48, 255),
            outline=(56, 189, 248, 255),
            width=max(2, int(8 * s)),
        )
        bg = (19, 26, 38, 255)
        border = (56, 189, 248, 255)
    else:
        d.rounded_rectangle(
            [int(10 * s), int(34 * s), int(246 * s), int(222 * s)],
            radius=int(40 * s),
            fill=(24, 28, 36, 255),
            outline=(100, 116, 139, 255),
            width=max(2, int(8 * s)),
        )
        bg = (30, 34, 42, 255)
        border = (148, 163, 184, 255)

    # Compact 60% keyboard deck
    d.rounded_rectangle(
        [int(24 * s), int(48 * s), int(232 * s), int(208 * s)],
        radius=int(28 * s),
        fill=bg,
        outline=border,
        width=max(1, int(4 * s)),
    )

    palette = (
        [
            (56, 189, 248, 255),
            (16, 185, 129, 255),
            (245, 158, 11, 255),
            (244, 63, 94, 255),
            (168, 85, 247, 255),
        ]
        if active
        else [(100, 116, 139, 255)] * 5
    )

    # Top 3 rows of glowing keycaps
    for row in range(3):
        y0 = int((70 + row * 34) * s)
        y1 = int(y0 + 24 * s)
        for col in range(5):
            x0 = int((42 + col * 36) * s)
            x1 = int(x0 + 28 * s)
            d.rounded_rectangle(
                [x0, y0, x1, y1],
                radius=max(1, int(6 * s)),
                fill=palette[(col + row) % len(palette)] if active else palette[0],
            )

    # Bottom row + spacebar
    y0 = int(172 * s)
    y1 = int(192 * s)
    d.rounded_rectangle([int(42 * s), y0, int(68 * s), y1], radius=max(1, int(5 * s)), fill=palette[0])
    d.rounded_rectangle([int(76 * s), y0, int(180 * s), y1], radius=max(1, int(5 * s)), fill=palette[1])
    d.rounded_rectangle([int(188 * s), y0, int(214 * s), y1], radius=max(1, int(5 * s)), fill=palette[3])

    return canvas


def ensure_assets() -> Path:
    """Generate app.ico, tray_active.png, and tray_idle.png inside movie_mode/assets."""
    assets_dir = Path(__file__).resolve().parent / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)

    icon_master = render_brand_icon(active=True, size=256)
    ico_path = assets_dir / "app.ico"
    icon_master.save(
        ico_path,
        format="ICO",
        sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)],
    )
    render_brand_icon(active=True, size=64).save(assets_dir / "tray_active.png", format="PNG")
    render_brand_icon(active=False, size=64).save(assets_dir / "tray_idle.png", format="PNG")
    return ico_path


if __name__ == "__main__":
    print(ensure_assets())