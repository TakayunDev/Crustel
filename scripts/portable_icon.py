# SPDX-FileCopyrightText: 2026 Crustel contributors
# SPDX-License-Identifier: Apache-2.0

"""Render pixel-art icon variants directly at Windows icon sizes."""
from io import BytesIO
from struct import pack

from PIL import Image

PIXELS = (
    "................",
    "................",
    ".......ww.......",
    "......wyyw......",
    ".....wyyyyw.....",
    "....kyyyyyyk....",
    "...kywyogggyk...",
    "..kyoooogggrrk..",
    "..kyoooogggrrk..",
    "..kyoooggrrrrpk.",
    "..kyooggrrrrppk.",
    "...koggrrrrppk..",
    "....kgrrrrppk...",
    ".....krrrpp.....",
    "......kppk......",
    ".......kk.......",
)
PALETTE = dict(k="#402337", w="#fff6cf", y="#ffdf75", o="#ffb329",
               g="#ff861c", r="#ed5127", p="#c52b52")


DEVELOPMENT_PALETTE = dict(k="#103b32", w="#edfff3", y="#a7fa88", o="#53e86f",
                           g="#23c961", r="#0da155", p="#087457")


def build_icon(path, palette=PALETTE):
    sizes = (16, 24, 32, 48, 64, 128, 256)
    header = pack("<HHH", 0, 1, len(sizes))
    data = bytearray()
    for size in sizes:
        icon = Image.new("RGBA", (size, size))
        for y in range(size):
            for x in range(size):
                key = PIXELS[y * 16 // size][x * 16 // size]
                if key in PALETTE:
                    icon.putpixel((x, y), (*bytes.fromhex(palette[key][1:]), 255))
        buf = BytesIO()
        icon.save(buf, "PNG")
        offset = 6 + 16 * len(sizes) + len(data)
        header += pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, buf.tell(), offset)
        data.extend(buf.getvalue())
    path.write_bytes(header + data)
