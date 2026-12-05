"""Honor the PDF text render modes that never paint a glyph."""
from __future__ import annotations

from typing import TYPE_CHECKING

from pdfminer.converter import PDFPageAggregator
from pdfminer.pdfinterp import PDFPageInterpreter
from pdfplumber.page import Page

if TYPE_CHECKING:
    from pdfminer.pdfpage import PDFPage
    from pdfplumber._typing import T_num
    from pdfplumber.pdf import PDF


class TextVisibilityDevice(PDFPageAggregator):
    """Suppress invisible glyphs while preserving their text advance."""

    hidden_text = False
    render_mode = 0

    def render_string(self, textstate, seq, ncs, graphicstate):
        self.render_mode = textstate.render
        super().render_string(textstate, seq, ncs, graphicstate)

    def render_char(self, matrix, font, fontsize, scaling, rise, cid, ncs, graphicstate):
        if self.render_mode in (3, 7):
            self.hidden_text = True
            return font.char_width(cid) * fontsize * scaling
        return super().render_char(matrix, font, fontsize, scaling, rise, cid, ncs, graphicstate)


class ContentPage(Page):
    """Use the pinned parsers' layout interfaces with a text visibility device."""

    hidden_text = False

    def __init__(
        self,
        pdf: PDF,
        page_obj: PDFPage,
        page_number: int,
        initial_doctop: T_num = 0,
    ):
        super().__init__(pdf, page_obj, page_number, initial_doctop)
        self._layout = None

    @property
    def layout(self):
        if getattr(self, '_layout', None) is None:
            device = TextVisibilityDevice(self.pdf.rsrcmgr, pageno=self.page_number)
            PDFPageInterpreter(self.pdf.rsrcmgr, device).process_page(self.page_obj)
            self._layout = device.get_result()
            self.hidden_text = device.hidden_text
        return self._layout
