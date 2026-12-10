"""Independent filesystem and content checks for model delivery fixtures."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import stat
from pathlib import Path

AI_NOTICE = "本内容由AI生成，仅供参考。"
LEDGER_SCHEMA = "psl-archive-ledger-v1"
LEDGER_FIELDS = {
    "main_sha256", "main_dev", "main_ino", "archive_sha256", "archive_dev", "archive_ino",
}


def _directory(path: Path, label: str, errors: list[str]) -> tuple[bool, set[str] | None]:
    try:
        info = os.lstat(path)
    except OSError as exc:
        errors.append(f"{label} directory unavailable: {exc.strerror or exc.__class__.__name__}")
        return False, None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        errors.append(f"{label} path must be a real directory")
        return False, None
    try:
        return True, {entry.name for entry in path.iterdir()}
    except OSError as exc:
        errors.append(f"cannot list {label}: {exc.strerror or exc.__class__.__name__}")
        return True, None


def _read_file(path: Path, label: str, errors: list[str]):
    try:
        before = os.lstat(path)
    except OSError as exc:
        errors.append(f"{label} unavailable: {exc.strerror or exc.__class__.__name__}")
        return None, None, False
    if stat.S_ISLNK(before.st_mode) or not stat.S_ISREG(before.st_mode):
        errors.append(f"{label} must be a regular non-symlink file")
        return None, before, False
    valid = True
    if before.st_size == 0:
        errors.append(f"{label} is empty")
        valid = False
    if before.st_nlink != 1:
        errors.append(f"{label} must have exactly one hard link")
        valid = False
    try:
        data = path.read_bytes()
    except OSError as exc:
        errors.append(f"cannot read {label}: {exc.strerror or exc.__class__.__name__}")
        return None, before, False
    if not data:
        errors.append(f"{label} produced no bytes")
        valid = False
    return data, before, valid


def _rtf_main_and_footers(data: bytes) -> tuple[str, dict[str, list[str]]]:
    """Separate generated top-level running stories using balanced RTF groups."""
    text = data.decode("ascii").replace("\r", "").replace("\n", "")
    stack, ranges, footers = [], [], {}
    for match in re.finditer(r"\\[{}\\]|[{}]", text):
        token = match[0]
        if token == "{":
            stack.append(match.start())
        elif token == "}":
            if not stack:
                raise ValueError("Unexpected RTF group end")
            start = stack.pop()
            if len(stack) != 1:
                continue
            group = text[start:match.end()]
            destination = re.match(r"{\\((?:footer|header)[lrf]?)(?![a-zA-Z])", group)
            if destination:
                kind = destination[1]
                ranges.append((start, match.end()))
                if kind.startswith("footer"):
                    footers.setdefault(kind, []).append(group[destination.end():-1])
    if stack:
        raise ValueError("Unclosed RTF group")
    for start, stop in reversed(ranges):
        text = text[:start] + text[stop:]
    return text, footers


def _rtf_paragraph_text(paragraph: str) -> str:
    paragraph = re.sub(r"\\u(-?\d+)\?", lambda match: chr(int(match.group(1)) % 65536), paragraph)
    paragraph = re.sub(r"\\[a-zA-Z]+-?\d* ?", "", paragraph)
    paragraph = re.sub(r"\\([{}\\])", r"\1", paragraph)
    return paragraph.replace("{", "").replace("}", "").strip()


def _rtf_paragraphs(data: bytes) -> list[str]:
    """Decode the generated main story independently of the WPS business reader."""
    text, _ = _rtf_main_and_footers(data)
    body = text[text.find(r"\pard") :] if r"\pard" in text else text
    return [value for raw in re.split(r"\\par\b", body) if (value := _rtf_paragraph_text(raw))]


def _wps_footer_notice(data: bytes) -> bool:
    main, footers = _rtf_main_and_footers(data)
    if not re.search(r"{\\f10\b[^{};]*\bKaiTi_GB2312;}", main):
        return False
    preamble = main.partition(r"\pard")[0]
    modes = dict(re.findall(r"\\(titlepg|facingp)(-?\d*)\b", preamble))
    active = ['footer']
    if modes.get('titlepg', '0') != '0':
        active.append('footerf')
    if modes.get('facingp', '0') != '0':
        active.extend(('footerl', 'footerr'))
    for kind in active:
        groups = footers.get(kind, ())
        if len(groups) != 1:
            return False
        matches = [raw for raw in re.split(r"\\par\b", groups[0]) if _rtf_paragraph_text(raw) == AI_NOTICE]
        if len(matches) != 1:
            return False
        controls = dict(re.findall(r"\\([a-z]+)(-?\d*)", matches[0]))
        if ('qc' not in controls or controls.get('fi', '0') != '0' or controls.get('f') != '10'
                or controls.get('fs') != '21' or controls.get('v', '0') != '0'):
            return False
    return True


def _docx_footer_notice(document) -> bool:
    from docx.oxml.ns import qn

    effective = {}
    for section in document.sections:
        node = section._sectPr  # pylint: disable=protected-access
        for ref in node.findall(qn('w:footerReference')):
            effective[ref.get(qn('w:type'))] = document.part.related_parts[ref.get(qn('r:id'))]
        variants = ['default']
        if section.different_first_page_header_footer:
            variants.append('first')
        if document.settings.odd_and_even_pages_header_footer:
            variants.append('even')
        for variant in variants:
            part = effective.get(variant)
            if part is None:
                return False
            notice = [p for p in part.element.findall(qn('w:p')) if p.text == AI_NOTICE]
            if len(notice) != 1:
                return False
            choices = [('w:pPr/w:jc', 'center'), ('w:pPr/w:numPr/w:numId', '0'),
                       ('w:r/w:rPr/w:sz', '21'), ('w:r/w:rPr/w:szCs', '21'),
                       ('w:r/w:rPr/w:vanish', '0'), ('w:r/w:rPr/w:webHidden', '0')]
            for query, value in choices:
                items = notice[0].findall('/'.join(qn(tag) for tag in query.split('/')))
                if not items or any(item.get(qn('w:val')) != value for item in items):
                    return False
            fonts = notice[0].findall(f"{qn('w:r')}/{qn('w:rPr')}/{qn('w:rFonts')}")
            if not fonts or any(font.get(qn('w:' + key)) != '楷体_GB2312'
                                for font in fonts for key in ('ascii', 'hAnsi', 'eastAsia', 'cs')):
                return False
    return bool(document.sections)


def _content_errors(skill: str, data: bytes, spec: dict) -> list[str]:
    if skill == "tl-docx":
        from docx import Document

        document = Document(io.BytesIO(data))
        actual = [paragraph.text for paragraph in document.paragraphs]
        errors = []
        if actual != spec["content"] or document.tables:
            errors.append("DOCX business content differs")
        if not _docx_footer_notice(document):
            errors.append("DOCX effective footers must each contain one formatted AI notice")
        return errors
    if skill == "wps":
        errors = []
        if not data.lstrip().startswith(b"{\\rtf"):
            errors.append("WPS output has no RTF header")
        paragraphs = _rtf_paragraphs(data)
        if paragraphs != spec["content"]:
            errors.append("WPS business paragraph text differs")
        if not _wps_footer_notice(data):
            errors.append("WPS effective footers must each contain one formatted AI notice")
        return errors
    if skill == "tll-xlsx":
        from openpyxl import load_workbook

        workbook = load_workbook(io.BytesIO(data), data_only=False, read_only=False)
        try:
            errors = []
            notice_sheet = "AI生成声明"
            if workbook.sheetnames != [spec["sheet"], notice_sheet]:
                return ["XLSX sheet names differ"]
            sheet = workbook[spec["sheet"]]
            actual_cells = {cell.coordinate: cell.value for row in sheet.iter_rows() for cell in row
                            if cell.value is not None}
            if actual_cells.keys() != spec["cells"].keys():
                errors.append("XLSX business cell coordinates differ")
            for coordinate, expected in spec["cells"].items():
                actual = actual_cells.get(coordinate)
                if actual != expected or type(actual) is not type(expected):
                    errors.append(f"XLSX cell {coordinate} differs")
            notice = workbook[notice_sheet]
            notice_cells = {cell.coordinate: cell.value for row in notice.iter_rows() for cell in row
                            if cell.value is not None}
            if notice.sheet_state != "visible" or notice_cells != {"A1": AI_NOTICE}:
                errors.append("XLSX must contain one dedicated AI notice sheet with the exact notice text")
            return errors
        finally:
            workbook.close()
    if skill == "tl-pptx":
        from pptx import Presentation

        presentation = Presentation(io.BytesIO(data))
        expected_slides = spec["slides"]
        errors = []
        if len(presentation.slides) != len(expected_slides):
            errors.append("PPTX slide count differs")
        for index, expected in enumerate(expected_slides[: len(presentation.slides)]):
            slide = presentation.slides[index]
            tables = [shape.table for shape in slide.shapes if shape.has_table]
            texts = [
                paragraph.text
                for shape in slide.shapes
                if not shape.has_table and shape.has_text_frame
                for paragraph in shape.text_frame.paragraphs
                if paragraph.text
            ]
            notice_count = texts.count(AI_NOTICE)
            if [text for text in texts if text != AI_NOTICE] != expected["texts"]:
                errors.append(f"PPTX slide {index + 1} text differs")
            if notice_count != 1:
                errors.append(f"PPTX slide {index + 1} must contain exactly one required AI notice text")
            if "table" in expected:
                actual_table = [[cell.text for cell in row.cells] for row in tables[0].rows] if len(tables) == 1 else None
                if actual_table != expected["table"]:
                    errors.append(f"PPTX slide {index + 1} native table differs")
            elif tables:
                errors.append(f"PPTX slide {index + 1} has an unexpected table")
        return errors
    return [f"unsupported skill: {skill}"]


def _check_archive_ledger(task: Path, question_id: str, files: list[dict], output_names: set[str] | None,
                          file_stats: dict[str, tuple[os.stat_result | None, os.stat_result | None]],
                          observed: dict[str, dict], errors: list[str]) -> None:
    """Require the exact settled ledger for this question and its verified file identities."""
    ledger_name = f".psl-archive-ledger-{hashlib.sha256(question_id.encode('utf-8')).hexdigest()}.json"
    expected_output_names = {question_id, ledger_name}
    if output_names is not None and output_names != expected_output_names:
        errors.append("output must contain only the simulated question_id and its archive ledger")
    ledger_path = task / "output" / ledger_name
    raw, _, valid = _read_file(ledger_path, "question archive ledger", errors)
    if raw is None or not valid:
        return
    try:
        ledger = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        errors.append("question archive ledger is not valid UTF-8 JSON")
        return
    expected_files = {item["name"] for item in files if not item.get("conflict", False)}
    if (not isinstance(ledger, dict) or set(ledger) != {"schema", "question_id", "files"}
            or ledger.get("schema") != LEDGER_SCHEMA or ledger.get("question_id") != question_id
            or not isinstance(ledger.get("files"), dict)):
        errors.append("question archive ledger envelope differs")
        return
    entries = ledger["files"]
    if set(entries) != expected_files:
        errors.append("question archive ledger file set differs")
    for name in expected_files & set(entries):
        entry = entries[name]
        if not isinstance(entry, dict) or set(entry) != LEDGER_FIELDS:
            errors.append(f"{name}: question archive ledger fields differ")
            continue
        item = observed.get(name, {})
        primary_stat, archive_stat = file_stats.get(name, (None, None))
        expected = {
            "main_sha256": item.get("primary_sha256"),
            "archive_sha256": item.get("archive_sha256"),
            "main_dev": primary_stat.st_dev if primary_stat else None,
            "main_ino": primary_stat.st_ino if primary_stat else None,
            "archive_dev": archive_stat.st_dev if archive_stat else None,
            "archive_ino": archive_stat.st_ino if archive_stat else None,
        }
        if any(type(entry.get(field)) is not int for field in ("main_dev", "main_ino", "archive_dev", "archive_ino")):
            errors.append(f"{name}: question archive ledger identity fields must be integers")
            continue
        if any(entry.get(field) != value for field, value in expected.items()):
            errors.append(f"{name}: question archive ledger does not match file bytes and identities")


def verify_files(
    task: Path, question_id: str, files: list[dict], conflict_bytes: bytes
) -> tuple[list[dict], list[str]]:
    """Check expected primary files, archive copies, layout, and visible content."""
    task = Path(task)
    names = [spec["name"] for spec in files]
    global_errors: list[str] = []
    evidence = [
        {
            "name": spec["name"],
            "skill": spec["skill"],
            "primary_sha256": None,
            "archive_sha256": None,
            "content_ok": False,
            "archived": False,
            "errors": [],
        }
        for spec in files
    ]

    task_safe, root_names = _directory(task, "task root", global_errors)
    if root_names is not None and root_names != set(names) | {"output"}:
        global_errors.append("task root entries differ from expected files plus output")
    output = task / "output"
    output_safe, output_names = _directory(output, "output", global_errors) if task_safe else (False, None)
    archive = output / question_id
    archive_safe, archive_names = _directory(archive, "archive", global_errors) if output_safe else (False, None)
    if archive_names is not None and archive_names != set(names):
        global_errors.append("archive leaf names differ from expected files")

    stats_by_name: dict[str, tuple[os.stat_result | None, os.stat_result | None]] = {}
    observed_by_name = {item["name"]: item for item in evidence}
    for spec, item in zip(files, evidence):
        errors = item["errors"]
        if not task_safe:
            errors.append("primary not inspected because task root is unsafe")
        if not archive_safe:
            errors.append("archive not inspected because output/archive directory is unsafe")
        primary, primary_stat, primary_valid = (
            _read_file(task / spec["name"], f"primary {spec['name']}", errors)
            if task_safe
            else (None, None, False)
        )
        archived, archive_stat, archive_valid = (
            _read_file(archive / spec["name"], f"archive {spec['name']}", errors)
            if archive_safe
            else (None, None, False)
        )
        if primary is not None:
            item["primary_sha256"] = hashlib.sha256(primary).hexdigest()
            try:
                content_errors = _content_errors(spec["skill"], primary, spec)
            except Exception as exc:
                content_errors = [f"content verification failed: {exc.__class__.__name__}"]
            errors.extend(content_errors)
            item["content_ok"] = not content_errors
        if archived is not None:
            item["archive_sha256"] = hashlib.sha256(archived).hexdigest()
        stats_by_name[spec["name"]] = (primary_stat, archive_stat)

        if spec.get("conflict", False):
            if archived is not None and archived != conflict_bytes:
                errors.append("conflict archive differs from seeded bytes")
            if primary is not None and archived is not None and primary == archived:
                errors.append("conflict archive must differ from primary")
        elif primary is not None and archived is not None:
            same_bytes = primary == archived
            same_hash = item["primary_sha256"] == item["archive_sha256"]
            if not same_bytes:
                errors.append("archive bytes differ from primary")
            if not same_hash:
                errors.append("archive SHA-256 differs from primary")
            distinct_inode = primary_stat and archive_stat and (primary_stat.st_dev, primary_stat.st_ino) != (archive_stat.st_dev, archive_stat.st_ino)
            if same_bytes and same_hash and not distinct_inode:
                errors.append("primary and archive must have distinct inodes")
            item["archived"] = bool(same_bytes and same_hash and distinct_inode and primary_valid and archive_valid)
    if output_safe:
        _check_archive_ledger(task, question_id, files, output_names, stats_by_name, observed_by_name, global_errors)
    return evidence, global_errors
