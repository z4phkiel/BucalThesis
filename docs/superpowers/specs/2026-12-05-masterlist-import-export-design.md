# Masterlist import and export: design

Date: 2026-12-05. Status: waiting for approval.

## Why

The client keeps no spreadsheet of enrollees. The app defines one: a template whose columns are the enrollment form's
fields. Staff fill it in from paper forms and import it; export gives the same file back with every student in it.
Every Masterlist student is an Enrollment row, and that row is their enrollment form, so each imported row must be a
complete, valid form.

## Goals

- Masterlist buttons: Download template, Export (.xlsx), Import (.xlsx or .csv).
- Import checks every row with the Enrollment Form's own rules (`validate_enrollment`).
- Duplicates open one small window: Overwrite, Skip, Cancel.
- Students with no signature are marked "No signature" on the Masterlist and on their form (option B).

## Non-goals

- Old Excel `.xls` (needs a new library). DepEd or other outside layouts. Importing signatures or report cards.
- Logging exports in the activity log (it records adds, changes and deletes only).

## Anti-goals (failure even if it "works")

- A file that is half saved. Any bad row means nothing is saved.
- Imported forms that break rules the Enrollment Form enforces.
- Changing how the Enrollment Form, Edit, Archive or the Masterlist's search, sort and pages behave today.

## Approaches (option 1 chosen by the user)

1. **Chosen.** Server reads the file; nothing is kept between steps. The browser posts the file. Duplicates found and
   no choice given: the server saves nothing and answers with the list. Overwrite or Skip posts the same file again with
   the choice; Cancel sends nothing. No temp storage, nothing to clean up after an abandoned import.
2. Server keeps the checked rows between the steps (temp file or table). Saves one re-upload, adds cleanup. Rejected.
3. Browser parses the file. Needs an outside library for Excel (CLAUDE.md), and the server must re-check anyway. Rejected.

## The spreadsheet

- One header row, then one student per row. Columns follow the form's order, headed with the form's labels
  (`ENROLLMENT_LABELS` plus Birthdate, Disabilities, Distance learning modalities, School year, Date signed).
  No signature, age or id column (age is worked out; signature cannot live in a cell).
- Answers as the form shows them: Yes/No, Male/Female, Kindergarten/Grade 1..6, First semester/Second semester.
  Disabilities and modalities: the form's option names, comma separated. Matching is case-insensitive and trimmed.
- Dates (Birthdate, Date signed) as date cells in `yyyy-mm-dd`; text `YYYY-MM-DD` also accepted (CSV).
- LRN, ZIP, phone, PSA and School ID columns are text-formatted so Excel keeps leading zeros and 12-digit LRNs.
- My call: dropdowns (Excel data validation) on the Yes/No, Sex, Grade level and Semester columns of the template,
  since the client types everything by hand.
- Export: the same workbook with every active (not archived) student, newest first as on the Masterlist.
  File name `masterlist-YYYY-MM-DD.xlsx`. The template is the same workbook with no rows.

## Import rules

- Header matched by label, case-insensitive. A missing column rejects the file and names it; extra columns are ignored.
  Fully blank rows are skipped. A file with no student rows is rejected.
- CSV read as UTF-8 (with or without BOM), falling back to Windows-1252, so names like "Peñaflor" saved by Excel's
  plain "CSV" option survive.
- Each row goes through `validate_enrollment`, with the signature check off for imports. Errors are listed as
  "Row 7: ..." (spreadsheet row numbers). Any error: nothing saved.
- School year and Date signed come from the file (school year `YYYY-YYYY`, consecutive; date real and not in the
  future). Blank means the current school year and today. Age is worked out on the date signed, as the form does.
- **Duplicate:** an active student with the same LRN (when both have one), or the same last, first and middle name
  (case-insensitive) and birthdate. Two rows in the same file that are the same student: error, nothing saved.
- My call: archived students do not count as duplicates (Overwrite must not edit a student in the Archives).
- My call: a row whose LRN matches one student and whose name and birthdate match another is a duplicate of the
  LRN match.
- **Overwrite:** the file's values replace the student's form, including school year and date signed; signature,
  report cards and id are kept. **Skip:** the existing student is left as is. Both apply to every duplicate in the file.
- Everything is saved in one commit.

## Duplicate window

A Bootstrap modal, like the logout window: "N students in this file are already on the Masterlist", a short scrolling
list ("Row 4: Dela Cruz, Juan"), and Overwrite / Skip / Cancel. Errors show in the same window as a list, with Close.
On success the page reloads with a message: "Imported 40 students: 35 added, 5 overwritten" (or "..., 5 skipped").

## Activity log

My call: one entry per added student ("Added student X", as the form does) and one per overwritten student
("Overwrote the enrollment form of X from an import", with old and new values, as Edit does). Skipped: no entry.
A big import fills the bell card, but every change keeps its history.

## "No signature" marker (option B)

- Masterlist: a small badge beside the name when `signature_data` is empty. Found with one query of ids, so the
  deferred signature column is still not loaded. Search and sort keep using the name only.
- Student form: "No signature (imported)" where the signature image would be. Edit already requires drawing one,
  so the badge goes away once someone edits and signs.

## Permissions

- Export: `view_enrollment` (Principal, Admin; Super Admin always). It holds every form's contents.
- Template and Import: `edit_students` (Admin), since import can overwrite forms.
- Buttons appear only for those roles; the new endpoints go in `ENDPOINT_PERMISSIONS`; the two permission
  descriptions mention export and import.

## Code layout

- New `backend/student_sheet.py`, no Flask or database (like `forecast.py`): the column list, building the workbook,
  reading an .xlsx or .csv into rows of form values. Keeps `routes.py` (2,099 lines) from growing much.
- `routes.py`: three routes (template, export, import), the duplicate check and saving, reusing `validate_enrollment`,
  `log_activity`, `log_changes`, `active`.
- `enrolled.html`, `enrolled.js` (or a small new script), `enrolled.css`, `student.html`, `permissions.py`,
  and the Masterlist skeleton if the header buttons need placeholders.
- Tests in `backend/tests/test_import_export.py` on in-memory SQLite, never the cloud database.

## Left to the builder

Exact button styling to match the page; modal wording beyond the above; the error list's cap (show the first 50 and a
count if more).
