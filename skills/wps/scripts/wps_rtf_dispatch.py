# SPDX-License-Identifier: MIT
"""Control-word dispatch for the bounded RTF parser."""

RELATED_DESTINATIONS = {
    'header', 'footer', 'headerl', 'headerr', 'headerf',
    'footerl', 'footerr', 'footerf', 'footnote', 'annotation',
}

REVISION_CONTROLS = {
    'deleted', 'revised', 'revauth', 'revauthdel',
    'revdttm', 'revdttmdel', 'insrsid', 'delrsid',
}

IGNORED_DESTINATIONS = {
    'fonttbl', 'colortbl', 'stylesheet', 'info', 'pict',
    'header', 'footer', 'themedata', 'xmlnstbl', 'rsidtbl', 'generator',
}



def _dispatch_control_word(self, word, num_val, control_start, destination_start, unicode_operand_truncated):
    if word == 'sect':
        self.section_break_count += 1
    if self.group_depth == 1 and word in {'titlepg', 'facingp'}:
        setattr(self, word, num_val != 0 if num_val is not None else True)
    if word == 'fonttbl' and destination_start:
        self.group_frames[-1]['font_table'] = {'destination': word, 'content_start': self.idx}
    if word in ('object', 'pict'):
        self.begin_object(word, control_start, destination_start)
    elif word == 'plain':
        self.character_format = {'bold': False, 'size_pt': 12.0, 'color_idx': 0}
    elif word == 'b':
        self.character_format['bold'] = num_val != 0
    elif word == 'fs' and num_val is not None:
        if 2 <= num_val <= 400:
            self.character_format['size_pt'] = num_val / 2
        else:
            self.add_geometry_issue({
                'code': 'rtf_invalid_control_operand',
                'message': 'Table font size is outside supported bounds',
            })
    elif word == 'cf' and num_val is not None:
        if 0 <= num_val <= 256:
            self.character_format['color_idx'] = num_val
        else:
            self.add_geometry_issue({
                'code': 'rtf_color_index_invalid',
                'message': 'Character color index is outside the supported range',
            })
    elif word in {'paperw', 'paperh', 'margl', 'margr', 'margt', 'margb'} and num_val is not None:
        self.page_properties[word] = num_val
    elif word == 'pard':
        self.paragraph_format = {}
    elif word in {'ql', 'qr', 'qc', 'qj'}:
        self.paragraph_format['alignment'] = word
    elif word == 's' and num_val is not None:
        self.paragraph_format['s'] = num_val
    elif word in {'sl', 'slmult', 'fi', 'li', 'ri', 'sb', 'sa', 'outlinelevel', 'keepn', 'keep', 'pagebb'}:
        self.paragraph_format[word] = num_val if num_val is not None else 1
    elif word in RELATED_DESTINATIONS:
        if self.include_related and destination_start:
            self.group_frames[-1]['related'] = {
                'destination': word, 'content_start': self.idx,
                'codepage': self.codepage, 'codepage_declared': self.codepage_declared, 'uc': self.uc,
            }
        else:
            self.add_geometry_issue({
                'code': 'rtf_destination_skipped', 'destination': word,
                'message': 'Related content omitted from main content',
            })
        self.skip_group_depth = self.group_depth
        self.skip_destination = word
    elif word in IGNORED_DESTINATIONS:
        if word == 'pict':
            self.add_geometry_issue({
                'code': 'rtf_destination_skipped', 'destination': word,
                'message': 'Object omitted from main content',
            })
        if word == 'colortbl':
            self.color_table = []
            self.current_color = {}
            self.current_color_invalid = False
            self.color_table_started = False
        self.skip_group_depth = self.group_depth
        self.skip_destination = word
    elif word in {'object', 'objdata', 'fldinst'}:
        self.add_geometry_issue({
            'code': 'rtf_destination_skipped', 'destination': word,
            'message': 'Object or field instruction omitted',
        })
        self.skip_group_depth = self.group_depth
        self.skip_destination = word
    elif word in {'fcharset', 'cpg'}:
        self.inspect_font_encoding(word, num_val)
    elif word == 'field':
        self.field_count += 1
        self.add_geometry_issue({
            'code': 'rtf_field_cached_result_unverified',
            'message': 'Stored field result retained without execution or freshness validation',
        })
    elif word in {'v', 'webhidden'} and num_val != 0:
        self.hidden_control_count += 1
        if self.hidden_control_count == 1 and self.hidden_text == 'include':
            self.add_geometry_issue({
                'code': 'rtf_hidden_text_unfiltered',
                'message': 'Stored hidden text retained; effective visibility not reconstructed',
            })
    elif word in REVISION_CONTROLS and (word not in {'deleted', 'revised'} or num_val != 0):
        self.revision_control_count += 1
        if self.revision_control_count == 1 and self.revisions is None:
            self.add_geometry_issue({
                'code': 'rtf_revisions_unfiltered',
                'message': 'Stored revision text retained; accepted/original revision views not reconstructed',
            })
    elif word == 'bin' and num_val is not None and num_val >= 0:
        self.add_geometry_issue({
            'code': 'rtf_destination_skipped', 'destination': 'binary',
            'message': 'Binary payload not interpreted as text',
        })
        if num_val > self.length - self.idx:
            self.add_geometry_issue({
                'code': 'rtf_truncated_binary',
                'message': 'Binary payload is physically truncated',
            })
        self.idx += min(num_val, self.length - self.idx)
    elif word == 'bin':
        self.add_geometry_issue({
            'code': 'rtf_truncated_binary',
            'message': 'Binary length unavailable; remaining bytes not interpreted as text',
        })
        self.idx = self.length
    elif word == 'ansicpg' and num_val:
        self.codepage = f'cp{num_val}'
        self.codepage_declared = True
    elif word == 'uc' and num_val is not None:
        self.uc = max(0, min(num_val, 32767))
        if self.uc != num_val:
            self.add_geometry_issue({
                'code': 'rtf_invalid_control_operand',
                'message': 'Unicode fallback count outside supported bounds',
            })
    elif word == 'u' and unicode_operand_truncated:
        self.add_geometry_issue({
            'code': 'rtf_unicode_incomplete',
            'message': 'Input ended inside a Unicode numeric operand; ambiguous character omitted',
        })
    elif word == 'u' and num_val is not None:
        char_val = num_val if num_val >= 0 else num_val + 65536
        try:
            u_char = chr(char_val)
        except ValueError:
            u_char = '\uFFFD'
        self.emit_text(u_char, control_start, self.idx)
        self.skip_bytes = self.uc
    elif word == 'u':
        self.add_geometry_issue({
            'code': 'rtf_unicode_incomplete',
            'message': 'Unicode control has no complete numeric operand',
        })
    elif word == 'tab':
        self.emit_text('\t', control_start, self.idx)
    elif word == 'line':
        self.emit_text('\n', control_start, self.idx)
    else:
        self._dispatch_table_or_par_word(word, num_val, control_start)


