# Masterlist Import and Export Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Masterlist template download, .xlsx export, and .xlsx/.csv import with an Overwrite / Skip / Cancel window for duplicates, plus a "No signature" marker.

**Architecture:** A new pure module `backend/student_sheet.py` turns Enrollment rows into a workbook and a file back into form-shaped rows. `routes.py` checks each row with `validate_enrollment`, finds duplicates, and saves in one commit. The browser re-sends the same file with the duplicate choice; nothing is stored between steps.

**Tech Stack:** Flask, Flask-SQLAlchemy, openpyxl (installed), stdlib csv, Bootstrap 5 modal, plain JS.

**Spec:** `docs/superpowers/specs/2026-12-05-masterlist-import-export-design.md`

## Global Constraints

- No new dependencies. No `.xls`.
- Tests on in-memory SQLite only (harness as in `backend/tests/test_archives.py`), never the cloud database. Run with `py -m unittest backend.tests.<module>`.
- No commits unless the user asks (on branch `backup-2`, with the user's uncommitted Archives work in the tree: do not touch it).
- Existing Enrollment Form, Edit, Archive, Masterlist search/sort/pages must behave as before.
- No emojis or special characters in comments. Comments explain why, in the codebase's plain style.
- Add an `activity-log.md` entry at the end.

## Review Focus

1. LRN typed into a General Excel cell comes back as a float (1.23456789012E11); it must import as `123456789012`.
2. A CSV saved with Excel's plain "CSV" option is Windows-1252; "Peñaflor" must survive.
3. Re-importing an unchanged export with Overwrite must not add log entries, change values, or drop signatures.
4. Import must work on an empty Masterlist (`enrolled.js` returns early when there are no rows).
5. The blank template, imported as is, must be rejected as "no students", not crash on formatted empty cells.

---

### Task 1: `backend/student_sheet.py`

**Files:**
- Create: `backend/student_sheet.py`
- Test: `backend/tests/test_import_export.py` (class `SheetTest`)

**Interfaces:**
- Produces:
  - `COLUMNS: dict[str, str]` field -> header, in the paper form's order: `school_year` 'School year', then the
    `ENROLLMENT_LABELS` fields with their current label text, with `birthdate` 'Birthdate' after `extension_name`,
    `disabilities` 'Disabilities' after `is_lwd`, `distance_learning_modalities` 'Distance learning modalities' after
    `strand`, and `date_signed` 'Date signed' last. The sheet owns its headers so a later form label change does not
    break saved files.
  - `class SheetError(ValueError)`: a file-level problem, message shown to the user as is.
  - `write_sheet(students) -> bytes`: .xlsx bytes; `students` is any iterable of objects with the Enrollment attributes.
  - `read_sheet(filename: str, data: bytes, options: dict[str, set]) -> list[tuple[int, MultiDict]]`: (spreadsheet row
    number, form values as the Enrollment Form would send them). `options` maps the two multi-choice fields to their
    allowed names, for case-insensitive matching.

- [ ] **Step 1: Write the failing tests**

```python
def test_written_sheet_reads_back_as_the_form_would_send_it(self):
    student = SimpleNamespace(**{f: None for f in COLUMNS}, grade_level='Grade_1', has_lrn='yes', lrn_no='012345678901',
                              sex='female', semester='first_semester', birthdate=date(2018, 6, 1),
                              disabilities='Learning Disability, Cerebral Palsy', last_name='Peñaflor')
    (row, form), = read_sheet('x.xlsx', write_sheet([student]), OPTIONS)
    self.assertEqual(row, 2)
    self.assertEqual((form['grade_level'], form['has_lrn'], form['lrn_no'], form['sex'], form['semester']),
                     ('Grade_1', 'yes', '012345678901', 'female', 'first_semester'))
    self.assertEqual(form['birthdate'], '2018-06-01')
    self.assertEqual(form.getlist('disabilities'), ['Learning Disability', 'Cerebral Palsy'])

def test_numbers_and_dates_typed_into_plain_excel_cells(self):   # Review Focus 1
    # A workbook built by hand: LRN 123456789012.0 (float), last grade 5 (int), birthdate datetime(2018, 6, 1)
    -> form['lrn_no'] == '123456789012', form['last_grade_completed'] == '5', form['birthdate'] == '2018-06-01'

def test_csv_in_utf8_with_bom_and_in_windows_1252(self):        # Review Focus 2
    for encoding in ('utf-8-sig', 'cp1252'): last_name 'Peñaflor' reads back as 'Peñaflor'

def test_headers_ignore_case_and_spaces_and_answers_ignore_case(self):
    header ' last NAME ' matches; 'yes', 'YES', 'grade 1', 'learning disability' map to 'yes', 'yes', 'Grade_1', 'Learning Disability'

def test_file_problems(self):
    'x.xls' / 'x.txt' -> SheetError('Choose an .xlsx or .csv file.')
    b'not a zip' as .xlsx -> SheetError mentioning 'could not be read'
    CSV without the 'Birthdate' and 'Sex' columns -> SheetError naming both
    CSV with header only, or only blank rows -> SheetError('The file has no students in it.')
    read_sheet('t.xlsx', write_sheet([]), OPTIONS) -> same 'no students' error   # Review Focus 5

def test_blank_rows_are_skipped_and_row_numbers_stay_true(self):
    CSV: header, a student, a blank row, a student -> rows numbered 2 and 4
```

- [ ] **Step 2: Run** `py -m unittest backend.tests.test_import_export` — expect ImportError on `backend.student_sheet`.

- [ ] **Step 3: Implement `backend/student_sheet.py`**

  - Choice fields (stored -> shown): the six yes/no fields 'yes'/'no' -> 'Yes'/'No'; `sex` -> 'Male'/'Female';
    `grade_level` 'Kindergarten', 'Grade_1'..'Grade_6' -> 'Kindergarten', 'Grade 1'..'Grade 6'; `semester`
    'first_semester'/'second_semester' -> 'First semester'/'Second semester'. Reading maps the shown text back,
    lowercased; text with no match passes through so `validate_enrollment` reports it.
  - Multi-choice (`disabilities`, `distance_learning_modalities`): stored as 'A, B'; read by splitting on commas.
  - Text-formatted columns (`'@'`): lrn_no, psa_birth_cert_no, four_ps_id_no, both zip codes, the three contact numbers,
    last_grade_completed, last_school_year_completed, school_id, school_year. Date columns (birthdate, date_signed):
    date cells, format `yyyy-mm-dd`. Set both as column styles so cells typed later get them too.
  - Template dropdowns: openpyxl `DataValidation(type='list')` on the choice columns, rows 2 to the sheet's end.
  - Header row bold and frozen; column widths fit the headers.
  - Cell to text: None -> '', datetime/date -> ISO date, integral float -> int text, str -> stripped.
  - .xlsx read with `load_workbook(read_only=True, data_only=True)`, first worksheet. CSV decoded `utf-8-sig`, then
    `cp1252` on UnicodeDecodeError. A row is blank when every cell is ''.

- [ ] **Step 4: Run** the same command — all `SheetTest` tests pass.

### Task 2: Import, export and template routes

**Files:**
- Modify: `backend/routes.py` (`validate_enrollment`, new routes after `archive_student`, `enrolled`)
- Modify: `backend/permissions.py` (`ENDPOINT_PERMISSIONS`, two descriptions)
- Test: `backend/tests/test_import_export.py` (class `ImportRouteTest`, harness as `test_archives.py`)

**Interfaces:**
- Consumes: `COLUMNS`, `SheetError`, `write_sheet`, `read_sheet` from Task 1.
- Produces:
  - `validate_enrollment(form, age_on=None, signature_required=True)`: unchanged for existing callers.
  - `GET /enrolled/template` -> `student_template` (edit_students): `masterlist-template.xlsx`.
  - `GET /enrolled/export` -> `export_students` (view_enrollment): `masterlist-YYYY-MM-DD.xlsx` (school's date), active students newest first.
  - `POST /enrolled/import` -> `import_students` (edit_students): form fields `file`, optional `on_duplicate` in
    {'overwrite', 'skip'}. Answers JSON:
    - 400 `{'errors': [str, ...], 'more': int}`: first 50 messages, nothing saved.
    - 409 `{'duplicates': [{'row': int, 'name': str}, ...]}`: duplicates and no valid choice, nothing saved.
    - 200 `{'message': str}` and the same text flashed 'success', e.g. "Imported the file: 35 added, 5 overwritten."
      (zero counts left out; skipped shown as "5 skipped").

- [ ] **Step 1: Write the failing tests** (a `valid_row()` dict of shown values that passes the form's rules, and a
  `csv_file(rows)` helper writing `COLUMNS` headers)

```python
test_import_adds_students_with_no_signature_and_logs_each   # 200; 2 students; signature_data falsy; 2 'Added student' entries
test_school_year_and_date_signed_come_from_the_file         # '2024-2025', 2024-07-01 kept; age worked out on 2024-07-01
test_blank_school_year_and_date_signed_mean_now             # current school year, school_today()
test_a_bad_row_saves_nothing                                 # 400; errors include "Row 3: Guardian's contact number must look like 0912-345-6789."; 0 students
test_bad_school_year_or_future_date_signed                   # 'Row 2: School year ...', 'Row 2: Date signed ...'
test_same_student_twice_in_the_file                          # 400; 'Row 3 is the same student as row 2.'
test_duplicate_by_lrn_asks_first                             # 409; duplicates == [{'row': 2, 'name': 'Dela Cruz, Juan'}]; nothing changed
test_duplicate_by_name_and_birthdate_without_lrn             # 409 with the matching row
test_overwrite_keeps_id_signature_and_logs_changes           # same id, new values, signature unchanged, one UPDATE entry listing old and new
test_skip_leaves_the_duplicate_and_adds_the_rest             # existing unchanged; new row added; message has '1 skipped'
test_reimporting_an_unchanged_export_with_overwrite          # Review Focus 3: no new log entries, values and signature unchanged
test_archived_student_is_not_a_duplicate                     # 200; a new student is added
test_export_has_active_students_only                         # read_sheet on the download: active names only
test_permissions                                             # principal: export 200, template 403, import 403; faculty: export 403
test_wrong_file_type_is_an_error                             # 400 {'errors': ['Choose an .xlsx or .csv file.'], ...}
```

- [ ] **Step 2: Run** `py -m unittest backend.tests.test_import_export` — new tests fail (404 on the routes).

- [ ] **Step 3: Implement**
  - `validate_enrollment`: skip the signature check when `signature_required` is False.
  - `import_row_values(form) -> (values, errors)`: parse Date signed (ISO, not in the future) first and pass it as
    `age_on`; call `validate_enrollment(form, age_on, signature_required=False)`; then set `school_year` from the file
    when given (`YYYY-YYYY`, consecutive, start no later than `get_current_start_year()`) and `date_signed` when given;
    drop `signature_data` from values.
  - Duplicate keys for a student: `('lrn', lrn)` when there is an LRN, and `('name', last, first, middle, birthdate)`
    with names space-collapsed and lowercased. Index active students once; a row matches its LRN key first, then its
    name key. The same keys catch a student twice in the file.
  - Added: `Enrollment(**values)` and the same log entry as the Enrollment Form route. Overwritten: set the values, log
    `'Overwrote the enrollment form of X from an import'` with `log_changes` over the changed fields, only when
    something changed. One commit at the end; roll back and answer 500 `{'errors': ['Could not save the import. ...']}`
    on an exception, logging it like `edit_student`.
  - `permissions.py`: add the three endpoints; `view_enrollment` adds "and export every form to Excel";
    `edit_students` adds "and import students from a spreadsheet, which can overwrite their forms".

- [ ] **Step 4: Run** `py -m unittest backend.tests.test_import_export backend.tests.test_permissions backend.tests.test_archives` — all pass.

### Task 3: Masterlist page, import window, "No signature" marker

**Files:**
- Modify: `frontend/templates/enrolled.html`, `frontend/static/js/enrolled/enrolled.js`, `frontend/static/css/enrolled.css`,
  `frontend/templates/student.html:735-738`, `frontend/templates/page_skeletons.html` (Masterlist template),
  `backend/routes.py` (`enrolled` passes `unsigned`)
- Create: `frontend/static/js/enrolled/import.js`
- Test: `backend/tests/test_import_export.py` (class `MasterlistPageTest`)

**Interfaces:**
- Consumes: the three routes and their JSON from Task 2.
- Produces: `enrolled` renders with `unsigned: set[int]` (ids of active students with an empty signature, one id-only query).

- [ ] **Step 1: Write the failing tests**

```python
test_no_signature_badge_only_on_unsigned_students   # admin GET /enrolled: one 'No signature' badge, in the unsigned row
test_admin_sees_template_import_and_export          # links to the three routes; the import form exists with no students too (Review Focus 4)
test_principal_sees_export_only
test_unsigned_form_says_no_signature                # GET /enrolled/<id> contains 'No signature (imported)'
```

- [ ] **Step 2: Run** — they fail.

- [ ] **Step 3: Implement**
  - Header right side: Template, Import (opens a hidden `<input type="file" accept=".xlsx,.csv">` inside a form with the
    CSRF token) for `edit_students`; Export for `view_enrollment`. Skeleton shows matching button placeholders.
  - Badge before the name inside `td.student-name`, so the name's ellipsis never hides it. `enrolled.js` reads the
    name for search and sort from the cell's `title` (the full name) instead of its text.
  - Modal (Bootstrap, built like `#logoutModal`, buttons `.confirm-toast-btn`): duplicates list + Overwrite / Skip /
    Cancel; errors list ("and N more") + Close; 413 says the file is over 11 MB; network or other errors say try again.
  - `import.js`: change on the file input sends `FormData(form)`; Overwrite/Skip send it again with `on_duplicate`;
    200 reloads the page (flash shows the message); the Import button says "Importing..." and is disabled while
    waiting; the file input is reset after each attempt so the same file can be picked again.
  - `student.html`: "No signature (imported)" in the preview box when not editing and no signature.

- [ ] **Step 4: Run** all test modules — all pass. Then check in headless Edge on SQLite (as in earlier log entries):
  template download opens, import with a duplicate shows the window, Overwrite/Skip/Cancel behave, errors list shows,
  empty Masterlist still imports, search and sort unchanged, no script errors.

### Task 4: Activity log entry

- [ ] Add a dated `activity-log.md` entry: files, behaviour, decisions (from the spec's "my call" lines), what was checked.
