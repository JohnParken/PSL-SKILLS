"""Narrow CFFI binding to the PDFium library bundled with pypdfium2."""

from __future__ import annotations

from contextlib import contextmanager
from importlib import metadata
from pathlib import Path
import sys
from threading import RLock
from typing import Iterator


_DISTRIBUTION = "pypdfium2"
_EXPECTED_VERSION = "5.7.0"
_LINUX_MEMBER = "pypdfium2_raw/libpdfium.so"
_MACOS_MEMBER = "pypdfium2_raw/libpdfium.dylib"
_CDEF = """
typedef struct fpdf_document_t__* FPDF_DOCUMENT;
typedef struct fpdf_page_t__* FPDF_PAGE;
typedef struct fpdf_bitmap_t__* FPDF_BITMAP;
typedef unsigned long FPDF_DWORD;
void FPDF_InitLibrary(void);
FPDF_DOCUMENT FPDF_LoadMemDocument(const void*, int, const char*);
int FPDF_GetPageCount(FPDF_DOCUMENT);
FPDF_PAGE FPDF_LoadPage(FPDF_DOCUMENT, int);
float FPDF_GetPageWidthF(FPDF_PAGE);
float FPDF_GetPageHeightF(FPDF_PAGE);
void FPDF_ClosePage(FPDF_PAGE);
void FPDF_CloseDocument(FPDF_DOCUMENT);
FPDF_BITMAP FPDFBitmap_CreateEx(int, int, int, void*, int);
void FPDFBitmap_Destroy(FPDF_BITMAP);
int FPDFBitmap_FillRect(FPDF_BITMAP, int, int, int, int, FPDF_DWORD);
void* FPDFBitmap_GetBuffer(FPDF_BITMAP);
int FPDFBitmap_GetStride(FPDF_BITMAP);
void FPDF_RenderPageBitmap(FPDF_BITMAP, FPDF_PAGE, int, int, int, int, int, int);
"""

_API_LOCK = RLock()
_API: _PdfiumAPI | None = None


class PdfiumVersionError(ImportError):
    """Raised when the installed pypdfium2 version is not the pinned version."""


class _PdfiumAPI:
    """Configured functions from PDFium's public C API."""

    def __init__(self, library_path: Path) -> None:
        # CFFI is already present transitively in the locked PDF text stack.
        from cffi import FFI

        self.ffi = FFI()
        self.ffi.cdef(_CDEF)
        self.library = self.ffi.dlopen(str(library_path))
        try:
            symbols = (
                "FPDF_InitLibrary",
                "FPDF_LoadMemDocument",
                "FPDF_GetPageCount",
                "FPDF_LoadPage",
                "FPDF_GetPageWidthF",
                "FPDF_GetPageHeightF",
                "FPDF_ClosePage",
                "FPDF_CloseDocument",
                "FPDFBitmap_CreateEx",
                "FPDFBitmap_Destroy",
                "FPDFBitmap_FillRect",
                "FPDFBitmap_GetBuffer",
                "FPDFBitmap_GetStride",
                "FPDF_RenderPageBitmap",
            )
            for symbol in symbols:
                getattr(self.library, symbol)
        except AttributeError as error:
            raise ImportError("Bundled PDFium is missing a required public symbol") from error
        self.library.FPDF_InitLibrary()

    def __getattr__(self, name: str):
        return getattr(self.library, name)


def _record_library_path(distribution: metadata.Distribution) -> Path:
    if sys.platform == "linux":
        member = _LINUX_MEMBER
    elif sys.platform == "darwin":
        member = _MACOS_MEMBER
    else:
        raise ImportError(f"PDFium rendering is unsupported on {sys.platform!r}")

    entries = distribution.files
    if entries is None:
        raise ImportError("pypdfium2 has no installed RECORD file list")
    matches = [entry for entry in entries if str(entry) == member]
    if len(matches) != 1:
        raise ImportError(f"pypdfium2 RECORD must contain exactly {member!r}")

    site_directory = Path(distribution.locate_file(""))
    expected_path = site_directory / member
    library_path = Path(distribution.locate_file(matches[0]))
    if library_path != expected_path:
        raise ImportError("pypdfium2 RECORD member resolved outside its expected path")

    resolved_site = site_directory.resolve(strict=True)
    for parent in library_path.parents:
        if parent == site_directory:
            break
        if parent.is_symlink():
            raise ImportError("Bundled PDFium path contains a symlink redirection")
    if library_path.is_symlink():
        raise ImportError("Bundled PDFium file is a symlink redirection")

    resolved_library = library_path.resolve(strict=True)
    try:
        resolved_library.relative_to(resolved_site)
    except ValueError as error:
        raise ImportError("Bundled PDFium library is outside the distribution site") from error
    if not resolved_library.is_file():
        raise OSError("Bundled PDFium library is not a regular file")
    return resolved_library


def _load_api() -> _PdfiumAPI:
    global _API
    with _API_LOCK:
        if _API is not None:
            return _API

        distribution = metadata.distribution(_DISTRIBUTION)
        if distribution.version != _EXPECTED_VERSION:
            raise PdfiumVersionError(
                f"pypdfium2 {_EXPECTED_VERSION} is required; found "
                f"{distribution.version}"
            )
        _API = _PdfiumAPI(_record_library_path(distribution))
        return _API


def check_renderer() -> None:
    """Load the pinned bundled PDFium library and validate its public symbols."""
    with _API_LOCK:
        _load_api()


@contextmanager
def renderer_session() -> Iterator[_PdfiumAPI]:
    """Serialize a complete PDFium use because its C API is not thread-safe."""
    with _API_LOCK:
        yield _load_api()
