"""The Masterlist's spreadsheet: one column per enrollment form field, one student per row.

Plain openpyxl and csv, with no Flask or database. write_sheet() makes the template and the export; read_sheet() turns
an uploaded .xlsx or .csv back into rows shaped like a submitted Enrollment Form, which routes.py checks and saves.
"""
import csv
import io
from datetime import date, datetime

import openpyxl
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from werkzeug.datastructures import MultiDict

# Enrollment field -> header, in the paper form's order. The sheet keeps its own headers (copied from the form's
# labels), so renaming a label on the form never stops a saved file from importing.
COLUMNS = {
    'school_year': 'School year',
    'grade_level': 'Grade level to enroll',
    'has_lrn': 'With LRN',
    'is_returning': 'Returning (Balik-Aral)',
    'psa_birth_cert_no': 'PSA Birth Certificate No.',
    'lrn_no': 'Learner Reference No.',
    'last_name': 'Last name',
    'first_name': 'First name',
    'middle_name': 'Middle name',
    'extension_name': 'Extension name',
    'birthdate': 'Birthdate',
    'birth_place': 'Place of birth',
    'sex': 'Sex',
    'mother_tongue': 'Mother tongue',
    'is_ip': 'Indigenous Peoples community',
    'ip_community': 'Indigenous Peoples community name',
    'is_4ps': '4Ps beneficiary',
    'four_ps_id_no': '4Ps Household ID',
    'is_lwd': 'Learner with disability',
    'disabilities': 'Disabilities',
    'current_house_no': 'Current house no.',
    'current_street_name': 'Current street name',
    'current_barangay': 'Current barangay',
    'current_municipality_city': 'Current municipality/city',
    'current_province': 'Current province',
    'current_country': 'Current country',
    'current_zip_code': 'Current zip code',
    'same_address': 'Same address',
    'perm_house_no': 'Permanent house no.',
    'perm_street_name': 'Permanent street name',
    'perm_barangay': 'Permanent barangay',
    'perm_municipality_city': 'Permanent municipality/city',
    'perm_province': 'Permanent province',
    'perm_country': 'Permanent country',
    'perm_zip_code': 'Permanent zip code',
    'father_last_name': "Father's last name",
    'father_first_name': "Father's first name",
    'father_middle_name': "Father's middle name",
    'father_contact_number': "Father's contact number",
    'mother_maiden_last_name': "Mother's last name",
    'mother_maiden_first_name': "Mother's first name",
    'mother_maiden_middle_name': "Mother's middle name",
    'mother_maiden_contact_number': "Mother's contact number",
    'legal_guardian_last_name': "Guardian's last name",
    'legal_guardian_first_name': "Guardian's first name",
    'legal_guardian_middle_name': "Guardian's middle name",
    'legal_guardian_contact_number': "Guardian's contact number",
    'last_grade_completed': 'Last grade level completed',
    'last_school_year_completed': 'Last school year completed',
    'last_school_attended': 'Last school attended',
    'school_id': 'School ID',
    'semester': 'Semester',
    'track': 'Track',
    'strand': 'Strand',
    'distance_learning_modalities': 'Distance learning modalities',
    'parent_guardian_name': 'Printed name of parent/guardian',
    'date_signed': 'Date signed',
}

