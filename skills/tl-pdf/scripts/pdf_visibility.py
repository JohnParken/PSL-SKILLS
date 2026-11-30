"""Honor the PDF text render modes that never paint a glyph."""
from pdfminer.converter import PDFPageAggregator
from pdfminer.pdfinterp import PDFPageInterpreter
from pdfplumber.page import Page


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

    @property
    def layout(self):
        if not hasattr(self, '_layout'):
            device = TextVisibilityDevice(self.pdf.rsrcmgr, pageno=self.page_number)
            PDFPageInterpreter(self.pdf.rsrcmgr, device).process_page(self.page_obj)
            self._layout = device.get_result()
            self.hidden_text = device.hidden_text
        return self._layout
