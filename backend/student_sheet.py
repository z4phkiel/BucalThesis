"""The Masterlist's spreadsheet: one column per enrollment form field, one student per row.

The layout only; sheet.py writes and reads it. write_sheet() makes the template and the export; read_sheet() turns an
uploaded .xlsx or .csv back into rows shaped like a submitted Enrollment Form, which routes.py checks and saves.
"""
from backend.sheet import Sheet, SheetError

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

MASTERLIST = Sheet('Masterlist', 'students', COLUMNS, CHOICES, text=TEXT, dates=DATES, multi=MULTI_CHOICE)


def write_sheet(students):
    """The .xlsx file's bytes: a header row, then one row per student (any objects with the Enrollment fields).
    No students gives the blank template."""
    return MASTERLIST.write(students)


def read_sheet(filename, data, options):
    """[(row number, form values)] for each student in an uploaded file, as the Enrollment Form would send them.
    options: field -> allowed names, for the multi-choice fields."""
    return MASTERLIST.read(filename, data, options)
