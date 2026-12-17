#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Export known analysis-result schemas as data-only readable XLSX reports."""
import argparse
from decimal import Decimal, DecimalException
import json
from pathlib import Path
import re
import sys
from xml.etree import ElementTree as ET
import zipfile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from stdlib_xlsx import Workbook, MAX_CELLS, read_spec
from xlsx_tabular import column_name

MAX_INPUT_BYTES = 16*1024*1024


class Report:
    def __init__(self):
        self.warnings=[]
        self.count=0

    def number(self,value,location):
        if value is None:
            return None
        if isinstance(value,bool) or not isinstance(value,(str,int,Decimal)) or not re.fullmatch(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?',str(value)):
            raise ValueError('Expected an explicit numeric value at '+location)
        if len(str(value))>32767:
            raise ValueError('Numeric representation exceeds cell text limit at '+location)
        number=Decimal(value)
        if not number.is_finite():
            raise ValueError('Nonfinite number at '+location)
        digits=list(number.as_tuple().digits)
        while digits and digits[-1]==0:
            digits.pop()
        if len(digits)>15 or number and not -307<=number.adjusted()<=307:
            self.warnings.append([location,'Exact numeric value exported as text; Excel numeric precision/range limit',str(value)])
            return str(value)
        return number

    def typed(self,item,location):
        if not isinstance(item,dict) or set(item)!={'type','value'}:
            raise ValueError('Expected a typed {type,value} cell at '+location)
        kind,value=item['type'],item['value']
        if kind=='number':
            if value is None:
                raise ValueError('Numeric typed cells cannot be null at '+location)
            return self.number(value,location)
        if kind=='blank' and value is None:
            return None
        if kind=='boolean' and type(value) is bool:
            return value
        if kind in ('text','date_text') and isinstance(value,str):
            return value
        raise ValueError('Invalid typed cell at '+location)

    def sheet(self,name,rows):
        cells={}
        for row,values in enumerate(rows,1):
            if row>1048576 or len(values)>16384:
                raise ValueError('Report exceeds Excel row/column bounds')
            for col,value in enumerate(values,1):
                self.count+=1
                if self.count>MAX_CELLS:
                    raise ValueError('Report exceeds 200000 total cells including provenance/warnings')
                cells[column_name(col)+str(row)]={'value':value}
        return {'name':name,'cells':cells}


def count(value,location):
    if type(value) is not int or value<0:
        raise ValueError('Expected a nonnegative integer at '+location)
    return value


def source_columns(result):
    schema=result.get('header_schema')
    entries=[]
    if schema is None:
        headers=result.get('column_headers',[])
        if not isinstance(headers,list):
            raise ValueError('Invalid source column headers')
        for item in headers:
            if not isinstance(item,dict) or not isinstance(item.get('column'),str) or 'type' not in item or 'value' not in item:
                raise ValueError('Invalid source column header')
            entries.append({'column':item['column'],'id':'col:'+item['column'],
                            'path':[{'type':item['type'],'value':item['value']}],'levels':[item]})
    else:
        if not isinstance(schema,dict) or not isinstance(schema.get('columns'),list):
            raise ValueError('Invalid header_schema')
        entries.extend(schema['columns'])
    generated=result.get('generated_columns',[])
    if not isinstance(generated,list):
        raise ValueError('Invalid generated columns')
    entries.extend(generated)
    mapping={}
    for item in entries:
        if not isinstance(item,dict) or not isinstance(item.get('column'),str) or not isinstance(item.get('path'),list):
            raise ValueError('Invalid structured header column')
        if any(not isinstance(part,dict) or 'type' not in part or 'value' not in part for part in item['path']) or ('levels' in item and not isinstance(item['levels'],list)):
            raise ValueError('Invalid structured header path/levels')
        if item['column'] in mapping:
            raise ValueError('Duplicate structured header column')
        mapping[item['column']]=item
    return mapping


def columns_table(mapping,identifiers,headers,report):
    rows=[['Column ID','Source column','Level','Type','Label','Source coordinate','Merge','Role']]
    for index,identifier in enumerate(identifiers):
        item=mapping.get(identifier,{})
        levels=item.get('levels') or item.get('path') or ([headers[index]] if headers is not None else [])
        if not levels:
            levels=[{'type':'blank','value':None}]
        for level,part in enumerate(levels,1):
            if not isinstance(part,dict) or 'type' not in part or 'value' not in part:
                raise ValueError('Invalid header path component')
            value=report.typed({'type':part['type'],'value':part['value']},'header/'+identifier+'/'+str(level))
            rows.append([item.get('id','col:'+identifier),identifier,level,part['type'],value,
                         part.get('coordinate'),part.get('merge'),part.get('role','label')])
    return rows


def selected_table(result,report,mapping):
    columns=result.get('columns')
    rows=result.get('rows')
    headers=result.get('headers')
    if not isinstance(columns,list) or not columns or any(not isinstance(col,str) or not col for col in columns) or len(columns)!=len(set(columns)) or not isinstance(rows,list):
        raise ValueError('Invalid selected-table columns/rows')
    if headers is not None and (not isinstance(headers,list) or len(headers)!=len(columns)):
        raise ValueError('Selected header count differs from columns')
    if headers is not None and any(not isinstance(item,dict) or set(item)!={'type','value'} for item in headers):
        raise ValueError('Invalid selected header cells')
    if count(result.get('output_rows'),'output_rows')!=len(rows):
        raise ValueError('Selected output_rows differs from actual rows')
    headings=[]
    for index,col in enumerate(columns):
        path=mapping.get(col,{}).get('path')
        # Joined labels are display only; the structured path is retained separately.
        label=' / '.join(str(part.get('value','')) for part in path) if path else str(headers[index].get('value','')) if headers else col
        headings.append(col+' · '+label)
    output=[['Source row']+headings]
    for index,row in enumerate(rows):
        if not isinstance(row,dict) or set(row)!={'source_row','cells'} or not isinstance(row['cells'],list) or len(row['cells'])!=len(columns):
            raise ValueError('Invalid selected row schema')
        number=count(row['source_row'],'source_row')
        if not number:
            raise ValueError('Source rows must be positive')
        output.append([number]+[report.typed(cell,'rows/'+str(index)+'/cells/'+str(col)) for col,cell in enumerate(row['cells'])])
    return output,columns,headers


def summarized_table(result,report,mapping):
    groups=result.get('groups')
    keys=result.get('group_by')
    metric=result.get('measure')
    if not isinstance(groups,list) or not isinstance(keys,list) or any(not isinstance(key,str) for key in keys) or len(keys)!=len(set(keys)) or metric is not None and not isinstance(metric,str):
        raise ValueError('Invalid summarized schema')
    output=[[key+' · group key' for key in keys]+['Metric column','Group rows','Blank measure','Ignored nonnumeric','Numeric count','Sum','Min','Max','Mean','Mean rounded']]
    for index,group in enumerate(groups):
        if not isinstance(group,dict) or set(group)!={'keys','rows','blank_measure','ignored_non_numeric','numeric'} or not isinstance(group['keys'],list) or len(group['keys'])!=len(keys):
            raise ValueError('Invalid summary group')
        values=[]
        for key,item in zip(keys,group['keys']):
            if not isinstance(item,dict) or set(item)!={'column','type','value'} or item['column']!=key:
                raise ValueError('Group key order/schema mismatch')
            values.append(report.typed({'type':item['type'],'value':item['value']},'groups/'+str(index)+'/'+key))
        values += [metric,count(group['rows'],'group rows'),count(group['blank_measure'],'blank measure'),count(group['ignored_non_numeric'],'ignored nonnumeric')]
        numeric=group['numeric']
        if (numeric is None)!=(metric is None):
            raise ValueError('Summary measure/statistics mismatch')
        if numeric is None:
            if metric is not None:
                raise ValueError('Summary metric lacks numeric statistics')
            values += [None]*6
        else:
            if not isinstance(numeric,dict) or set(numeric)!={'count','sum','min','max','mean','mean_rounded'} or type(numeric['mean_rounded']) is not bool:
                raise ValueError('Invalid summary numeric statistics')
            values += [count(numeric['count'],'numeric count')]+[report.number(numeric[key],'groups/'+str(index)+'/'+key) for key in ('sum','min','max','mean')]+[numeric['mean_rounded']]
        output.append(values)
    report.warnings.append(['source lineage','Aggregated JSON does not contain contributing source-row IDs; source range/count and available query are retained',None])
    return output,keys+([metric] if metric is not None and metric not in keys else []),None


def described_table(result,report,mapping):
    columns=result.get('columns')
    if not isinstance(columns,list) or not columns:
        raise ValueError('Invalid described columns')
    output=[['Metric column','Statistic','Status','Value','Rounded','Probability','ddof','Numeric count','Missing omitted','Nonnumeric omitted']]
    identifiers=[]
    for column in columns:
        _append_descriptive_column(column, report, output, identifiers)
    report.warnings.append(['source lineage','Descriptive JSON does not contain contributing source-row IDs; source range/count and available query are retained',None])
    return output,identifiers,None


def _append_descriptive_column(column, report, output, identifiers):
    """Validate and export one column with its own counts and identifier."""
    if not isinstance(column,dict) or not isinstance(column.get('column'),str) or column['column'] in identifiers:
        raise ValueError('Invalid described column entry')
    identifier=column['column']
    identifiers.append(identifier)
    numeric_count=count(column.get('count'),'numeric count')
    missing=count(column.get('missing_omitted'),'missing omitted')
    ignored=count(column.get('non_numeric_omitted'),'nonnumeric omitted')
    def append(name,metric,status,probability=None,ddof=None):
        if metric is not None and (not isinstance(metric,dict) or set(metric)!={'value','rounded'} or type(metric['rounded']) is not bool):
            raise ValueError('Invalid descriptive metric object')
        if metric is not None and metric['value'] is None:
            raise ValueError('Descriptive numeric metric cannot be null inside a value object')
        output.append([identifier,name,status,None if metric is None else report.number(metric['value'],identifier+'/'+name),
                       None if metric is None else metric['rounded'],probability,ddof,numeric_count,missing,ignored])
    status=column.get('status')
    if status not in ('ok','insufficient_numeric_samples'):
        raise ValueError('Invalid descriptive status')
    for name in ('mean','median'):
        if name not in column:
            raise ValueError('Missing descriptive metric')
        append(name,column[name],status)
    quantiles=column.get('quantiles')
    variances=column.get('variance')
    if not isinstance(quantiles,list) or len(quantiles)>21 or not isinstance(variances,dict) or set(variances)-{'sample','population'}:
        raise ValueError('Invalid quantile/variance schema')
    for metric in quantiles:
        if not isinstance(metric,dict) or set(metric)!={'probability','value','rounded'}:
            raise ValueError('Invalid quantile record')
        append('quantile',{'value':metric['value'],'rounded':metric['rounded']},status,report.number(metric['probability'],'probability'))
    for mode,metrics in variances.items():
        if not isinstance(metrics,dict) or set(metrics)!={'status','ddof','variance','standard_deviation'} or metrics['status'] not in (
            'ok','insufficient_numeric_samples') or type(metrics['ddof']) is not int or metrics['ddof']!=(1 if mode=='sample' else 0):
            raise ValueError('Invalid variance record')
        for name in ('variance','standard_deviation'):
            append(mode+'_'+name,metrics[name],metrics['status'],ddof=metrics['ddof'])


def management_table(result,report,mapping):
    if result.get('schema_version')!='management_wide_v1' or not isinstance(result.get('rows'),list) or not isinstance(result.get('columns'),list):
        raise ValueError('Unknown management-wide schema version')
    for identifier in result.get('columns',[]):
        parts=json.loads(identifier) if isinstance(identifier,str) else None
        if not isinstance(parts,list) or not all(isinstance(part,str) for part in parts) or not (
            len(parts)==2 and parts[0] in ('dimension','quality') or
            len(parts)==3 and parts[0]=='metric' and parts[2] in ('actual','target','achievement','gap')):
            raise ValueError('Management column IDs must be reversible known role arrays')
    if not isinstance(result.get('headers'),list):
        raise ValueError('Management-wide headers must be a list')
    translated=[]
    for index,row in enumerate(result['rows'],1):
        if not isinstance(row,dict) or set(row)!={'row_id','cells','source_rows','quality_flags'} or row['row_id']!=index or not isinstance(
            row['source_rows'],list) or not isinstance(row['quality_flags'],list):
            raise ValueError('Invalid management-wide row')
        if any(type(number) is not int or number<1 for number in row['source_rows']) or any(not isinstance(flag,str) for flag in row['quality_flags']):
            raise ValueError('Invalid management-wide lineage/quality flags')
        translated.append({'source_row':index,'cells':row['cells']})
        if row['quality_flags']:
            report.warnings.append(['report row '+str(index),'Management quality diagnostics',json.dumps(row['quality_flags'],ensure_ascii=False)])
    proxy={**result,'rows':translated}
    table,identifiers,headers=selected_table(proxy,report,mapping)
    # Display clean management labels; reversible IDs remain in Columns/Metadata.
    table=[row[1:] for row in table]
    table[0]=[report.typed(header,'management header') for header in headers]
    return table,identifiers,headers


def daily_table(result,report,mapping):
    if result.get('schema_version')!='daily_summary_v1':
        raise ValueError('Unknown daily-summary schema')
    return management_table({**result,'schema_version':'management_wide_v1'},report,mapping)


def management_audit_tables(result,report,table_name="Wide"):
    dictionary=result.get('metric_dictionary')
    validations=result.get('validation')
    lineage=result.get('lineage')
    if not isinstance(dictionary,list) or not isinstance(validations,list) or not isinstance(lineage,list):
        raise ValueError('Management report needs dictionary, validation and lineage lists')
    definitions=[['Metric ID','Label','Unit','Kind','Time basis','Aggregation','Additive dimensions','Reduction dimensions','Numerator','Denominator','Scale','Definition version']]
    for item in dictionary:
        if not isinstance(item,dict) or any(not isinstance(item.get(field),str) for field in ('metric_id','label','unit','kind','time_basis','aggregation')):
            raise ValueError('Invalid management dictionary')
        definitions.append([item['metric_id'],item['label'],item['unit'],item['kind'],item['time_basis'],item['aggregation'],
                            json.dumps(item.get('additive_dimensions',[])),json.dumps(item.get('reduction_dimensions',[])),
                            item.get('numerator'),item.get('denominator'),report.number(item.get('scale'),'metric scale'),result.get('definition_version')])
    checks=[['Check','Status','Detail']]
    for item in validations:
        if not isinstance(item,dict) or set(item)!={'check','status','detail'} or item['status'] not in ('pass','warning') or not isinstance(item['check'],str) or not isinstance(item['detail'],str):
            raise ValueError('Invalid management validation record')
        checks.append([item['check'],item['status'],item['detail']])
    sources=[['Report row ID',table_name+' Excel row','Source file','Source sheet','Source row','Metric ID']]
    for item in lineage:
        if not isinstance(item,dict) or set(item)!={'output_row','source_file','sheet','source_row','metric_id'}:
            raise ValueError('Invalid management lineage record')
        row=count(item['output_row'],'lineage output_row')
        source_row=count(item['source_row'],'lineage source_row')
        if not 1<=row<=result['output_rows'] or not source_row or any(not isinstance(item[field],str) for field in ('source_file','sheet','metric_id')):
            raise ValueError('Management lineage points outside output')
        sources.append([row,row+1,item['source_file'],item['sheet'],source_row,item['metric_id']])
    return [report.sheet('Definitions',definitions),report.sheet('Validation',checks),report.sheet('Lineage',sources)]


def export_result(result,output,readable=True):
    if not isinstance(result,dict) or result.get('status') not in ('selected','summarized','described','management_wide','daily_summary'):
        raise ValueError('Supported result statuses: selected, summarized, described, management_wide_v1, daily_summary_v1; unknown schemas are refused')
    if not isinstance(result.get('sheet'),str) or not isinstance(result.get('range'),str):
        raise ValueError('A native source sheet and range are required')
    report=Report()
    mapping=source_columns(result)
    convert={'selected':selected_table,'summarized':summarized_table,'described':described_table,'management_wide':management_table,'daily_summary':daily_table}[result['status']]
    data,identifiers,headers=convert(result,report,mapping)
    column_rows=columns_table(mapping,identifiers,headers,report)
    if result.get('unverified_formula_caches',0):
        report.warnings.append(['formula caches','Source used unverified formula caches; export does not recalculate them',str(result['unverified_formula_caches'])])
    if 'requested_query' not in result:
        report.warnings.append(['query provenance','Input JSON contains no complete requested query; none was reconstructed',None])
    snapshot=json.dumps(result,ensure_ascii=False,allow_nan=False,default=str)
    if len(snapshot.encode('utf-8'))>MAX_INPUT_BYTES:
        raise ValueError('Source result snapshot exceeds 16 MiB report budget')
    metadata=[['Section','Part','JSON/text'],['result_status',1,result['status']],
              ['numeric_policy',1,'Explicit numeric fields only; >15 significant digits/out-of-range values are exact text; text identifiers never coerced'],
              ['formula_policy',1,'All output cells are literal values; no input text is evaluated as a formula'],
              ['display_labels',1,'Joined path labels are display only; Columns and source JSON retain structured identity']]
    metadata += [['source_json',index+1,snapshot[start:start+30000]] for index,start in enumerate(range(0,len(snapshot),30000))]
    warning_rows=[['Location','Issue','Original value']]+(report.warnings or [['Export', 'No export warnings', None]])
    sheets = [
        report.sheet('Wide' if result['status'] == 'management_wide' else 'Daily' if result['status'] == 'daily_summary' else 'Results', data),
        report.sheet('Columns', column_rows),
        report.sheet('Metadata', metadata),
        report.sheet('Warnings', warning_rows),
    ]
    if result['status'] in ('management_wide','daily_summary'):
        sheets += management_audit_tables(result,report,'Daily' if result['status']=='daily_summary' else 'Wide')
    preset=None
    if readable:
        preset={'preset':'readable','sheets':{sheet['name']:{'header_rows':'1','wrap_text':sheet['name'] in ('Metadata','Warnings'),
                    'column_widths':{'A':24}} for sheet in sheets}}
        if result['status']=='management_wide':
            preset['sheets']['Validation']['category_columns']=['B']
            widths={}
            for index,identifier in enumerate(result['columns'],1):
                parts=json.loads(identifier)
                widths[column_name(index)]=24 if parts[:2]==['dimension','institution'] else 32 if parts[0]=='quality' else 20
            preset['sheets']['Wide']['column_widths']=widths
            preset['sheets']['Metadata']['column_widths']={'A':24,'B':10,'C':80}
            preset['sheets']['Validation']['column_widths']={'A':30,'B':12,'C':80}
            preset['sheets']['Definitions']['column_widths']={'A':24,'B':30,'C':12,'D':12,'E':20,'F':16}
            preset['sheets']['Lineage']['column_widths']={'A':16,'B':16,'C':40,'D':20,'E':16,'F':24}
            row_dimensions=result.get('requested_query',{}).get('row_dimensions',[])
            if 'institution' in row_dimensions:
                preset['sheets']['Wide']['category_columns']=[column_name(row_dimensions.index('institution')+1)]
    book=Workbook.create({'sheets':sheets},appearance=preset)
    sha256=book._save_for_delivery(output)
    return {'status':'exported','source_status':result['status'],**book.publication,'output':str(output),
            'sha256':sha256,'data_rows':len(data)-1,'warning_count':len(report.warnings),'total_cells':report.count,
            'appearance':book.appearance_report,'formulas_created':0}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input')
    parser.add_argument('output')
    parser.add_argument('--plain',action='store_true')
    parser.add_argument('--data-only', action='store_true', help='Explicitly request a separate static analysis report without source formatting')
    args=parser.parse_args()
    from xlsx_delivery import finish_delivery, validate_cli_paths, write_failure
    try:
        validate_cli_paths(args)
        data = read_spec(args.input, max_bytes=MAX_INPUT_BYTES)
        if (isinstance(data, dict) and data.get('status') == 'selected' and 'requested_query' in data
                and data.get('analysis') != 'rank_share' and not data.get('input_schema') and not args.data_only):
            from xlsx_format_guard import FormatError
            raise FormatError('Row JSON lacks the source styles. Apply the query to the original XLSX with --rows or --sort. Only separate static reports use --data-only')
        result = export_result(data, args.output, not args.plain)
        finish_delivery(result, args.output, [args.input])
        print(json.dumps(result,ensure_ascii=False))
        return 3 if result['business_cleanup_complete'] is False else 0
    except (ValueError,OSError,LookupError,DecimalException,ET.ParseError,zipfile.BadZipFile) as exc:
        print(json.dumps(write_failure(exc, args.output), ensure_ascii=False))
        return 1


def _page_cells(group, keys, metrics, row, report):
    from xml.sax.saxutils import escape
    if (list(group['key']) != keys or list(group['values']) != metrics
            or type(group['row_count']) is not int or group['row_count'] <= 0):
        raise ValueError('Inconsistent calculation group')
    cells = []
    for index, field in enumerate(keys + metrics, 1):
        ref = column_name(index) + str(row)
        if field in keys:
            value = group['key'][field]
            if value is not None and type(value) not in (str, int, bool):
                raise ValueError('Invalid group key')
        else:
            item = group['values'][field]
            if not isinstance(item, dict) or set(item) != {'raw', 'display'}:
                raise ValueError('Invalid metric')
            value = report.number(item['raw'], ref)
        if value is None:
            continue
        if isinstance(value, Decimal):
            cells.append(f'<c r="{ref}"><v>{value}</v></c>')
        elif isinstance(value, bool):
            cells.append(f'<c r="{ref}" t="b"><v>{int(value)}</v></c>')
        else:
            text = str(value)
            if re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]', text):
                raise ValueError('Invalid XML text')
            text = re.sub(r'_(?=x[0-9a-fA-F]{4}_)', '_x005F_', escape(text)).replace('\r', '&#13;')
            cells.append(f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{text}</t></is></c>')
    if not cells:
        raise ValueError('Empty calculation group')
    return (f'<row r="{row}">' + ''.join(cells) + '</row>').encode()


def _difference_rows(stream, summary):
    """Validate diagnostic rows and map them to an explicitly labelled, non-posting register."""
    from collections import Counter
    from decimal import localcontext
    from tabular_differences import KINDS
    from tabular_pages import parse
    from tabular_compute_query import decimal_value, require
    sources = summary['sources']
    totals = summary['totals']
    left, right = sources['left'], sources['right']
    names = left['key_fields']
    require(1 <= len(names) == len(right['key_fields']) <= 16, 'Invalid difference keys')
    columns = [f'业务键{i}（{a} / {b}）' for i, (a, b) in enumerate(zip(names, right['key_fields']), 1)]
    provenance = {prefix+key: source[field] for source, prefix in ((left, '左表'), (right, '右表'))
                  for key, field in [('文件', 'file'), ('工作表', 'sheet')]}
    counts = Counter()
    last = {'left': 0, 'right': 0}
    balance = Decimal(0)
    for side in last:
        source = sources[side]
        require(source['row_count'] == totals[side+'_rows'] == totals['matched_rows'] + totals[side+'_only']
                + totals['duplicate_'+side] + totals['ambiguous_'+side], 'Unbalanced difference coverage')
    with localcontext() as ctx:
        ctx.prec = 4096
        for data in stream:
            item = parse(data)
            kind = item['kind']
            require(kind in KINDS and isinstance(item['keys'], list) and len(item['keys']) == len(columns), 'Invalid difference row')
            counts[kind] += 1
            amounts = {}
            for side in last:
                physical, value = item[side+'_row'], item[side+'_amount']
                present = kind in ('amount_mismatch', side+'_only', 'duplicate_'+side, 'ambiguous_'+side)
                if present:
                    start = sources[side]['header_rows'][1]
                    require(type(physical) is int and start < physical <= start+sources[side]['row_count'], 'Invalid difference row position')
                    if side == 'left' or kind != 'amount_mismatch':
                        require(physical > last[side], 'Repeated or unordered source row')
                        last[side] = physical
                    amounts[side] = decimal_value(value)
                else:
                    require(physical is None and value is None, 'Unexpected unmatched operand')
            if kind == 'amount_mismatch':
                delta = amounts['left']-amounts['right']
                require(delta and delta == Decimal(item['difference']), 'Invalid difference amount')
                balance += delta
            else:
                require(item['difference'] is None, 'Unmatched row must not have an inferred difference')
            key = {'差异类型': KINDS[kind], **dict(zip(columns, item['keys'])), **provenance,
                   '左表原行': item['left_row'], '右表原行': item['right_row']}
            values = {name: dict(raw=item[field], display=item[field]) for name, field in
                      [('左表金额', 'left_amount'), ('右表金额', 'right_amount'), ('差额（左减右）', 'difference')]}
            yield dict(key=key, values=values, row_count=1)
        require(all(counts[k] == totals[k] for k in KINDS) and counts['amount_mismatch'] <= totals['matched_rows'], 'Difference counts do not match')
        require(balance == Decimal(totals['amount_difference']) == Decimal(totals['matched_left_total'])-Decimal(totals['matched_right_total']),
                'Difference totals do not match')
    if not summary['group_count']:
        yield dict(key={'核对结果': '未发现差异', **provenance}, values={'匹配笔数': dict(raw=totals['matched_rows'], display='')}, row_count=1)


def _ledger_rows(stream, summary):
    """Bind every physical detail row to the declared side, workbook, range and metric."""
    from tabular_pages import parse
    from tabular_result_input import bare_name
    from tabular_compute_query import require
    plans, totals, sources = summary['ledgers'], summary['totals'], summary['sources']
    require(1 <= len(plans) == len(totals) <= 8 and 1 <= len(sources) <= 8, 'Invalid ledger scope')
    for name, meta in sources.items():
        require(bare_name(name) == name and re.fullmatch('[a-f0-9]{64}', meta['sha256']), 'Invalid workbook digest')
    kinds = {'invalid_key': '业务键或流水键无效', 'duplicate_key': '业务键或流水键重复', 'missing_in_total': '总账缺失',
             'missing_in_parts': '分账缺失', 'missing_amount': '金额缺失', 'amount_mismatch': '金额不符'}
    counts = [0]*len(plans)
    for data in stream:
        item = parse(data)
        number, side, source = item['ledger'], item['side'], item['source']
        require(type(number) is int and 1 <= number <= len(plans) and side in ('total', 'parts'), 'Invalid ledger side')
        plan = plans[number-1]
        refs = [plan['total']] if side == 'total' else plan['parts']
        physical = source.pop('row')
        name = source.get('file', next(iter(sources)) if len(sources) == 1 else None)
        require(source in refs and name in sources, 'Unexpected ledger source')
        bounds = re.fullmatch(r'[A-Z]+([1-9][0-9]*):[A-Z]+([1-9][0-9]*)', source['range'])
        require(bounds and type(physical) is int and int(bounds[1]) < physical <= int(bounds[2]), 'Invalid ledger row')
        counts[number-1] += 1
        reasons = item['reasons']
        require(reasons and item['kind'] == reasons[0] and all(reason in kinds for reason in reasons), 'Invalid ledger discrepancy')
        require(isinstance(item['key'], list) and len(item['key']) == len(plan['keys']), 'Invalid ledger key')
        split = plan.get('cardinality') == ('one_to_many' if side == 'parts' else 'many_to_one')
        if split:
            require(isinstance(item['line'], list) and len(item['line']) == len(plan['line_keys']), 'Invalid ledger line')
        else:
            require(item['line'] is None, 'Unexpected ledger line')
        require((item['difference'] is not None) == ('amount_mismatch' in reasons), 'Invalid group difference')
        key = {'核对组': number, '差异类型': '、'.join(kinds[reason] for reason in reasons), '账别': '总账' if side == 'total' else '分账',
               '来源文件': name, '工作表': source['sheet'], '区域': source['range'], '原行号': physical,
               '业务键': json.dumps(item['key'], ensure_ascii=False), '流水键': json.dumps(item['line'], ensure_ascii=False) if item['line'] else '',
               '金额列': source['column']}
        values = {title: dict(raw=item[field], display='') for title, field in [('原行金额', 'amount'), ('组差额（同组勿累加）', 'difference')]}
        yield dict(key=key, values=values, row_count=1, physical_id=[number, name, source, physical])
    require(counts == [item['difference_rows'] for item in totals] and sum(item['matched'] for item in totals) == summary['matched_rows'],
            'Ledger counts do not match')
    if not summary['group_count']:
        yield dict(key={'核对结果': '未发现差异'}, values={'匹配业务键数': dict(raw=summary['matched_rows'], display='')}, row_count=1)


def _page_payload(stream, summary, args):
    from tabular_pages import DIFF_RESULT, LEDGER_RESULT
    from tabular_result_input import require_handoff
    from xlsx_et_selection import calculation_scope
    differences = summary['schema_version'] in (DIFF_RESULT, LEDGER_RESULT)
    if differences != bool(args.from_differences):
        raise ValueError('Use --from-differences exclusively for a difference register')
    if (summary.get('status') != 'ok' or summary.get('partial') is not False or summary.get('truncated') or summary.get('has_more')
            or summary.get('display_scales') or summary.get('display_decimals') or not 0 <= summary['group_count'] < 1048576
            or not summary['sources'] or 'pivot' in summary
            or any(s.get('status') != 'ok' or s.get('formula_caches_used') for s in summary['sources'].values())):
        raise ValueError('Expected complete unscaled calculation data')
    if summary['schema_version'] == LEDGER_RESULT:
        if (summary.get('safe_for_automatic_handoff') is not False or summary.get('review_required') is not True
                or summary.get('review_reasons') != ['ledger_difference_report_only']):
            raise ValueError('Invalid ledger report scope')
        return _write_pages(stream, summary, args), []
    regions = calculation_scope(summary['sources'])
    if differences:
        if (summary.get('safe_for_automatic_handoff') is not False or summary.get('review_required') is not True
                or summary.get('review_reasons') != ['difference_report_only'] or set(summary['sources']) != {'left', 'right'}):
            raise ValueError('Invalid difference report scope')
    else:
        require_handoff(summary)
        if (not summary['group_count'] or summary.get('safe_for_automatic_handoff') is not True
                or summary['reconciliation']['groups_checked'] < summary['group_count'] or summary['reconciliation']['status'] != 'balanced'):
            raise ValueError('Incomplete calculation groups')
        for scope in [summary['group_integrity'], *summary['metric_integrity'].values()]:
            if scope['status'] != 'complete' or scope.get('reasons') or scope.get('affected_cell_examples'):
                raise ValueError('Unverified calculation operands')
    return _write_pages(stream, summary, args), regions


def _write_pages(stream, summary, args):
    import hashlib
    import io
    from itertools import chain
    from tabular_pages import parse
    from tabular_store import workspace
    from xlsx_ai_notice import apply_notice, normalize_options
    from tabular_pages import LEDGER_RESULT
    renderer = _ledger_rows if summary['schema_version'] == LEDGER_RESULT else _difference_rows
    records = renderer(stream, summary) if args.from_differences else map(parse, stream)
    first = next(records)
    keys, metrics = list(first['key']), list(first['values'])
    names = keys + metrics
    if not metrics or len(names) > 16384 or len(set(names)) != len(names) or not all(isinstance(n, str) and n.strip() for n in names):
        raise ValueError('Invalid calculation columns')
    cells = {column_name(i)+'1': {'value': field} for i, field in enumerate(names, 1)}
    sheet = args.result_sheet or ('差异复核清单' if args.from_differences else '统计结果')
    book = Workbook.create({'sheets': [dict(name=sheet, cells=cells)]})
    notice = apply_notice(book, normalize_options(args.ai_notice, None))
    part = book.sheets[sheet]
    before, after = book.parts[part].split(b'</sheetData>')
    buf = io.BytesIO()
    digest = hashlib.sha256(before)
    membership = warnings = 0
    report = Report()
    with workspace() as db, zipfile.ZipFile(buf, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        db.execute('CREATE TABLE seen (identity BLOB PRIMARY KEY) WITHOUT ROWID')
        for path, data in book.parts.items():
            if path != part:
                archive.writestr(path, data)
        with archive.open(part, 'w') as out:
            out.write(before)
            for row, group in enumerate(chain([first], records), 2):
                identity = group['physical_id'] if summary['schema_version'] == LEDGER_RESULT and summary['group_count'] else group['key']
                identity = json.dumps(identity, sort_keys=True).encode()
                if not db.execute('INSERT OR IGNORE INTO seen VALUES (?)', (identity,)).rowcount:
                    raise ValueError('Duplicate group key')
                data = _page_cells(group, keys, metrics, row, report)
                membership += group['row_count']
                warnings += len(report.warnings)
                report.warnings.clear()
                digest.update(data)
                out.write(data)
                if buf.tell() > 64*1024**2:
                    raise ValueError('Compressed workbook exceeds 64 MiB')
            tail = b'</sheetData>'+after
            digest.update(tail)
            out.write(tail)
    if args.from_differences:
        if membership != max(1, summary['group_count']):
            raise ValueError('Difference row count mismatch')
    elif membership > summary['matched_rows'] or (summary['reconciliation']['groups_checked'] == summary['group_count'] and membership != summary['matched_rows']):
        raise ValueError('Group membership mismatch')
    with zipfile.ZipFile(buf) as archive, archive.open(part) as source:
        check = hashlib.sha256()
        for chunk in iter(lambda: source.read(65536), b''):
            check.update(chunk)
        if check.digest() != digest.digest() or any(
                archive.read(path) != data for path, data in book.parts.items() if path != part):
            raise ValueError('Calculation serialization mismatch')
    return buf.getvalue(), notice, warnings


def _publish_pages(args, name, output):
    from tabular_pages import verified_pages
    from xlsx_delivery import unused_output, publish_output_bytes, finish_delivery
    if (not output.lower().endswith('.xlsx') or args.edit or args.pivot_result or args.metric_scale
            or args.metric_unit or args.ai_notice_cell or not args.ai_notice):
        raise ValueError('Paged results require a new unscaled XLSX and --ai-notice')
    unused_output(output, [name])
    with verified_pages(name, args.expected_sha256) as (summary, stream):
        (payload, notice, warnings), regions = _page_payload(stream, summary, args)
    result = publish_output_bytes(output, payload)
    result.update(status='success', output=output, verification='written_package_passed', sha256=result['published_sha256'],
                  task_status='no_intermediates', business_content_verified=True, ai_notice=notice,
                  content_summary=dict(source_data_rows=summary['group_count'], matched_rows=summary['matched_rows']),
                  et_transfer=dict(group_count=summary['group_count'], exact_text_metrics=warnings, verified_regions=regions,
                                   sha256=args.expected_sha256, result_layout='groups'))
    if args.from_differences:
        result['et_transfer'].update(result_layout='differences', review_required=True, safe_for_automatic_handoff=False)
    return finish_delivery(result, output, [name])


def publish_groups(args):
    """Publish a digest-bound groups result through the verified native writer."""
    from decimal import localcontext
    from types import SimpleNamespace
    from tabular_result_input import RESULT_SCHEMA, bare_name, require_handoff, unique_object
    from xlsx_delivery import unused_output
    from xlsx_et_create import publish_values
    from xlsx_workflow_runtime import snapshot

    name = bare_name(args.from_compute)
    output = bare_name(args.output)
    if name.endswith('.jsonl'):
        return _publish_pages(args, name, output)
    if not output.lower().endswith('.xlsx') or not name.lower().endswith('.json'):
        raise ValueError('Use a calculation JSON and a new XLSX filename')
    unused_output(output, [name])
    raw, digest = snapshot(name)
    if digest != args.expected_sha256 or len(raw) > MAX_INPUT_BYTES or Path(name).lstat().st_nlink != 1:
        raise ValueError('Use the original bounded calculation file and its SHA-256')
    result = json.loads(raw.decode('utf-8'), object_pairs_hook=unique_object, parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Nonfinite input')))
    if (not isinstance(result, dict) or result.get('schema_version') != RESULT_SCHEMA or result.get('status') != 'ok'
            or result.get('partial') is not False or result.get('truncated') or result.get('has_more')):
        raise ValueError('Expected complete calculation data')
    require_handoff(result)
    sources = result.get('sources')
    if not isinstance(sources, dict) or not sources or any(not isinstance(s, dict) or s.get('status') != 'ok'
                                                        or s.get('formula_caches_used') for s in sources.values()):
        raise ValueError('Incomplete calculation sources or unverified formula caches')
    from xlsx_et_selection import calculation_scope
    verified_regions = calculation_scope(sources)
    if 'metric_integrity' in result and 'pivot' in result and 'pivot_integrity' not in result:
        raise ValueError('Missing pivot integrity evidence')
    for key in ('metric_integrity', 'pivot_integrity', 'group_integrity'):
        if key in result:
            entry = result[key]
            if not isinstance(entry, dict) or not entry:
                raise ValueError('Invalid calculation integrity evidence')
            for scope in entry.values() if key == 'metric_integrity' else [entry]:
                if not isinstance(scope, dict) or scope.get('status') != 'complete' or scope.get('reasons') or scope.get('affected_cell_examples'):
                    raise ValueError('Unverified calculation metric or pivot')
    groups = _result_groups(result, args)
    if (not isinstance(groups, list) or not groups or type(result.get('group_count')) is not int
            or (not args.pivot_result and len(groups) != result['group_count']) or not isinstance(groups[0], dict)):
        raise ValueError('Missing or inconsistent calculation groups')
    if not isinstance(groups[0].get('key'), dict) or not isinstance(groups[0].get('values'), dict):
        raise ValueError('Invalid group keys or measures')
    keys = list(groups[0].get('key', {}))
    metrics = list(groups[0].get('values', {}))
    names = keys + metrics
    if (not metrics or len(names) != len(set(names)) or not all(isinstance(k, str) and k.strip() for k in names)
            or (len(groups) + 1) * len(names) > MAX_CELLS):
        raise ValueError('Expected distinct bounded group keys and numeric metrics')
    scales = {}
    for field, factor in args.metric_scale or []:
        if field not in metrics or field in scales or not re.fullmatch(r'0[.]0{0,11}1|10{0,12}', factor):
            raise ValueError('Use a unique metric and a positive power-of-ten scale')
        scales[field] = Decimal(factor)
    from xlsx_et_units import convert_cells, unit_spec
    units = {}
    for field, start, end in args.metric_unit or []:
        if field not in metrics or field in scales or field in units:
            raise ValueError('Unknown or repeated metric unit')
        units[field] = dict(from_unit=start, to_unit=end)
        unit_spec(field, units[field])
    places = {} if args.pivot_result else result.get('display_decimals', {})
    if not isinstance(places, dict) or not places.keys() <= set(metrics) or any(type(n) is not int or not 0 <= n <= 20 for n in places.values()):
        raise ValueError('Invalid metric display precision')
    display_scales = result.get('display_scales', {})
    if not isinstance(display_scales, dict) or not display_scales.keys() <= set(metrics):
        raise ValueError('Invalid display scales')
    for field, factor in display_scales.items():
        if field in units:
            _, numerator, denominator, _ = unit_spec(field, units[field])
            if (not isinstance(factor, str) or not re.fullmatch(r'[0-9]{1,12}(?:[.][0-9]{1,12})?', factor)
                    or Decimal(factor) * denominator != numerator):
                raise ValueError('Metric unit and display scale differ')
            continue
        if (not isinstance(factor, str) or not re.fullmatch(r'-?[0-9]{1,30}(?:[.][0-9]{1,30})?', factor)
                or field not in scales or scales[field] != Decimal(factor)):
            raise ValueError('Display scale differs from exported raw units. Supply matching --metric-scale FIELD FACTOR and include the unit in the aggregate name.')
    cells = {column_name(i) + '1': {'type': 'text', 'value': field} for i, field in enumerate(names, 1)}
    report = Report()
    seen = set()
    membership = 0
    for row, group in enumerate(groups, 2):
        if (not isinstance(group, dict) or not isinstance(group.get('key'), dict) or not isinstance(group.get('values'), dict)
                or set(group['key']) != set(keys) or set(group['values']) != set(metrics)
                or type(group.get('row_count')) is not int or group['row_count'] <= 0):
            raise ValueError('Inconsistent group dimensions, metrics or membership')
        membership += group['row_count']
        identity = json.dumps(group['key'], sort_keys=True)
        if identity in seen:
            raise ValueError('Ambiguous duplicate group key')
        seen.add(identity)
        for col, field in enumerate(names, 1):
            ref = column_name(col) + str(row)
            if field in keys:
                value = group['key'][field]
                if value is not None and not isinstance(value, (str, bool, int)):
                    raise ValueError('Expected scalar group key')
                if type(value) is int:
                    value = str(value)
            else:
                item = group['values'][field]
                if not isinstance(item, dict) or set(item) != {'raw', 'display'}:
                    raise ValueError('Expected numeric raw and display fields')
                value = item['raw']
                if value is not None:
                    if type(value) not in (int, str) or not re.fullmatch(r'-?[0-9]+(?:[.][0-9]+)?', str(value)):
                        raise ValueError('Invalid raw metric')
                    with localcontext() as context:
                        context.prec = len(str(value)) + 16
                        value = report.number(Decimal(value) * scales.get(field, 1), ref)
            if value is None:
                continue
            kind = 'number' if isinstance(value, Decimal) else 'boolean' if isinstance(value, bool) else 'text'
            cells[ref] = {'type': kind, 'value': value}
            if kind == 'number' and -12 <= value.as_tuple().exponent < 0:
                cells[ref]['custom_format_raw'] = '0.' + '0' * -value.as_tuple().exponent
        if not any(column_name(col) + str(row) in cells for col in range(1, len(names) + 1)):
            raise ValueError('Group has no writable values')
    if 'groups' in result and not args.pivot_result and (type(result.get('matched_rows')) is not int or membership > result['matched_rows']):
        raise ValueError('Calculation membership exceeds the matched input')
    if units:
        convert_cells(cells, units)
    for field, digits in places.items():
        col = column_name(names.index(field) + 1)
        pattern = '0' + ('.' + '0' * digits if digits else '')
        for row in range(2, len(groups) + 2):
            cell = cells.get(col + str(row))
            if cell:
                cell['custom_format_raw'] = pattern
    source = SimpleNamespace(cells={args.result_sheet or '统计结果': cells}, date1904=False, wps_input_schema=RESULT_SCHEMA, wps_source_status='ok')
    if verified_regions:
        source.verified_regions = verified_regions
    if args.edit:
        from xlsx_et_edit import fill_calculation
        return fill_calculation(args, source, digest, keys)
    receipt = publish_values(source, args, name, output, digest)
    receipt['et_transfer'].update(group_count=len(groups), exact_text_metrics=len(report.warnings), metric_scale=args.metric_scale or [],
                                  metric_unit=args.metric_unit or [], result_layout='pivot' if args.pivot_result else 'keyed' if 'by_key' in result else 'groups')
    return receipt


def _pivot_groups(result):
    """Flatten a validated pivot without filling absent intersections with zero."""
    matrix = result['pivot']
    if not isinstance(matrix, dict) or result.get('display_scales'):
        raise ValueError('Use a pivot without display scales')
    fields, axes, metrics = matrix['row_fields'], matrix['column_fields'], matrix['metrics']
    columns, rows = matrix['columns'], matrix['rows']
    if not all(isinstance(seq, list) and seq for seq in (fields, axes, metrics, columns, rows)):
        raise ValueError('Empty pivot matrix')
    if (not all(isinstance(label, str) and label.strip() for label in fields + axes + metrics)
            or len(set(fields + axes)) != len(fields + axes) or len(set(metrics)) != len(metrics)
            or len(rows) * len(columns) * len(metrics) > 100000):
        raise ValueError('Invalid pivot dimensions')
    headers = []
    for col in columns:
        if not isinstance(col, list) or len(col) != len(axes) or any(v is None or v == '' for v in col):
            raise ValueError('Invalid pivot column')
        headers.append([' / '.join([*map(str, col), field]) for field in metrics])
    if len(set(label for block in headers for label in block)) != len(columns) * len(metrics):
        raise ValueError('Ambiguous pivot headings')
    groups = []
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get('key'), list) or len(row['key']) != len(fields)
                or any(value is None or value == '' for value in row['key'])
                or not isinstance(row.get('cells'), list) or len(row['cells']) != len(columns)):
            raise ValueError('Incomplete pivot row')
        values = {}
        for names, block in zip(headers, row['cells']):
            if block is not None and (not isinstance(block, dict) or set(block) != set(metrics)):
                raise ValueError('Invalid pivot measures')
            for label, metric in zip(names, metrics):
                values[label] = {'raw': None, 'display': None} if block is None else block[metric]
        groups.append(dict(key=dict(zip(fields, row['key'])), values=values, row_count=1))
    return groups


def _result_groups(result, args):
    """Require explicit pivot selection, or preserve keyed identities exactly."""
    from tabular_result_input import encode_key
    if bool(args.pivot_result) != ('pivot' in result):
        raise ValueError('Only select --pivot-result for a pivot calculation')
    if args.pivot_result:
        return _pivot_groups(result)
    if 'by_key' not in result:
        return result.get('groups')
    keys = result.get('key_fields')
    index = result['by_key']
    if ('groups' in result or not isinstance(keys, list) or not keys or len(set(keys)) != len(keys)
            or not isinstance(index, dict) or len(index) > 10000):
        raise ValueError('Invalid keyed result')
    groups = []
    for raw, record in index.items():
        values = json.loads(raw)
        if (not isinstance(values, list) or len(values) != len(keys) or encode_key(values) != raw
                or not all(isinstance(v, str) and v.strip() for v in values) or not isinstance(record, dict)):
            raise ValueError('Invalid keyed identity')
        groups.append(dict(key=dict(zip(keys, values)), values=record['values'], row_count=1))
    return groups


if __name__ == '__main__':
    sys.exit(main())
