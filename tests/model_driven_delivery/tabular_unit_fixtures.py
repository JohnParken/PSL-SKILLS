"""Build the 20 synthetic paired-sheet XLSX challenges with the project's pinned openpyxl."""
from datetime import datetime
import hashlib
import io
import json
from pathlib import Path
import sys
from zipfile import ZipFile

import openpyxl


def fixture(index):
    """Freeze ZIP and workbook times to reproduce the blind round's original bytes."""
    target = ['本期', '上期'][index % 2]
    field = ['采购金额', '合同金额（万元）', '结算金额（元）', '采购数量', '清洗数量'][index % 5]
    products = [('床笠', '个'), ('护理床', '床'), ('床垫', '张'), ('衣柜', '个'), ('折叠床', '床'), ('床头柜', '个')]
    book = openpyxl.Workbook()
    book.remove(book.active)
    book.properties.created = book.properties.modified = datetime(2026, 12, 17, 21, 51, 47)
    for title in ('上期', '本期'):
        page = book.create_sheet(title)
        page.append(['项目编号', '物品名称', '计量单位', field if title == target else '采购金额（亿元）'])
        for row, (product, unit) in enumerate(products):
            value = 0 if row == 3 else (index+2)*(row+3)+(0 if title == target else 1000)
            page.append([f'{index:02d}-{row}', product, unit, value])
    source = io.BytesIO()
    output = io.BytesIO()
    book.save(source)
    with ZipFile(source) as original, ZipFile(output, 'w') as frozen:
        for info in original.infolist():
            data = original.read(info)
            info.date_time = (2026, 12, 17, 13, 51, 46)
            frozen.writestr(info, data)
    return output.getvalue()


def generate(directory):
    """Only create a new directory and refuse files with a different hash."""
    keys = json.loads(Path(__file__).with_name('tabular_unit_cases.json').read_bytes())
    directory.mkdir()
    for index in range(20):
        name = f'物资核算{index+1:02d}.xlsx'
        data = fixture(index)
        if hashlib.sha256(data).hexdigest() != keys[name]['sha256']:
            raise ValueError(f'Different ZIP serialization for {name}')
        with (directory/name).open('xb') as output:
            output.write(data)


if __name__ == '__main__':
    generate(Path(sys.argv[1]))