def _dispatch_table_or_par_word(self, word, num_val, control_start):
    if word == 'par':
        self.flush_hex()
        if self.tail_row_pending:
            self._finish_tail_row(carry_definitions=True)
        if self.in_table:
            self._finish_table_paragraph(force=True)
            retained = self.visibility.emit('\n', control_start, self.idx, 'table_cell')
            if retained:
                self.current_cell.append('\n')
            return
        self.flush_table_if_needed()
        self.append_paragraph()
    elif word == 'trowd':
        if self.tail_row_pending:
            self._finish_tail_row()
        elif self.current_row and not self.current_cell and not self.current_definitions and not self.current_definition:
            self.tail_row_pending = True
            self.row_left = 0
            self.current_definitions = []
            self.current_definition = {}
            self.current_row_header = False
            return
        else:
            self.recover_pending_row()
        self.row_left = 0
        self.current_definitions = []
        self.current_definition = {}
        self.current_row_header = False
    elif word == 'trhdr':
        self.current_row_header = True
    elif word in ('clmgf', 'clmrg', 'clvmgf', 'clvmrg'):
        self.merge_markers += 1
        axis = 'h' if word in ('clmgf', 'clmrg') else 'v'
        state = 'first' if word in ('clmgf', 'clvmgf') else 'continue'
        if axis in self.current_definition:
            self.current_definition['conflicting'] = True
            self.add_geometry_issue({
                'code': 'rtf_merge_conflicting_flags',
                'message': 'Repeated merge flag; geometry not certified',
            })
        self.current_definition[axis] = state
    elif word == 'trleft':
        self.row_left = num_val
    elif word == 'clcbpat' and num_val is not None:
        self.current_definition['bg_color_idx'] = num_val
    elif word == 'cellx':
        self.require_budget(self.total_definitions < self.limits['max_cell_definitions'],
                            'RTF cell definition budget exceeded')
        self.total_definitions += 1
        self.current_definition['row_left'] = self.row_left
        self.current_definition['right'] = num_val
        self.current_definitions.append(self.current_definition)
        self.current_definition = {}
    elif word == 'intbl':
        self.in_table = True
    elif word == 'cell':
        if self.tail_row_pending:
            self._finish_tail_row(carry_definitions=True)
        self.flush_hex()
        self.append_cell()
    elif word == 'row':
        self.flush_hex()
        if self.tail_row_pending:
            self._finish_tail_row(accepted=True)
            return
        if self.current_cell:
            self.recover_pending_row()
        if self.current_row:
            for definition in self.current_definitions:
                definition['row_left'] = self.row_left
            self.append_row()
        else:
            self.current_definitions = []
            self.current_definition = {}
            self.current_row_header = False
            self.row_left = 0
        self.in_table = False