# Answers as the form shows them: field -> {stored value: shown text}. The template gives these columns dropdowns.
YES_NO = {'yes': 'Yes', 'no': 'No'}
CHOICES = {
    'grade_level': {'Kindergarten': 'Kindergarten', **{f'Grade_{n}': f'Grade {n}' for n in range(1, 7)}},
    'has_lrn': YES_NO,
    'is_returning': YES_NO,
    'sex': {'male': 'Male', 'female': 'Female'},
    'is_ip': YES_NO,
    'is_4ps': YES_NO,
    'is_lwd': YES_NO,
    'same_address': YES_NO,
    'semester': {'first_semester': 'First semester', 'second_semester': 'Second semester'},
}
MULTI_CHOICE = ('disabilities', 'distance_learning_modalities')     # stored as "A, B", typed the same way
DATES = ('birthdate', 'date_signed')
# Typed as text, so Excel keeps leading zeros and doesn't turn a 12-digit LRN into 1.23457E+11
TEXT = ('school_year', 'psa_birth_cert_no', 'lrn_no', 'four_ps_id_no', 'current_zip_code', 'perm_zip_code',
        'father_contact_number', 'mother_maiden_contact_number', 'legal_guardian_contact_number',
        'last_grade_completed', 'last_school_year_completed', 'school_id')


class SheetError(ValueError):
    """A problem with the whole file. The message is shown to the user as it is."""


def write_sheet(students):
    """The .xlsx file's bytes: a header row, then one row per student (any objects with the Enrollment fields).
    No students gives the blank template."""
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = 'Masterlist'
    sheet.append(list(COLUMNS.values()))
    for student in students:
        sheet.append([CHOICES[field].get(value, value) if field in CHOICES else value
                      for field, value in ((field, getattr(student, field)) for field in COLUMNS)])
        for cell in sheet[sheet.max_row]:
            if cell.data_type == 'f':   # text that starts with "=" stays text, so opening the file never runs it
                cell.data_type = 's'

    for index, (field, header) in enumerate(COLUMNS.items(), 1):
        letter = get_column_letter(index)
        column = sheet.column_dimensions[letter]
        column.width = max(12, len(header) + 2)
        style = '@' if field in TEXT else 'yyyy-mm-dd' if field in DATES else None
        if style:
            column.number_format = style        # the column's style, so rows typed in later get it too
            for cell in sheet[letter][1:]:
                cell.number_format = style
        if field in CHOICES:
            dropdown = DataValidation(type='list', formula1='"' + ','.join(CHOICES[field].values()) + '"', allow_blank=True)
            dropdown.add(f'{letter}2:{letter}1048576')
            sheet.add_data_validation(dropdown)

    for cell in sheet[1]:
        cell.font = Font(bold=True)
    sheet.freeze_panes = 'A2'
    data = io.BytesIO()
    book.save(data)
    return data.getvalue()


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


def read_sheet(filename, data, options):
    """[(row number as the spreadsheet shows it, form values)] for each student in an uploaded file.
    Values come back as the Enrollment Form sends them, so validate_enrollment() checks them; an answer that matches
    no option passes through unchanged for it to report. options: field -> allowed names, for the multi-choice fields."""
    lines = file_lines(filename, data)
    header = [' '.join(cell_text(value).split()).lower() for value in (lines[0] if lines else [])]
    if not any(header):
        raise SheetError('The file has no students in it.')
    position = {}
    for index, name in enumerate(header):
        position.setdefault(name, index)
    missing = [label for label in COLUMNS.values() if label.lower() not in position]
    if missing:
        raise SheetError('These columns are missing: ' + ', '.join(missing) + '. Start from the Masterlist template.')

    stored = {field: {shown.lower(): value for value, shown in choices.items()} for field, choices in CHOICES.items()}
    named = {field: {name.lower(): name for name in names} for field, names in options.items()}
    rows = []
    for number, line in enumerate(lines[1:], 2):
        cells = {field: cell_text(line[position[label.lower()]]) if position[label.lower()] < len(line) else ''
                 for field, label in COLUMNS.items()}
        if not any(cells.values()):
            continue
        form = MultiDict()
        for field, text in cells.items():
            if field in MULTI_CHOICE:
                for part in filter(None, (part.strip() for part in text.split(','))):
                    form.add(field, named[field].get(part.lower(), part))
            else:
                form.add(field, stored[field].get(text.lower(), text) if field in stored else text)
        rows.append((number, form))
    if not rows:
        raise SheetError('The file has no students in it.')
    return rows
