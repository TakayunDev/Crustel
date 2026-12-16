"""Read file properties and embedded metadata without modifying the image."""

from datetime import datetime
from io import StringIO
from pathlib import Path
import re
from xml.etree import ElementTree as ET

from PIL import ExifTags, Image


_RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
_XMP_KEYS = {"xmp", "xml:com.adobe.xmp", "xmlpacket"}
WORLD_ID = re.compile(
    r"\bwrld_[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b", re.ASCII | re.IGNORECASE
)


def _text(value):
    if isinstance(value, bytes):
        if value.startswith(b"ASCII\0\0\0"):
            value = value[8:]
        elif value.startswith(b"UNICODE\0"):
            value = value[8:].decode("utf-16", errors="replace")
        if isinstance(value, bytes):
            value = value.decode("utf-8", errors="replace")
    text = str(value).replace("\x00", "").strip()
    return text if len(text) <= 32768 else text[:32768] + "…"


def _parse_xmp(packet):
    """Flatten RDF properties, preserving namespaces, list order and languages."""
    prefixes = {}
    parser = ET.iterparse(StringIO(packet), events=("start-ns", "end"))
    for event, value in parser:
        if event == "start-ns":
            prefix, uri = value
            if prefix:
                prefixes[uri] = prefix

    def label(tag):
        uri, _, name = tag.rpartition("}")
        prefix = prefixes.get(uri.lstrip("{"))
        return f"{prefix}:{name}" if prefix else name

    def visit(node, path):
        lang = node.get(_LANG)
        if lang:
            path += f" [{lang}]"
        for key, value in node.attrib.items():
            if key == _RDF + "resource":
                yield path, _text(value)
            elif key != _LANG and not key.startswith(_RDF):
                yield (path + " / " if path else "") + label(key), _text(value)
        if path and node.text and node.text.strip():
            yield path, _text(node.text)
        for i, child in enumerate(node, 1):
            if child.tag == _RDF + "li":
                item = path if child.get(_LANG) else f"{path} [{i}]"
            elif child.tag.startswith(_RDF):
                item = path
            else:
                item = (path + " / " if path else "") + label(child.tag)
            yield from visit(child, item)

    rdf = next(parser.root.iter(_RDF + "RDF"), parser.root)
    yield from visit(rdf, "")


def _xmp_fields(packets):
    seen = set()
    for raw in packets:
        if isinstance(raw, bytes):
            encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
            raw = raw.decode(encoding, errors="replace")
        packet = raw.strip("\ufeff\0 \r\n\t")
        if not packet or packet in seen:
            continue
        seen.add(packet)
        try:
            if "<!DOCTYPE" in packet:
                raise ValueError("Unexpected XMP document type")
            properties = list(_parse_xmp(packet))
        except (ET.ParseError, ValueError, RecursionError):
            properties = []
        if not properties:
            yield "XMP", _text(packet)
        for key, value in properties:
            yield f"XMP · {key}", value


def _exif_fields(image):
    exif = image.getexif()
    for fields, names in (
        (exif, ExifTags.TAGS),
        (exif.get_ifd(0x8769), ExifTags.TAGS),
        (exif.get_ifd(0x8825), ExifTags.GPSTAGS),
    ):
        for key, value in fields.items():
            name = names.get(key)
            if not name or name in {"ExifOffset", "GPSInfo", "MakerNote", "InteropOffset"}:
                continue
            if isinstance(value, bytes) and name not in {"UserComment", "ImageDescription", "XMLPacket"}:
                continue
            yield name, value if name == "XMLPacket" else _text(value)


def image_world_ids(path: Path) -> list[str]:
    """Keep the image menu usable even if the file is missing or unreadable."""
    try:
        _, _, fields = read_image_metadata(path, expanded=True)
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return []
    return list(dict.fromkeys(
        match.group().lower() for _, value in fields for match in WORLD_ID.finditer(value)
    ))


def read_image_metadata(path: Path, expanded: bool):
    stat = path.stat()
    size = stat.st_size
    if size >= 1024 ** 2:
        size_label = f"{size / 1024 ** 2:.2f} MiB"
    elif size >= 1024:
        size_label = f"{size / 1024:.1f} KiB"
    else:
        size_label = f"{size} B"
    modified = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
    with Image.open(path) as image:
        summary = f"{image.format}   ·   {image.width} × {image.height} px   ·   {image.mode}   ·   {size_label}"
        fields = []
        if expanded:
            # PNG text chunks can follow the pixel data.
            if image.format == "PNG":
                image.load()
            items = list(image.info.items())
            try:
                items.extend(_exif_fields(image))
            except (OSError, ValueError, TypeError, SyntaxError):
                # Malformed EXIF should not hide valid file or PNG properties.
                pass
            packets = []
            for key, value in items:
                if key in {"exif", "icc_profile", "transparency"}:
                    continue
                if key.lower() in _XMP_KEYS and isinstance(value, (str, bytes)):
                    packets.append(value)
                    continue
                if isinstance(value, bytes) and key != "comment":
                    continue
                if isinstance(value, (str, bytes, int, float, tuple)):
                    fields.append((key, _text(value)))
            fields.extend(_xmp_fields(packets))
    return summary, modified, fields
