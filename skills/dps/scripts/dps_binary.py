"""Read the current slide list and match speaker notes by slide identifiers."""
import struct
import zlib

from dps_binary_content import binary_content
from dps_cfb import CompoundFile, LEGACY_PPT_CLSID
from dps_charts import ChartObjects
from dps_records import PersistView, ReadError


def slide_lists(children, issues=None):
    """Parse validated slide and notes anchors from the current document list."""
    groups = {}
    for node in children:
        if node.kind != 4080 or node.instance == 1:
            continue
        if node.version != 15 or node.instance not in (0, 2) or node.instance in groups:
            raise ValueError("Ambiguous slide or notes list")
        pages = []
        seen_ids, seen_persist = set(), set()
        iterator = node.children()
        while True:
            try:
                item = next(iterator)
            except StopIteration:
                break
            except ReadError:
                raise
            except ValueError:
                if not pages:
                    raise
                if issues is not None:
                    issues.append({"code": "slide_list_truncated"})
                break
            if item.kind != 1011:
                if not pages:
                    raise ValueError("Slide list data precedes its page anchor")
                pages[-1][2].append(item)
                continue
            if item.version or item.instance or len(item.data) != 20:
                raise ValueError("Invalid slide persist anchor")
            pid, _, _, page_id, _ = struct.unpack("<5I", item.data)
            if not pid or not page_id or pid in seen_persist or page_id in seen_ids:
                raise ValueError("Duplicate or missing slide identifier")
            seen_persist.add(pid)
            seen_ids.add(page_id)
            pages.append((pid, page_id, []))
            if len(pages) > 4096:
                raise ReadError("resource_limit", "Slide or notes count exceeds 4096")
        groups[node.instance] = pages
    return groups


def page_atom(record, kind, size):
    """Return the unique fixed-size metadata atom from a page container."""
    if record.version != 15:
        raise ValueError("Incorrect page container header")
    atoms = [child for child in record.children() if child.kind == kind]
    if len(atoms) != 1 or len(atoms[0].data) != size:
        raise ValueError("Missing or ambiguous page metadata")
    return atoms[0].data


def read_binary(data, notes, make_slide):
    """Read live MS-PPT slides and their matching notes from a CFB document."""
    book = CompoundFile(data, presentation=True)
    if book.encrypted or any(p[-1].casefold() in {"encryptedsummary", "drmcontent"} for p in book.paths):
        raise ReadError("encrypted_unsupported", "Encrypted compound document")
    root = {p[0].casefold(): v for p, v in book.streams.items() if len(p) == 1}
    if "current user" not in root or "powerpoint document" not in root:
        raise ReadError("unsupported_format", "Compound file lacks the required binary presentation streams")
    view = PersistView(root["current user"], root["powerpoint document"])
    document = view.get(1, 1000)
    if document.version != 15:
        raise ValueError("Invalid presentation document container")
    children = list(document.children())
    if len([c for c in children if c.kind == 1001 and len(c.data) == 40]) != 1:
        raise ValueError("Missing or ambiguous DocumentAtom")
    slides, global_issues = [], []
    global_issues.extend({"code": quirk} for quirk in book.quirks)
    global_issues.extend({"code": quirk} for quirk in view.quirks)
    lists = slide_lists(children, global_issues)
    notes_by_id = {page_id: (pid, outline) for pid, page_id, outline in lists.get(2, [])}
    objects = ChartObjects(children, view)
    if book.header_clsid == LEGACY_PPT_CLSID:
        global_issues.append({"code": "cfb_nonstandard_presentation_clsid"})
    if any(component.casefold() in {"vba", "_vba_project", "macros"} for path in book.paths for component in path):
        global_issues.append({"code": "macro_omitted"})
    def safe_resolve(oid):
        try:
            return objects.resolve(oid)
        except ReadError:
            raise
        except (ValueError, struct.error, zlib.error):
            objects.issues.append({"code": "chart_parse_failed", "object": "chart"})
            return {"kind": "chart", "source": "missing_cache"}

    for number, (pid, page_id, outline) in enumerate(lists.get(0, []), 1):
        try:
            slide = view.get(pid, 1006)
            fields = page_atom(slide, 1007, 24)
            blocks, issues = binary_content(slide, outline, safe_resolve)
            issues.extend(objects.take_issues())
        except ReadError:
            raise
        except (ValueError, struct.error, zlib.error):
            objects.take_issues()
            slides.append(make_slide(number, [], [], [{"code": "slide_parse_failed"}]))
            continue
        note_blocks = []
        note_id = struct.unpack_from("<I", fields, 16)[0]
        if notes and note_id:
            if note_id not in notes_by_id:
                issues.append({"code": "notes_unavailable"})
            else:
                note_pid, note_outline = notes_by_id[note_id]
                try:
                    note = view.get(note_pid, 1008)
                    note_page_id = struct.unpack_from("<I", page_atom(note, 1009, 8))[0]
                except ReadError:
                    raise
                except (ValueError, struct.error, zlib.error):
                    objects.take_issues()
                    note_blocks = []
                    issues.append({"code": "notes_unavailable"})
                else:
                    if note_page_id != page_id:
                        raise ValueError("Notes point to a different presentation slide")
                    try:
                        note_blocks, gaps = binary_content(note, note_outline, safe_resolve, notes=True)
                        issues.extend({**gap, "scope": "notes"} for gap in gaps + objects.take_issues())
                    except ReadError:
                        raise
                    except (ValueError, struct.error, zlib.error):
                        objects.take_issues()
                        note_blocks = []
                        issues.append({"code": "notes_unavailable"})
        slides.append(make_slide(number, blocks, note_blocks, issues))
    return slides, global_issues
