"""Unit tests for FCPDocument, DTD normalization, validation, selectors, and undo/redo."""

from __future__ import annotations

from pathlib import Path
import re
import tempfile
import unittest
import xml.etree.ElementTree as ET

from fcp_cli.core.document import FCPDocument
from fcp_cli.core.dtd import normalize_tree, validate_all
from fcp_cli.core.selectors import collect_clips, resolve_one, resolve_selector
from fcp_cli.ops.timeline_ops import add_clip, overlay_clip
from helpers import fake_probe


class TestDocumentAndDTD(unittest.TestCase):
    def test_create_save_validates_dtd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "project.fcpxml"
            doc = FCPDocument.create(
                out,
                project_name="Unit Test Project",
                event_name="unit-tests",
                format_preset="1080p",
                fps=60,
            )
            res = doc.save(validate=True)
            self.assertIsNotNone(res)
            self.assertTrue(res.valid, res.to_dict())
            self.assertTrue(out.is_file())

    def test_normalize_tree_fixes_child_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "ordered.fcpxml"
            doc = FCPDocument.create(out, project_name="Order Test", fps=30)
            asset = ET.SubElement(
                doc.resources,
                "asset",
                {"id": "r2", "name": "clip", "start": "0s", "duration": "5s", "hasVideo": "1", "format": "r1"},
            )
            ET.SubElement(asset, "metadata")
            ET.SubElement(asset, "media-rep", {"kind": "original-media", "src": "file:///tmp/fake.mov"})
            clip = ET.SubElement(
                doc.spine,
                "asset-clip",
                {"ref": "r2", "name": "ClipA", "offset": "0s", "start": "0s", "duration": "5s"},
            )
            # Intentionally insert out of DTD order
            ET.SubElement(clip, "metadata")
            ET.SubElement(clip, "marker", {"start": "1s", "value": "M1"})
            ET.SubElement(clip, "adjust-volume", {"amount": "-3dB"})
            ET.SubElement(clip, "adjust-transform", {"scale": "1.1 1.1"})
            ET.SubElement(clip, "note").text = "hello"
            doc.recalculate_spine()

            normalize_tree(doc.root)
            tags = [c.tag for c in clip]
            self.assertEqual(tags, ["note", "adjust-transform", "adjust-volume", "marker", "metadata"])
            self.assertEqual([c.tag for c in asset], ["media-rep", "metadata"])

            res = doc.save(validate=True)
            self.assertTrue(res.valid, res.to_dict())

    def test_semantic_catches_invalid_adjust_volume_child(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "bad_vol.fcpxml"
            doc = FCPDocument.create(out, project_name="Bad Vol")
            asset = ET.SubElement(
                doc.resources,
                "asset",
                {"id": "r2", "name": "a", "start": "0s", "duration": "5s", "hasAudio": "1"},
            )
            ET.SubElement(asset, "media-rep", {"kind": "original-media", "src": "file:///tmp/a.wav"})
            clip = ET.SubElement(
                doc.spine,
                "asset-clip",
                {"ref": "r2", "name": "A", "offset": "0s", "duration": "5s"},
            )
            av = ET.SubElement(clip, "adjust-volume", {"amount": "0dB"})
            ET.SubElement(av, "fadeIn", {"duration": "1s"})
            doc.save(validate=False)
            res = validate_all(out, root=doc.root, check_media_exists=False)
            self.assertFalse(res.valid)
            codes = {i.code for i in res.errors}
            self.assertIn("invalid_adjust_volume_child", codes)

    def test_selectors_and_undo_redo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "sel.fcpxml"
            doc = FCPDocument.create(out, project_name="Sel", fps=30)
            asset = ET.SubElement(
                doc.resources,
                "asset",
                {"id": "r2", "name": "clip", "start": "0s", "duration": "20s", "hasVideo": "1", "format": "r1"},
            )
            ET.SubElement(asset, "media-rep", {"kind": "original-media", "src": "file:///tmp/fake.mov"})
            for i, name in enumerate(["Intro", "Body", "Outro"]):
                c = ET.SubElement(
                    doc.spine,
                    "asset-clip",
                    {"ref": "r2", "name": name, "offset": "0s", "start": f"{i*2}s", "duration": "4s"},
                )
                doc.tag_clip_id(c)
            doc.recalculate_spine()
            doc.save()

            self.assertEqual(resolve_one(doc.sequence, "@0").name, "Intro")
            self.assertEqual(resolve_one(doc.sequence, "@-1").name, "Outro")
            self.assertEqual(resolve_one(doc.sequence, "id:c_002").name, "Body")
            self.assertEqual(resolve_one(doc.sequence, "name:out").name, "Outro")
            self.assertEqual(resolve_one(doc.sequence, "at:5s").name, "Body")
            self.assertEqual([c.name for c in resolve_selector(doc.sequence, "even")], ["Intro", "Outro"])
            self.assertEqual([c.name for c in resolve_selector(doc.sequence, "odd")], ["Body"])
            self.assertEqual([c.name for c in resolve_selector(doc.sequence, "range:0..1")], ["Intro", "Body"])

            # Mutate & undo/redo
            resolve_one(doc.sequence, "@0").element.attrib["name"] = "Hook"
            doc.save()
            self.assertEqual(resolve_one(FCPDocument.load(out).sequence, "@0").name, "Hook")
            FCPDocument.undo(out)
            self.assertEqual(resolve_one(FCPDocument.load(out).sequence, "@0").name, "Intro")
            FCPDocument.redo(out)
            self.assertEqual(resolve_one(FCPDocument.load(out).sequence, "@0").name, "Hook")

    def test_fcpxmld_bundle_save_and_load(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "bundle.fcpxmld"
            doc = FCPDocument.create(bundle, project_name="Bundle Test", fps=30)
            res = doc.save(validate=True)
            self.assertTrue(res.valid)
            self.assertTrue((bundle / "Info.fcpxml").is_file())
            self.assertTrue((bundle / "Info.plist").is_file())
            loaded = FCPDocument.load(bundle)
            self.assertEqual(loaded.project.attrib["name"], "Bundle Test")


class ProjectsFromFinalCutPro(unittest.TestCase):
    """A project exported from Final Cut Pro has none of our clip ids, and copies made there repeat them."""

    def ids(self, path: Path) -> list[str | None]:
        return [c.clip_id for c in collect_clips(FCPDocument.load(path).sequence)]

    def saved(self, tmp: str) -> Path:
        out = Path(tmp) / "p.fcpxml"
        with fake_probe():
            doc = FCPDocument.create(out, project_name="P", fps=60)
            for _ in range(2):
                add_clip(doc, "/tmp/v.mov", duration="5s")
            overlay_clip(doc, "/tmp/a.png", at_time=1, duration=1)
            doc.save(validate=False)
        return out

    def test_clips_without_ids_get_the_same_ones_every_time(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = self.saved(tmp)
            text = re.sub(r'<md key="com\.fcpcli\.id"[^>]*/>|<note>fcpcli-id:[^<]*</note>', "", out.read_text())
            out.write_text(re.sub(r"<metadata>\s*</metadata>", "", text))
            first = self.ids(out)
            self.assertTrue(all(first), first)
            self.assertEqual(len(set(first)), 3)
            self.assertEqual(self.ids(out), first)
            doc = FCPDocument.load(out)
            self.assertTrue(doc.save(validate=True).valid)
            self.assertEqual(self.ids(out), first)

    def test_a_copied_clip_gets_its_own_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = self.saved(tmp)
            before = self.ids(out)
            out.write_text(out.read_text().replace("c_002", "c_001"))
            after = self.ids(out)
            self.assertEqual((after[0], len(set(after))), (before[0], 3))


if __name__ == "__main__":
    unittest.main()
