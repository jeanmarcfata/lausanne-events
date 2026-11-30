"""Make the website's icons from the logo, leplan-logo-1080.png. Run it again after changing the logo.

    python icons.py

Writes into docs/:
  favicon.ico            16, 32 and 48 px (browser tab), from a tighter crop so the letters stay readable
  apple-touch-icon.png   180 px (iPhone home screen)
  icon-192.png, icon-512.png   Android home screen (listed in docs/site.webmanifest)
  og-image.png           1200x630: the picture in link previews (WhatsApp, Instagram DMs, iMessage, Slack...).
                         The logo in the middle, its background colour widened to the sides.
"""
from pathlib import Path

from PIL import Image

from eventsbot import config

LOGO = config.ROOT / "leplan-logo-1080.png"
SMALL_CROP = 0.68          # favicon: keep the middle 68% of the logo (the letters, less margin)
OG_SIZE = (1200, 630)      # the size link previews expect (1.91:1)


def make(logo=LOGO, out=None):
    """Write the icons into `out` (default docs/); returns the files written."""
    out = Path(out or config.SITE_DIR)
    out.mkdir(parents=True, exist_ok=True)
    with Image.open(logo) as im:
        im = im.convert("RGB")
    w, h = im.size
    side = min(w, h)
    im = im.crop(((w - side) // 2, (h - side) // 2, (w + side) // 2, (h + side) // 2))      # square
    bg = im.getpixel((2, 2))                     # the logo's background colour

    def sized(img, px):
        return img.resize((px, px), Image.Resampling.LANCZOS)

    cut = round(side * (1 - SMALL_CROP) / 2)
    small = sized(im.crop((cut, cut, side - cut, side - cut)), 256)
    files = []
    small.save(out / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)])
    files.append(out / "favicon.ico")
    for name, px in (("apple-touch-icon.png", 180), ("icon-192.png", 192), ("icon-512.png", 512)):
        sized(im, px).save(out / name, optimize=True)
        files.append(out / name)
    og = Image.new("RGB", OG_SIZE, bg)
    og.paste(sized(im, OG_SIZE[1]), ((OG_SIZE[0] - OG_SIZE[1]) // 2, 0))
    og.save(out / "og-image.png", optimize=True)
    files.append(out / "og-image.png")
    return files


def main():
    for f in make():
        print(f"{f.relative_to(config.ROOT)}  ({f.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
