from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from PIL import Image, PngImagePlugin

from image_metadata import WORLD_ID, image_world_ids, read_image_metadata


XMP = """<?xpacket begin="\ufeff"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/">
  <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
    <rdf:Description rdf:about="" xmlns:dc="http://purl.org/dc/elements/1.1/"
        xmlns:vrc="urn:test:vrc" vrc:AuthorID="123">
      <vrc:WorldDisplayName>朝 &amp; 夜</vrc:WorldDisplayName>
      <dc:title><rdf:Alt>
        <rdf:li xml:lang="ja">写真</rdf:li>
        <rdf:li xml:lang="en">Photo</rdf:li>
      </rdf:Alt></dc:title>
      <dc:subject><rdf:Bag><rdf:li>sky</rdf:li><rdf:li>sea</rdf:li></rdf:Bag></dc:subject>
      <dc:source rdf:resource="urn:test:source"/>
    </rdf:Description>
  </rdf:RDF>
</x:xmpmeta><?xpacket end="w"?>"""


class ImageMetadataTests(TestCase):
    def test_world_ids_in_metadata(self):
        world = "wrld_4432ea9b-729c-46e3-8eaf-846aa0a37fdd"
        self.assertEqual(WORLD_ID.findall(f"{world}:12345 / {world}"), [world, world])
        for invalid in (world[:-1], world + "a", "x" + world, world.replace("wrld_", "usr_")):
            self.assertIsNone(WORLD_ID.search(invalid))

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.image = Image.new("RGB", (80, 60))

    def test_png_text_is_loaded_only_on_expansion(self):
        path = self.folder / "画像.png"
        info = PngImagePlugin.PngInfo()
        info.add_itxt("Description", "撮影メモ")
        self.image.save(path, pnginfo=info)
        before = path.read_bytes()
        summary, modified, fields = read_image_metadata(path, False)
        self.assertIn("PNG   ·   80 × 60 px", summary)
        self.assertTrue(modified)
        self.assertEqual(fields, [])
        self.assertIn(("Description", "撮影メモ"), read_image_metadata(path, True)[2])
        self.assertEqual(path.read_bytes(), before)

    def test_world_menu_ids_are_unique_and_image_specific(self):
        path = self.folder / "world.png"
        self.assertEqual(image_world_ids(path), [])
        self.image.save(path)
        self.assertEqual(image_world_ids(path), [])
        world = "wrld_4432ea9b-729c-46e3-8eaf-846aa0a37fdd"
        other = world[:-1] + "a"
        info = PngImagePlugin.PngInfo()
        info.add_itxt("XML:com.adobe.xmp", XMP.replace(
            'vrc:AuthorID="123"', f'vrc:WorldID="{world}"'
        ))
        info.add_text("Comment", f"{world}:12345 {other}")
        self.image.save(path, pnginfo=info)
        self.assertEqual(image_world_ids(path), [world, other])

    def test_exif_camera_and_capture_date(self):
        exif = Image.Exif()
        exif[0x0110] = "Test camera"
        exif[0x8769] = {0x9003: "2026:12:10 11:22:33"}
        for suffix in ("jpg", "webp"):
            with self.subTest(suffix=suffix):
                path = self.folder / f"test.{suffix}"
                self.image.save(path, exif=exif.tobytes())
                fields = dict(read_image_metadata(path, True)[2])
                self.assertEqual(fields["Model"], "Test camera")
                self.assertEqual(fields["DateTimeOriginal"], "2026:12:10 11:22:33")

    def test_empty_and_missing(self):
        path = self.folder / "empty.png"
        with self.assertRaises(FileNotFoundError):
            read_image_metadata(path, True)
        self.image.save(path)
        self.assertEqual(read_image_metadata(path, True)[2], [])

    def test_xmp_is_parsed_once_across_image_formats(self):
        for suffix in ("png", "jpg", "webp"):
            with self.subTest(suffix=suffix):
                path = self.folder / f"test.{suffix}"
                if suffix == "png":
                    info = PngImagePlugin.PngInfo()
                    info.add_itxt("XML:com.adobe.xmp", XMP)
                    self.image.save(path, pnginfo=info)
                else:
                    self.image.save(path, xmp=XMP.encode())
                fields = read_image_metadata(path, True)[2]
                self.assertEqual(fields.count(("XMP · vrc:WorldDisplayName", "朝 & 夜")), 1)
                self.assertIn(("XMP · vrc:AuthorID", "123"), fields)
                self.assertIn(("XMP · dc:title [ja]", "写真"), fields)
                self.assertIn(("XMP · dc:title [en]", "Photo"), fields)
                self.assertIn(("XMP · dc:subject [2]", "sea"), fields)
                self.assertIn(("XMP · dc:source", "urn:test:source"), fields)
                self.assertFalse(any("<rdf:" in value for _, value in fields))

    def test_broken_xmp_keeps_other_fields_and_original_text(self):
        path = self.folder / "broken.png"
        info = PngImagePlugin.PngInfo()
        info.add_itxt("XML:com.adobe.xmp", "<broken>")
        info.add_text("Comment", "ok")
        self.image.save(path, pnginfo=info)
        fields = read_image_metadata(path, True)[2]
        self.assertIn(("Comment", "ok"), fields)
        self.assertEqual(fields.count(("XMP", "<broken>")), 1)
