"""Bake the letters of the gauge look (gauge_look.py) from the pinned DINish Medium; runtime needs only the bitmap pair."""
from pathlib import Path
import hashlib
import json

from PIL import Image, ImageDraw, ImageFont

DIRECTORY = Path(__file__).parent / 'fonts'
NAME, SOURCE = 'DINish-Letters', 'DINish-Medium.ttf'
GLYPHS = ''.join(map(chr, range(32, 127))) + '°·–—‘’•…'
# The cap height and the line of Inter's bitmaps, and a stroke that makes DINish Medium as heavy as a semi-bold
PIXELS, HEAVIER, BASE, BASELINE, ATLAS = 112, 1.5, 128, 102, 1024


def record(path: Path) -> dict:
  data = path.read_bytes()
  return {'file': path.name, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}


def main() -> None:
  font = ImageFont.truetype(str(DIRECTORY / SOURCE), PIXELS)
  atlas, x, y, row, lines = Image.new('LA', (ATLAS, ATLAS), (255, 0)), 6, 6, 0, []
  for char in GLYPHS:
    left, top, right, bottom = (round(edge) for edge in font.getbbox(char, anchor='ls', stroke_width=HEAVIER))
    width, height = max(1, right - left), max(1, bottom - top)
    if x + width + 6 > ATLAS:
      x, y, row = 6, y + row + 8, 0
    assert y + height + 6 <= ATLAS
    mask = Image.new('L', (width, height))
    ImageDraw.Draw(mask).text((-left, -top), char, font=font, anchor='ls', fill=255, stroke_width=HEAVIER)
    atlas.paste(Image.merge('LA', (Image.new('L', mask.size, 255), mask)), (x, y))
    lines.append(f'char id={ord(char)} x={x} y={y} width={width} height={height} xoffset={left} yoffset={BASELINE + top} ' +
                 f'xadvance={round(font.getlength(char) + HEAVIER)} page=0 chnl=15')
    x, row = x + width + 8, max(row, height)
  atlas.save(DIRECTORY / f'{NAME}.png')
  head = [f'info face="{NAME}" size=-{BASE} bold=0 italic=0 charset="" unicode=1 stretchH=100 smooth=1 aa=1 padding=0,0,0,0 spacing=0,0 outline=0',
          f'common lineHeight={BASE} base={BASE} scaleW={ATLAS} scaleH={ATLAS} pages=1 packed=0 alphaChnl=0 redChnl=4 greenChnl=4 blueChnl=4',
          f'page id=0 file="{NAME}.png"', f'chars count={len(lines)}']
  (DIRECTORY / f'{NAME}.fnt').write_text('\n'.join(head + lines) + '\n')
  manifest = {'format': 1, 'source': {**record(DIRECTORY / SOURCE), 'url': 'https://github.com/playbeing/dinish', 'notice': 'fonts/notices/DINish-OFL-1.1.txt'},
              'generation': {'font_pixels': PIXELS, 'heavier': HEAVIER, 'bitmap_base': BASE, 'baseline': BASELINE, 'atlas': [ATLAS, ATLAS]},
              'files': [record(DIRECTORY / f'{NAME}{end}') for end in ('.fnt', '.png')]}
  DIRECTORY.parents[1].joinpath('dinish-letters-font.json').write_text(json.dumps(manifest, indent=2) + '\n')


if __name__ == '__main__':
  main()
