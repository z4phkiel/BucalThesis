"""The spreadsheets the app makes and reads back (the Masterlist, Yearly Metrics): a header row, then one record per row.

Plain openpyxl and csv, with no Flask or database. A Sheet holds one spreadsheet's layout: write() makes its template
(no rows) and its export; read() turns an uploaded .xlsx or .csv back into rows shaped like a submitted form, which
routes.py checks and saves.
"""
import csv
import io
from datetime import date, datetime

import openpyxl
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from werkzeug.datastructures import MultiDict


class SheetError(ValueError):
    """A problem with the whole file. The message is shown to the user as it is."""


class Sheet:
    """title: the worksheet's name and the template's ("the Masterlist template"); noun: what one row is, plural
    ("students"). columns: field -> header, in order. choices: field -> {stored value: shown text}, which also gives
    the template dropdowns. text: columns typed as text; dates: date columns; multi: fields holding "A, B"."""

    def __init__(self, title, noun, columns, choices=None, text=(), dates=(), multi=()):
        self.title, self.noun, self.columns = title, noun, columns
        self.choices, self.text, self.dates, self.multi = choices or {}, text, dates, multi

    def write(self, rows):
        """The .xlsx file's bytes: the header row, then one row per object (read with getattr). No rows gives the
        blank template."""
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.title = self.title
        sheet.append(list(self.columns.values()))
        for row in rows:
            sheet.append([self.choices[field].get(value, value) if field in self.choices else value
                          for field, value in ((field, getattr(row, field)) for field in self.columns)])
            for cell in sheet[sheet.max_row]:
                if cell.data_type == 'f':   # text that starts with "=" stays text, so opening the file never runs it
                    cell.data_type = 's'

        for index, (field, header) in enumerate(self.columns.items(), 1):
            letter = get_column_letter(index)
            column = sheet.column_dimensions[letter]
            column.width = max(12, len(header) + 2)
            style = '@' if field in self.text else 'yyyy-mm-dd' if field in self.dates else None
            if style:
                column.number_format = style        # the column's style, so rows typed in later get it too
                for cell in sheet[letter][1:]:
                    cell.number_format = style
            if field in self.choices:
                dropdown = DataValidation(type='list', formula1='"' + ','.join(self.choices[field].values()) + '"',
                                          allow_blank=True)
                dropdown.add(f'{letter}2:{letter}1048576')
                sheet.add_data_validation(dropdown)

        for cell in sheet[1]:
            cell.font = Font(bold=True)
        sheet.freeze_panes = 'A2'
        data = io.BytesIO()
        book.save(data)
        return data.getvalue()

    def read(self, filename, data, options=None):
        """[(row number as the spreadsheet shows it, form values)] for each record in an uploaded file. A choice comes
        back as its stored value; an answer that matches no option passes through unchanged for the form's rules to
        report. options: field -> allowed names, for the multi fields."""
        options = options or {}
        lines = file_lines(filename, data)
        header = [' '.join(cell_text(value).split()).lower() for value in (lines[0] if lines else [])]
        if not any(header):
            raise SheetError(f'The file has no {self.noun} in it.')
        position = {}
        for index, name in enumerate(header):
            position.setdefault(name, index)
        missing = [label for label in self.columns.values() if label.lower() not in position]
        if missing:
            raise SheetError('These columns are missing: ' + ', '.join(missing) + f'. Start from the {self.title} template.')

        stored = {field: {shown.lower(): value for value, shown in choices.items()} for field, choices in self.choices.items()}
        named = {field: {name.lower(): name for name in options.get(field, ())} for field in self.multi}
        rows = []
        for number, line in enumerate(lines[1:], 2):
            cells = {field: cell_text(line[position[label.lower()]]) if position[label.lower()] < len(line) else ''
                     for field, label in self.columns.items()}
            if not any(cells.values()):
                continue
            form = MultiDict()
            for field, text in cells.items():
                if field in self.multi:
                    for part in filter(None, (part.strip() for part in text.split(','))):
                        form.add(field, named[field].get(part.lower(), part))
                else:
                    form.add(field, stored[field].get(text.lower(), text) if field in stored else text)
            rows.append((number, form))
        if not rows:
            raise SheetError(f'The file has no {self.noun} in it.')
        return rows


def cell_text(value):
    """A cell as the text a form field would hold. Excel gives numbers and dates; a CSV gives text."""
    if value is None:
        return ''
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def file_lines(filename, data):
    """The file's rows as lists of cell values, header first."""
    extension = filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
    if extension == 'xlsx':
        try:
            book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            return list(book.worksheets[0].iter_rows(values_only=True))
        except Exception:   # a damaged or renamed file can fail in many ways, none of them readable
            raise SheetError('The Excel file could not be read. Open it in Excel, save it as .xlsx and try again.')
    if extension == 'csv':
        try:
            text = data.decode('utf-8-sig')
        except UnicodeDecodeError:
            text = data.decode('cp1252', errors='replace')    # Excel's plain "CSV" option on Windows
        try:
            return list(csv.reader(io.StringIO(text)))
        except csv.Error:
            raise SheetError('The CSV file could not be read. Save it again as CSV and try again.')
    raise SheetError('Choose an .xlsx or .csv file.')
