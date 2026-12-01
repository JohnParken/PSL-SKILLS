"""Independent filesystem and content checks for model delivery fixtures."""

from __future__ import annotations

import hashlib
import io
import os
import re
import stat
from pathlib import Path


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


def _rtf_paragraphs(data: bytes) -> list[str]:
    """Strip basic RTF controls from the fixture's plain-ASCII paragraphs only."""
    text = data.decode("ascii", errors="ignore").replace("\r", "").replace("\n", "")
    body = text[text.find(r"\pard") :] if r"\pard" in text else text
    paragraphs = []
    for paragraph in re.split(r"\\par\b", body):
        paragraph = re.sub(r"\\[a-zA-Z]+-?\d* ?", "", paragraph)
        paragraph = re.sub(r"\\([{}\\])", r"\1", paragraph)
        paragraph = paragraph.replace("{", "").replace("}", "").strip()
        if paragraph:
            paragraphs.append(paragraph)
    return paragraphs


def _content_errors(skill: str, data: bytes, spec: dict) -> list[str]:
    if skill == "tl-docx":
        from docx import Document

        actual = [paragraph.text for paragraph in Document(io.BytesIO(data)).paragraphs]
        return [] if actual == spec["content"] else ["DOCX paragraph text differs"]
    if skill == "wps":
        errors = []
        if not data.lstrip().startswith(b"{\\rtf"):
            errors.append("WPS output has no RTF header")
        if _rtf_paragraphs(data) != spec["content"]:
            errors.append("WPS visible ASCII paragraphs differ")
        return errors
    if skill == "tl-xlsx":
        from openpyxl import load_workbook

        workbook = load_workbook(io.BytesIO(data), data_only=False, read_only=False)
        try:
            errors = []
            if workbook.sheetnames != [spec["sheet"]]:
                return ["XLSX sheet names differ"]
            sheet = workbook[spec["sheet"]]
            for coordinate, expected in spec["cells"].items():
                actual = sheet[coordinate].value
                if actual != expected or type(actual) is not type(expected):
                    errors.append(f"XLSX cell {coordinate} differs")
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
            if texts != expected["texts"]:
                errors.append(f"PPTX slide {index + 1} text differs")
            if "table" in expected:
                actual_table = [[cell.text for cell in row.cells] for row in tables[0].rows] if len(tables) == 1 else None
                if actual_table != expected["table"]:
                    errors.append(f"PPTX slide {index + 1} native table differs")
            elif tables:
                errors.append(f"PPTX slide {index + 1} has an unexpected table")
        return errors
    return [f"unsupported skill: {skill}"]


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
    if output_names is not None and output_names != {question_id}:
        global_errors.append("output must contain only the simulated question_id")
    archive = output / question_id
    archive_safe, archive_names = _directory(archive, "archive", global_errors) if output_safe else (False, None)
    if archive_names is not None and archive_names != set(names):
        global_errors.append("archive leaf names differ from expected files")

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
    return evidence, global_errors
