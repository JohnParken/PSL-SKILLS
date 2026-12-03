"""Exercise both parsers through their public byte API and through the isolated CLI."""
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from dps_fixtures import compound, packed, presentation_streams, rels, xml_parts
from dps_page import UsageError, content_page, line
from dps_records import ReadError
from read_dps import read_bytes


class PresentationTests(unittest.TestCase):
    """Exercise current-view parsing, boundaries, pagination and the CLI."""

    def test_only_current_reachable_slides_are_returned_and_searched(self):
        """Read and search only the slides reachable from the current edit."""
        data = compound(presentation_streams())
        doc = read_bytes(data)
        self.assertEqual(doc["status"], "ok")
        self.assertEqual([s["title"] for s in doc["slides"]], ["首先显示", "保留的中文标题"])
        self.assertEqual(content_page(doc, "same", query="已删除")["slides"], [])
        self.assertEqual(content_page(doc, "same", query="旧标题")["slides"], [])
        hits = content_page(doc, "same", query="保留")["slides"]
        self.assertEqual([(h["slide_number"], h["matches"][0]["field"]) for h in hits], [(2, "title")])

    def test_bad_incremental_pointers_and_encryption_refuse(self):
        """Reject malformed edit pointers and encrypted presentation streams."""
        for field in ("offset", "cycle", "embedded_offset", "encrypted", "crypto_edit", "cfb_encrypted"):
            with self.subTest(field=field):
                streams = presentation_streams()
                user, doc = bytearray(streams["Current User"]), bytearray(streams["PowerPoint Document"])
                current = struct.unpack_from("<I", user, 16)[0]
                if field == "offset":
                    struct.pack_into("<I", user, 16, current-1)
                elif field == "cycle":
                    struct.pack_into("<I", doc, current + 16, current)
                elif field == "embedded_offset":
                    directory = struct.unpack_from("<I", doc, current+20)[0]
                    struct.pack_into("<I", doc, directory+12, 8)
                elif field == "encrypted":
                    struct.pack_into("<I", user, 12, 0xF3D1C4DF)
                elif field == "crypto_edit":
                    doc.extend(struct.pack("<I", 6))
                    struct.pack_into("<I", doc, current + 4, 32)
                else:
                    streams["EncryptionInfo"] = b"cannot decrypt"
                streams.update({"Current User": bytes(user), "PowerPoint Document": bytes(doc)})
                with self.assertRaises(ReadError) as error:
                    read_bytes(compound(streams))
                self.assertEqual(error.exception.code, "encrypted_unsupported" if field in {"encrypted","crypto_edit","cfb_encrypted"} else "invalid_structure")

    def test_order_uses_typed_relationships_and_skips_orphans(self):
        """Follow typed PresentationML relationships in saved slide order."""
        doc = read_bytes(packed(xml_parts()))
        self.assertEqual(doc["status"], "ok")
        self.assertEqual([x["title"] for x in doc["slides"]], ["中文内容", "末页"])
        page = content_page(doc, "doc", overview=True, slides="2")
        self.assertEqual((page["selected_slide_count"], page["slides"][0]["title_preview"]), (1, "末页"))
        for metadata in ("slides/back.xml", "rMain", "relationships/", "已删除旧页"):
            self.assertNotIn(metadata, json.dumps(doc, ensure_ascii=False))

    def test_missing_external_slide_and_notes_survive_as_partial(self):
        """Keep available slide content and report missing external parts as partial."""
        parts = xml_parts()
        parts["deck/_rels/main.xml.rels"] = rels(("a","slide","https://example.invalid/slide",'TargetMode="External"'),
                                                ("b","slide","../slides/front.xml",""))
        parts["slides/_rels/front.xml.rels"] = rels(("no","notesSlide","../missing.xml",""))
        doc = read_bytes(packed(parts))
        self.assertEqual(doc["status"], "partial")
        self.assertEqual(doc["slides"][1]["issues"], [{"code":"slide_unavailable"}])
        self.assertEqual(doc["slides"][0]["issues"], [{"code":"notes_unavailable"}])
        page = content_page(doc, "a", query="absent")
        self.assertEqual((page["issue_count"], len(page["slides"])), (2, 2))
        clean = read_bytes(packed(parts), notes=False)
        self.assertNotIn("issues", clean["slides"][0])

    def test_refuse_unknown_wrong_type_unsafe_paths_and_dtd(self):
        """Reject unknown containers, wrong part types, unsafe paths and DTDs."""
        examples = [b"private WPS", compound({"Other":b"foreign"}), packed({"not-a-slide":b"xml"})]
        for name, value in (("../bad", "x"), ("slides/front.xml", '<!DOCTYPE x [<!ENTITY s "X">]><x>&s;</x>'),
                            ("deck/_rels/main.xml.rels", rels(("a","slide","../../../outside",""))),
                            ("[Content_Types].xml", xml_parts()["[Content_Types].xml"].replace("presentation.main+xml","document.main+xml"))):
            parts = xml_parts()
            parts[name] = value
            examples.append(packed(parts))
        for data in examples:
            with self.subTest(size=len(data)), self.assertRaises(ReadError):
                read_bytes(data)

    def test_one_oversized_slide_roundtrips_at_the_real_wire_budget(self):
        """Continue an oversized slide without losing UTF-8 or JSON round-trip data."""
        text = ('中文"\\\n🙂' * 1600) + '尾'
        data = packed(xml_parts(text))
        doc = read_bytes(data)
        source = hashlib.sha256(data).hexdigest()
        cursor, fragments, seen, rows = None, [], set(), []
        while True:
            page = content_page(doc, source, cursor=cursor, max_bytes=1024)
            self.assertLessEqual(len(line(page)), 1024)
            if "slide_fragment" in page:
                chunk = page["slide_fragment"]
                self.assertEqual(chunk["offset_chars"], sum(map(len, fragments)))
                fragments.append(chunk["text"])
            rows.extend(page["slides"])
            cursor = page["next_cursor"]
            if cursor is None:
                break
            self.assertNotIn(cursor, seen)
            seen.add(cursor)
            self.assertEqual(page["next_arguments"]["cursor"], cursor)
        self.assertEqual([json.loads("".join(fragments)), *rows], doc["slides"])
        first = content_page(doc, source, max_bytes=1024)["next_cursor"]
        for new_source, options in [("other", {}), (source, {"slides":"1"}), (source,{"notes":"omit"}), (source,{"overview":True})]:
            with self.assertRaises(UsageError):
                content_page(doc, new_source, cursor=first, **options)

    def test_cli_isolated_read_only_with_all_extensions(self):
        """Read supported extensions through the isolated CLI without changing inputs."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = compound(presentation_streams())
            for suffix in ("dps", "dpt", "ppt", "pot"):
                (root / ("deck." + suffix)).write_bytes(data)
            (root/"bad.ppt").write_bytes(b"not a known format")
            (root/"link.dps").symlink_to(root/"deck.dps")
            (root/'visual.dps').write_bytes(compound(presentation_streams(visual_shapes=64)))
            (root/'nested').mkdir()
            (root/'nested'/'deck.dps').write_bytes(data)
            before = sorted(root.iterdir())

            def run(*args):
                return subprocess.run([sys.executable, "-I", "-S", "-B", str(HERE.parent/"dps_cli.py"), *args], cwd=root,
                                      env={**os.environ, "PATH": ""}, capture_output=True, check=False)

            def run_library(*args):
                return subprocess.run([sys.executable, "-I", "-S", "-B", str(HERE.parent/"read_dps.py"), *args],
                                      cwd=root, env={**os.environ, "PATH": ""}, capture_output=True, check=False)

            for arguments in ((), ("deck.dps",), ("--check",), ("deck.dps", "--slides", "1")):
                direct = run_library(*arguments)
                self.assertEqual(direct.returncode, 2)
                self.assertEqual(direct.stdout, b"")
                self.assertEqual(direct.stderr, b"Use dps_cli.py for command-line reading.\n")

            check = run("--check")
            self.assertEqual((check.returncode, check.stdout.strip()), (0, b"environment-ok"))
            for suffix in ("dps", "dpt", "ppt", "pot"):
                result = run("deck."+suffix, "--slides", "1")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout)["slides"][0]["title"], "首先显示")
            self.assertEqual(run("./deck.dps").stdout, run("deck.dps").stdout)
            visual = run("./visual.dps", "--max-output-bytes", "1024")
            self.assertEqual(visual.returncode, 3)
            self.assertLessEqual(len(visual.stdout), 1024)
            grouped = json.loads(visual.stdout)["issues_summary"]["visual_content_unavailable"]
            self.assertEqual(grouped["count"], 128)
            self.assertEqual(grouped["omitted_count"], 125)
            self.assertEqual([item["slide_number"] for item in grouped["samples"]], [1, 1, 1])
            for path in ("link.dps", "./link.dps", "../deck.dps", "./../deck.dps",
                         "nested/deck.dps", "./nested/deck.dps", "././deck.dps",
                         str(root / "deck.dps"), "bad.ppt"):
                result = run(path)
                self.assertEqual((result.returncode, json.loads(result.stdout)["status"]), (1, "error"))
            self.assertEqual(run("deck.dps", "--slides", "0").returncode, 2)
            self.assertEqual(run("deck.dps", "--output", "new.json").returncode, 2)
            self.assertEqual(sorted(root.iterdir()), before)
            self.assertEqual((root/"deck.dps").read_bytes(), data)


if __name__ == "__main__":
    unittest.main()
