from flask import Blueprint, render_template, redirect, request, url_for, session, flash, current_app, send_file, jsonify, abort, g
from backend.models import User, Enrollment, YearlyMetric, Grades, CalendarEvent, LinkItem, FileItem, PictureItem, ActivityLog, ROLES, SUPER_ADMIN, utc_now
from backend.permissions import NAV_PAGES, NAV_SECTIONS, NO_PERMISSION_NEEDED, assignable_roles, can, may_open
from backend.forecast import METRIC_FIELDS, forecast_values, prediction_history
from backend.sheet import Sheet, SheetError
from backend.student_sheet import read_sheet, write_sheet
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import undefer
from backend import db
from datetime import date, datetime, timedelta
import base64
import hashlib
import math
import re
import threading
import time
import zipfile
import openpyxl
from PIL import Image
import os
import io
from io import BytesIO
from werkzeug.utils import secure_filename
import uuid
import json
from types import SimpleNamespace
from urllib.parse import urlencode, urlparse
from urllib.request import urlopen



main_bp = Blueprint('main', __name__)


@main_bp.after_request
def keep_private_pages_out_of_browser_history(response):
    # Otherwise the Back button can show a logged-in page again after logging out
    if 'user_id' in session and response.mimetype in ('text/html', 'application/json'):
        response.headers['Cache-Control'] = 'no-store'
    return response


# SOFT DELETE
# Deleting a report card, calendar event, link, file or picture, or archiving a student, only sets its archived_at,
# which moves it to the Archives page. An archived student's report cards stay with them, hidden until they are
# restored, and are deleted with them. Only that page deletes for good.

def active(model):
    """Rows that are not in the Archives."""
    return model.query.filter_by(archived_at=None)


def unless_archived(item):
    """For the routes that serve a stored file: an archived one is gone (404) for everyone who can't open the Archives,
    whose links still work."""
    if item.archived_at and not can(session.get('role'), 'archives'):
        abort(404)
    return item


def report_card(report_id):
    """A report card for the routes that serve its file: like unless_archived, and also gone while its student is."""
    report = unless_archived(Grades.query.get_or_404(report_id))
    unless_archived(db.session.get(Enrollment, report.student_id))
    return report


# ACTIVITY LOG
# Every add (POST), change (UPDATE) and delete (DELETE) on the Masterlist, Calendar, Linkage/Files and yearly metrics,
# and each forecast the dashboard showed (record_forecast).
# The sidebar's bell opens a card with the latest entries (/activity-log). Each of those pages also has an
# Activity Log tab (/activity-log/<area>) with every entry's details: the item's values, or what changed.
# The yearly metrics' tab is on the statistics page.

ACTIVITY_AREAS = {'masterlist': 'Masterlist', 'calendar': 'Calendar', 'linkage': 'Linkage/Files', 'metrics': 'Yearly Metrics'}
ACTIVITY_PAGES = {'masterlist': 'main.enrolled', 'calendar': 'main.calendar', 'linkage': 'main.linkagefiles',
                  'metrics': 'main.statistics'}
ACTIVITY_SHOWN = 30
NAME_IN_LOG_LENGTH = 60
VALUE_IN_LOG_LENGTH = 200

# The values an entry's details list for each kind of item: column -> label
LOG_FIELDS = {
    Enrollment: {'last_name': 'Last name', 'first_name': 'First name', 'lrn_no': 'LRN', 'grade_level': 'Grade level',
                 'school_year': 'School year'},
    Grades: {'grade_level': 'Grade level', 'original_filename': 'File'},
    CalendarEvent: {'tag': 'Tag', 'description': 'Description', 'event_date': 'Start date', 'end_date': 'End date', 'link_url': 'Link'},
    LinkItem: {'title': 'Title', 'url': 'Link'},
    FileItem: {'title': 'Title', 'filename': 'File', 'size': 'Size'},
    PictureItem: {'title': 'Title', 'filename': 'File', 'size': 'Size'},
    YearlyMetric: {'school_year': 'School year', **{field: field.replace('_', ' ').capitalize() for field in METRIC_FIELDS}},
}


def log_activity(area, action, description, details=None, username=None):
    """Adds the entry to the session, so it is saved by the same commit as the change, or not at all.
    details is a list of [label, old value, new value]; see log_changes(). username defaults to whoever is signed in."""
    db.session.add(ActivityLog(username=username or session.get('username', ''), area=area, action=action,
                               description=description[:255], details=details))


def named(text):
    """A title or description, quoted and kept short for a log entry."""
    text = ' '.join((text or '').split())
    if len(text) > NAME_IN_LOG_LENGTH:
        text = text[:NAME_IN_LOG_LENGTH - 3] + '...'
    return f'"{text}"' if text else ''


def log_value(column, value):
    """A value as an entry's details show it."""
    if value is None or value == '':
        return ''
    if column == 'size':
        return f'{value / 1048576:.1f} MB' if value >= 1048576 else f'{value / 1024:.1f} KB'
    if isinstance(value, date):
        return f'{value:%b} {value.day}, {value.year}'
    if isinstance(value, float) and value.is_integer():
        value = int(value)      # a yearly metric's 90.0 reads 90, as the Dashboard shows it
    text = ' '.join(str(value).split())
    if column == 'grade_level':
        text = text.replace('_', ' ')
    return text if len(text) <= VALUE_IN_LOG_LENGTH else text[:VALUE_IN_LOG_LENGTH - 3] + '...'


def log_snapshot(item, columns):
    """{label: value} of an item's columns, taken before or after a change."""
    return {label: log_value(column, getattr(item, column)) for column, label in columns.items()}


def log_changes(before, after):
    """[label, old, new] for each value that differs, so every filled-in value for an add (before is {})
    or a delete (after is {}), and only the changed ones for an edit."""
    return [[label, before.get(label, ''), after.get(label, '')] for label in {**before, **after}
            if before.get(label, '') != after.get(label, '')]


def full_name(student):
    return ', '.join(filter(None, [student.last_name, student.first_name]))


def event_label(event):
    """e.g. exam "Quarterly Exam" on Nov 13, 2026"""
    start, end = event.event_date, event.end_date or event.event_date
    dates = start.strftime('%b %d, %Y') + ('' if end == start else ' to ' + end.strftime('%b %d, %Y'))
    return ' '.join(filter(None, [event.tag, named(event.description), 'on', dates]))


def activity_time(logged_at):
    """(short, day, clock): 'Just now', '5 min ago' or '3 hr ago' within a day, else the day and time;
    then the day and the time at the school."""
    local = logged_at + timedelta(hours=8)
    day = f'{local:%b} {local.day}, {local.year}'
    clock = f"{int(local.strftime('%I'))}:{local:%M %p}"
    seconds = (utc_now() - logged_at).total_seconds()
    if seconds < 60:
        short = 'Just now'
    elif seconds < 3600:
        short = f'{int(seconds // 60)} min ago'
    elif seconds < 86400:
        short = f'{int(seconds // 3600)} hr ago'
    else:
        short = f'{day}, {clock}'
    return short, day, clock


@main_bp.app_context_processor
def activity_areas():
    # The card's filter buttons are in the layout, so every page needs the area names
    return {'activity_areas': ACTIVITY_AREAS}


def latest_activity(area='', before=None, limit=ACTIVITY_SHOWN):
    logs = ActivityLog.query
    if area in ACTIVITY_AREAS:
        logs = logs.filter_by(area=area)
    if before:
        logs = logs.filter(ActivityLog.id < before)
    return logs.order_by(ActivityLog.id.desc()).limit(limit).all()


def mark_activity_seen(logs, areas):
    """Records that this user has seen every entry up to the newest of logs (newest first) in each of areas."""
    user = db.session.get(User, session['user_id'])
    if not logs or user is None:
        return
    seen = dict(user.activity_seen or {})
    seen.update({area: max(seen.get(area, 0), logs[0].id) for area in areas})
    if seen != user.activity_seen:
        user.activity_seen = seen
        db.session.commit()


@main_bp.route("/activity-log")
def activity_log():
    area = request.args.get('area', '')
    logs = latest_activity(area)
    # Opening the card counts as seeing everything up to its newest entry, in the area it is filtered to or in all
    mark_activity_seen(logs, [area] if area in ACTIVITY_AREAS else ACTIVITY_AREAS)
    return render_template('activity_log.html', logs=logs, pages=ACTIVITY_PAGES, when=activity_time)


@main_bp.route("/activity-log/unseen")
def activity_log_unseen():
    """The areas with entries by other users newer than this user has seen, for the red dots (activity-log.js)."""
    user = db.session.get(User, session['user_id'])
    seen = (user and user.activity_seen) or {}
    newest = (db.session.query(ActivityLog.area, db.func.max(ActivityLog.id))
              .filter(ActivityLog.username != session.get('username', ''),
                      ActivityLog.id > min(seen.get(area, 0) for area in ACTIVITY_AREAS))   # older rows are all seen
              .group_by(ActivityLog.area).all())
    return {'areas': [area for area, last in newest if area in ACTIVITY_AREAS and last > seen.get(area, 0)]}


@main_bp.route("/activity-log/<area>")
def activity_log_details(area):
    """One page of an Activity Log tab; ?before=<id> gives the page after the entry with that id."""
    if area not in ACTIVITY_AREAS:
        abort(404)

    # One extra entry shows whether there is an older page
    before = request.args.get('before', type=int)
    logs = latest_activity(area, before, ACTIVITY_SHOWN + 1)
    if not before:
        mark_activity_seen(logs, [area])
    return render_template('activity_log_details.html', logs=logs[:ACTIVITY_SHOWN],
                           has_more=len(logs) > ACTIVITY_SHOWN, when=activity_time)






# RESTRICT MOBILE ACCESS

def is_mobile_device():
    user_agent = request.headers.get('User-Agent', '').lower()

    mobile_keywords = [
        'android',
        'iphone',
        'ipod',
        'blackberry',
        'windows phone',
        'mobile',
        'opera mini'
    ]

    return any(keyword in user_agent for keyword in mobile_keywords)


def restrict_mobile_access():
    if is_mobile_device():
        abort(403)


# LOGIN

LOGIN_MAX_ATTEMPTS = 5
LOGIN_WINDOW_SECONDS = 15 * 60
# (ip, account) -> (attempt count, time of first attempt). Kept oldest first, so expired entries sit at the front.
login_attempts = {}
login_attempts_lock = threading.Lock()


def count_login_attempt(key):
    # Returns the minutes left in a lockout, or 0 if this attempt may go ahead.
    # Counted before the password check, so guesses sent in parallel can't share one slot.
    with login_attempts_lock:
        now = time.monotonic()
        while login_attempts:
            oldest_key = next(iter(login_attempts))
            if now - login_attempts[oldest_key][1] < LOGIN_WINDOW_SECONDS:
                break
            del login_attempts[oldest_key]

        count, first_attempt = login_attempts.get(key, (0, now))
        if count >= LOGIN_MAX_ATTEMPTS:
            return math.ceil((LOGIN_WINDOW_SECONDS - (now - first_attempt)) / 60)
        login_attempts[key] = (count + 1, first_attempt)
        return 0


def password_fingerprint(user):
    # Changes when the password does, so a reset ends the logins made with the old one.
    # Not the hash itself: the cookie is signed, but anyone holding it can read it.
    return hashlib.sha256(user.password_hash.encode()).hexdigest()[:16]


@main_bp.before_request
def sync_session_with_account():
    # The signed cookie can't know the account was removed, renamed, given another role or another password,
    # so check the database
    user_id = session.get('user_id')
    if user_id is None:
        return
    # Kept on g for this request, so the sidebar's name needs no second read
    user = g.user = db.session.get(User, user_id)
    if user is None or session.get('pw') != password_fingerprint(user):
        session.clear()
    elif (session.get('username'), session.get('role')) != (user.username, user.role):
        session['username'], session['role'] = user.username, user.role


# ROLES
# permissions.py says what each role may do. check_permission() also turns signed-out visitors away from every
# route but the public ones (NO_PERMISSION_NEEDED), so a route needs no sign-in check of its own.

def nav_pages():
    """(link, label, aria-current, endpoint) of the sidebar pages this user's role may open. aria-current is 'page' for
    the page that is open and 'true' for the sidebar page a sub-page belongs to (NAV_SECTIONS), else None.
    The endpoint picks the page's icon in dashboard.html."""
    role = session.get('role')
    section = NAV_SECTIONS.get((request.endpoint or '').removeprefix('main.'))
    pages = []
    for endpoint, label in NAV_PAGES.items():
        if may_open(role, endpoint):
            href = url_for('main.' + endpoint)
            pages.append((href, label, 'page' if request.path == href else 'true' if endpoint == section else None, endpoint))
    return pages


def signed_in():
    """(name, username, role label) for the sidebar, or None when nobody is signed in. Uses the account row that
    sync_session_with_account already read for this request."""
    user = g.get('user') if 'user_id' in session else None
    return (user.full_name or user.username, user.username, ROLES.get(user.role, user.role or '')) if user else None


@main_bp.before_request
def check_permission():
    endpoint = request.endpoint.removeprefix('main.')
    if endpoint in NO_PERMISSION_NEEDED:
        return
    if 'user_id' not in session:
        # The page's own JavaScript (fetch) gets 401; a page that was opened or a form that was sent goes to sign in
        if request.headers.get('Sec-Fetch-Mode', 'navigate') != 'navigate':
            return {'error': 'Unauthorized'}, 401
        return redirect(url_for('main.landing' if endpoint == 'index' else 'main.login'))
    if may_open(session.get('role'), endpoint, request.method):
        return
    pages = nav_pages()
    if endpoint == 'index' and pages:   # a role without the Dashboard starts on its first page
        return redirect(pages[0][0])
    return render_template('error_pages/denied.html'), 403


@main_bp.app_context_processor
def permissions_for_templates():
    # can('edit_files') in a template hides the buttons this role cannot use
    return {'nav_pages': nav_pages, 'can': lambda permission: can(session.get('role'), permission), 'signed_in': signed_in}


@main_bp.route("/login", methods=['GET', 'POST'])
def login():
    # If the user is already logged in, skip the login page and send them to dashboard
    if 'user_id' in session:
        return redirect(url_for('main.index'))

    if request.method == 'POST':
        username = request.form.get('username', '')
        password = request.form.get('password', '')

        # Query the database for the user
        user = User.query.filter_by(username=username).first()

        # Keyed on the account id when it exists, so case or accent variants of a username share one count
        attempt_key = (request.remote_addr, user.id if user else username.lower())
        wait_minutes = count_login_attempt(attempt_key)
        if wait_minutes:
            flash(f'Too many failed attempts. Try again in {wait_minutes} min.', 'danger')
            return render_template('login.html'), 429

        # Check if user exists and password matches
        if user and user.check_password(password):
            with login_attempts_lock:
                login_attempts.pop(attempt_key, None)
            session.clear()           # nothing from before login carries over
            session.permanent = True  # applies the 30-minute PERMANENT_SESSION_LIFETIME
            session['user_id'] = user.id
            session['username'] = user.username
            session['role'] = user.role
            session['pw'] = password_fingerprint(user)
            flash('Login successful!', 'success')
            return redirect(url_for('main.index'))
        else:
            flash('Invalid username or password.', 'danger')

    return render_template('login.html')

@main_bp.route("/logout")
def logout():
    session.clear()  # Wipes out the login session completely
    flash('You have been logged out.', 'info')
    return redirect(url_for('main.login'))


# Dashboard/Base View
# DASHBOARD
# The forecast itself is in forecast.py; these routes give it the yearly metrics and the current school year.

def get_current_start_year():

    # for testing date
    # today = datetime(2027, 6, 1)

    today = school_today()      # the school's date, so the year rolls over at midnight in the Philippines, not 8 hours later
    return today.year if today.month >= SCHOOL_YEAR_ROLLOVER_MONTH else today.year - 1


@main_bp.app_context_processor
def school_year_for_templates():
    # The enrollment and student forms show the school year, and offer past ones, by the server's rule
    return {'current_start_year': get_current_start_year}
 
 
def ensure_current_school_year_metric():
    latest = get_current_start_year()
 
    existing = {m.school_year.replace(' ', '') for m in YearlyMetric.query.all()}
 
    for start_year in range(FIRST_AUTO_CREATED_YEAR, latest + 1):
        label = f"{start_year}-{start_year + 1}"
        if label not in existing:
            db.session.add(YearlyMetric(school_year=label))
 
    db.session.commit()


MAX_ENROLLEE_COUNT = 2147483647     # largest value the INT column holds
MAX_RATE = 150                      # rates can pass 100; this only catches typos such as 985 for 98.5
MAX_REASON_LENGTH = 255             # what the abnormal_reason column holds

# A real school year can have 0% dropout, but not 0% on these
NONZERO_RATES = [
    'promotion_rate', 'cohort_survival_rate', 'completion_rate',
    'transition_rate', 'graduation_rate', 'retention_rate',
]


def _parse_metric_payload(data):
    """Validate the JSON body of a metric update. Returns (values, error)."""
    if not isinstance(data, dict):
        return None, 'Invalid data.'

    # values = {}
    # for field in METRIC_FIELDS:
    #     if field not in data:
    #         continue

    #     value = data[field]

    if any(field not in data for field in METRIC_FIELDS):
        return None, "Invalid Data."

    blank = [field for field in METRIC_FIELDS if data[field] is None]
    if len(blank) == len(METRIC_FIELDS):
        return {field: None for field in METRIC_FIELDS}, None
    if blank:
        names = ", ".join(field.replace('_',' ') for field in blank)
        return None, f'Fill in every field, or leave the whole year blank. Missing: {names}.'

    values = {}
    for field in METRIC_FIELDS:
        value = data[field]
        label = field.replace('_', ' ').capitalize()
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            return None, f'{label} must be a number.'

        if field == 'enrollee_count':
        #     if value != int(value) or not 0 <= value <= MAX_ENROLLEE_COUNT:
        #         return None, f'{label} must be a whole number that is not negative.'
        #     value = int(value)
        # elif not 0 <= value <= MAX_RATE:
        #     return None, f'{label} must be between 0 and {MAX_RATE}.'

            if value != int(value) or not 1 <= value <= MAX_ENROLLEE_COUNT:
                return None, f'{label} must be a whole number of at least 1. Leave the whole year blank if it is not submitted yet.'
            value = int(value)

        elif not 0 <= value <= MAX_RATE:
            return None, f'{label} must be between 0 and {MAX_RATE}.'
        
        elif value == 0 and field in NONZERO_RATES:
            return None, f'{label} cannot be 0. Enter the real rate, or leave the whole year blank.'

        values[field] = value
    return values, None


@main_bp.route("/metrics/<int:metric_id>/update", methods=['POST'])
def update_metric(metric_id):
    metric = active(YearlyMetric).filter_by(id=metric_id).first_or_404()

    values, error = _parse_metric_payload(request.get_json(silent=True) or {})
    if error:
        return {'error': error}, 400

    before = metric_snapshot(metric)
    for field, value in values.items():
        setattr(metric, field, value)

    # The edit history of the figures the forecast is built on. A year is all or nothing, so blank before means submitted now.
    changes = log_changes(before, metric_snapshot(metric))
    if changes:
        if not any(before.values()):
            log_activity('metrics', 'POST', f'Submitted the yearly metrics of S.Y. {metric.school_year}', changes)
        elif values['enrollee_count'] is None:
            log_activity('metrics', 'DELETE', f'Cleared the yearly metrics of S.Y. {metric.school_year}', changes)
        else:
            log_activity('metrics', 'UPDATE', f'Edited the yearly metrics of S.Y. {metric.school_year}', changes)
    db.session.commit()
    return {'success': True}


@main_bp.route("/metrics/archive", methods=['POST'])
def archive_metrics():
    """Move the ticked years to the Archives (the Dashboard's delete mode): they leave the table, the forecast and the
    statistics until restored. Years already archived (e.g. from another tab) are skipped."""
    ids = ticked_ids()
    if not ids:
        abort(400)
    years = active(YearlyMetric).filter(YearlyMetric.id.in_(ids)).order_by(YearlyMetric.id).all()
    if not years:
        abort(404)
    for metric in years:
        metric.archived_at = utc_now()
        log_activity('metrics', 'DELETE', f'Moved S.Y. {metric.school_year} to the Archives',
                     log_changes({'School year': metric.school_year, **metric_snapshot(metric)}, {}))
    db.session.commit()
    message = (f'Moved S.Y. {years[0].school_year} to the Archives.' if len(years) == 1
               else f'Moved {len(years)} years to the Archives.')
    # dashboard.js reloads the table and the forecast, so the panel stays open
    return {'message': message, 'ids': [metric.id for metric in years]}


# YEARLY METRICS SPREADSHEET
# Like the Masterlist's: a template, an export of the years in the table, and an import checked with the Dashboard's
# own rules (_parse_metric_payload), saved in one commit or not at all. Duplicates are asked about first: the browser
# sends the same file again with on_duplicate. The reply is JSON only: dashboard.js reloads the table and forecast.

METRIC_SHEET = Sheet('Yearly Metrics', 'years', {
    'school_year': 'School year',
    'enrollee_count': 'Enrollees',
    'promotion_rate': 'Promotion rate (%)',
    'cohort_survival_rate': 'Cohort survival rate (%)',
    'completion_rate': 'Completion rate (%)',
    'transition_rate': 'Transition rate (%)',
    'dropout_rate': 'Dropout rate (%)',
    'graduation_rate': 'Graduation rate (%)',
    'retention_rate': 'Retention rate (%)',
    'abnormal_reason': 'Abnormal year reason',
}, text=('school_year',))


@main_bp.route("/metrics/template")
def metric_template():
    return sheet_download(METRIC_SHEET.write([]), 'yearly-metrics-template.xlsx')


@main_bp.route("/metrics/export")
def export_metrics():
    # Oldest first, the usual order for yearly figures; years in the Archives are left out
    years = active(YearlyMetric).order_by(YearlyMetric.school_year.asc()).all()
    return sheet_download(METRIC_SHEET.write(years), f'yearly-metrics-{school_today():%Y-%m-%d}.xlsx')


def metric_row_values(form):
    """One spreadsheet row checked like the Dashboard's editing, with its school year and abnormal-year reason.
    Returns (values for YearlyMetric, errors)."""
    errors = []
    school_year = form.get('school_year', '').replace(' ', '')
    if not school_year:
        errors.append('School year is required.')
    else:
        match = re.fullmatch(r'([0-9]{4})-([0-9]{4})', school_year)
        if not match or int(match[2]) != int(match[1]) + 1 or int(match[1]) > get_current_start_year():
            errors.append('School year must look like 2025-2026 and not be a future school year.')

    payload, not_numbers = {}, []
    for field in METRIC_FIELDS:
        try:
            payload[field] = float(form[field]) if form.get(field) else None
        except ValueError:
            not_numbers.append(f"{field.replace('_', ' ').capitalize()} must be a number.")
    values = {}
    if not_numbers:
        errors += not_numbers
    else:
        values, error = _parse_metric_payload(payload)
        if error:
            errors.append(error)

    reason = ' '.join(form.get('abnormal_reason', '').split())
    if len(reason) > MAX_REASON_LENGTH:
        errors.append(f'The reason must be {MAX_REASON_LENGTH} characters or fewer.')
    return {'school_year': school_year, **(values or {}), 'abnormal_reason': reason or None}, errors


def metric_log_values(metric):
    """{label: value} of a year's figures and reason, for an import's log entry."""
    return {**metric_snapshot(metric), 'Abnormal reason': metric.abnormal_reason or ''}


@main_bp.route("/metrics/import", methods=['POST'])
def import_metrics():
    upload = request.files.get('file')
    name, data = (upload.filename or '', upload.read()) if upload else ('', b'')
    try:
        rows = METRIC_SHEET.read(name, data)
    except SheetError as problem:
        return import_errors([str(problem)])

    errors, checked, seen = [], [], {}
    for row, form in rows:
        values, problems = metric_row_values(form)
        errors += [f'Row {row}: {problem}' for problem in problems]
        year = values['school_year']
        if year in seen:
            errors.append(f'Row {row} is the same year as row {seen[year]}.')
        elif year:
            seen[year] = row
        checked.append((row, values))

    # A year in the table twice (older data) is matched by its newest row, the one the forecast uses
    existing, in_archives = {}, set()
    for metric in YearlyMetric.query.order_by(YearlyMetric.id):
        label = metric.school_year.replace(' ', '')
        if metric.archived_at:
            in_archives.add(label)
        else:
            existing[label] = metric
    # Imported again, an archived year would be in the table twice once it is restored
    errors += [f"Row {row}: S.Y. {values['school_year']} is in the Archives. Restore it or delete it permanently "
               'there, then import again.'
               for row, values in checked if values['school_year'] in in_archives - existing.keys()]
    if errors:
        return import_errors(errors)

    choice = request.form.get('on_duplicate')
    duplicates = [{'row': row, 'name': f"S.Y. {values['school_year']}"} for row, values in checked
                  if values['school_year'] in existing]
    if duplicates and choice not in ('overwrite', 'skip'):
        return {'duplicates': duplicates}, 409

    counts = {'added': 0, 'overwritten': 0, 'skipped': 0}
    try:
        for row, values in checked:
            metric = existing.get(values['school_year'])
            if metric is None:
                metric = YearlyMetric(**values)
                db.session.add(metric)
                log_activity('metrics', 'POST', f'Added S.Y. {metric.school_year} from an import',
                             log_changes({}, metric_log_values(metric)))
                counts['added'] += 1
            elif choice == 'skip':
                counts['skipped'] += 1
            else:
                before = metric_log_values(metric)
                for field, value in values.items():
                    setattr(metric, field, value)
                changes = log_changes(before, metric_log_values(metric))
                if changes:     # re-importing an unchanged export adds nothing to the log
                    log_activity('metrics', 'UPDATE', f'Overwrote the yearly metrics of S.Y. {metric.school_year} from an import',
                                 changes)
                counts['overwritten'] += 1
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Failed to save the yearly metrics import.")
        return import_errors(['Could not save the import. Please try again.'], 500)
    return {'message': import_message(counts)}


def plain_number(value):
    """A metric as the log shows it: blank when not submitted, and 410 or 92.5, never 410.0."""
    if value is None:
        return ''
    return str(int(value)) if float(value).is_integer() else str(value)


def metric_snapshot(metric):
    """{label: value} of a year's metrics, for the activity log."""
    return {field.replace('_', ' ').capitalize(): plain_number(getattr(metric, field)) for field in METRIC_FIELDS}


FORECAST_LOG_START = 'Forecast for S.Y. '


def record_forecast(forecast):
    """Keeps what the dashboard showed: a forecast is logged (by "System", under Yearly Metrics) the first time it is
    seen, and again whenever its number, range, inputs or scores change, with the old values beside the new. The
    pages recompute the forecast from today's metrics, so without this an edit to an old year would silently rewrite
    what was predicted. A failure never breaks the page being opened."""
    if forecast['pred_next_year'] is None:
        return
    inputs = forecast['forecast_inputs']
    shown = {
        'School year': forecast['target_year'],
        'Forecast': f"{forecast['pred_next_year']} enrollees",
        'Likely range': f"{forecast['range_low']} to {forecast['range_high']}",
        'Based on': (f"S.Y. {forecast['based_on_year']}: {plain_number(inputs['enrollee_count'])} enrollees, "
                     f"retention {plain_number(inputs['retention_rate'])}%, "
                     f"cohort survival {plain_number(inputs['cohort_survival_rate'])}%"),
        'Years learned from': str(forecast['trained_years']),
        'Average miss': f"{forecast['mape']}% across {forecast['tested_years']} past years",
        'Best on past years': forecast['best_method'],
    }
    try:
        last = (ActivityLog.query.filter_by(area='metrics', username='System')
                .filter(ActivityLog.description.startswith(FORECAST_LOG_START)).order_by(ActivityLog.id.desc()).first())
        before = {label: new for label, old, new in last.details} if last else {}
        if before == shown:
            return
        # Every value is listed, changed or not, so the next comparison has the whole forecast to compare with
        # shortcut: two people opening the dashboard at the same moment after an edit can log the same forecast twice;
        # harmless, add a lock or a unique key if the log is ever counted
        log_activity('metrics', 'UPDATE' if last else 'POST',
                     f"{FORECAST_LOG_START}{shown['School year']}: {shown['Forecast']}, likely {shown['Likely range']}",
                     [[label, before.get(label, ''), value] for label, value in shown.items()], username='System')
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Could not record the forecast.')



@main_bp.route("/")
def index():
    # The table and forecast load separately from /dashboard/data, so the page can appear straight away
    return render_template('dashboard.html', username=session['username'])


@main_bp.route("/dashboard/data")
def dashboard_data():
    ensure_current_school_year_metric()
    all_metrics_asc = active(YearlyMetric).order_by(YearlyMetric.school_year.asc()).all()
    # The table of yearly metrics only goes to a role that may see it; Faculty get the forecast's two counts alone
    metrics = all_metrics_asc[::-1] if can(session.get('role'), 'view_metrics') else []

    # Newest first, as on the Masterlist. Only the columns the card shows: a full row carries the signature image.
    recent_students = active(Enrollment).with_entities(
        Enrollment.id, Enrollment.last_name, Enrollment.first_name, Enrollment.middle_name,
        Enrollment.extension_name, Enrollment.grade_level, Enrollment.age, Enrollment.sex,
    ).order_by(Enrollment.id.desc()).limit(4).all()

    # Today and the next 6 days (school time), including events already under way
    today = school_today()
    week_end = today + timedelta(days=6)
    week_events = active(CalendarEvent).filter(
        CalendarEvent.event_date <= week_end,
        db.func.coalesce(CalendarEvent.end_date, CalendarEvent.event_date) >= today,
    ).order_by(CalendarEvent.event_date.asc(), CalendarEvent.id.asc()).all()
    # Google's holidays that week join them, turned into the attributes the template reads
    week_events += [SimpleNamespace(event_date=date.fromisoformat(h['date']), end_date=date.fromisoformat(h['end_date']),
                                    tag=h['tag'], description=h['description'])
                     for h in cached_holidays() if h['date'] <= week_end.isoformat() and h['end_date'] >= today.isoformat()]
    week_events.sort(key=lambda e: e.event_date)    # stable: on the same day the school's own entries come first

    forecast = forecast_values(all_metrics_asc, get_current_start_year())
    record_forecast(forecast)
    return render_template('dashboard_data.html', metrics=metrics, recent_students=recent_students,
                           today=today, week_end=week_end, week_events=week_events, **forecast)


@main_bp.route("/statistics")
def statistics():
    metrics = active(YearlyMetric).order_by(YearlyMetric.school_year.asc()).all()
    history = prediction_history(metrics, get_current_start_year())
    record_forecast(history)    # this page shows the forecast too
    return render_template('statistics.html', **history)


@main_bp.route("/statistics/abnormal-year", methods=['POST'])
def mark_abnormal_year():
    """The statistics page's form: a reason marks the year abnormal, which leaves it out of the forecast's
    training and scoring; a blank reason makes it a normal year again."""
    metric = active(YearlyMetric).filter_by(id=request.form.get('metric_id', type=int) or 0).first_or_404()

    reason = ' '.join(request.form.get('reason', '').split())
    if len(reason) > MAX_REASON_LENGTH:
        flash(f'The reason must be {MAX_REASON_LENGTH} characters or fewer.', 'danger')
    else:
        if (metric.abnormal_reason or '') != reason:
            log_activity('metrics', 'UPDATE',
                         f'Marked S.Y. {metric.school_year} as ' + ('an abnormal year' if reason else 'a normal year again'),
                         [['Abnormal reason', metric.abnormal_reason or '', reason]])
        metric.abnormal_reason = reason or None
        db.session.commit()
        flash(f'S.Y. {metric.school_year} is marked abnormal and left out of the forecast.' if reason
              else f'S.Y. {metric.school_year} counts as a normal year.', 'success')
    return redirect(url_for('main.statistics'))


@main_bp.route("/test_signatures")
def test_signatures():
    # This page shows every signature, so they come in the same query instead of one query per student
    enrollments = Enrollment.query.options(undefer(Enrollment.signature_data)).order_by(Enrollment.id.desc()).all()
    return render_template('test_signatures.html', enrollments=enrollments)

# Enrollment rules (the page's JavaScript is only a convenience, these are what count)
ENROLLMENT_LABELS = {
    'grade_level': 'Grade level to enroll',
    'has_lrn': 'With LRN',
    'is_returning': 'Returning (Balik-Aral)',
    'psa_birth_cert_no': 'PSA Birth Certificate No.',
    'lrn_no': 'Learner Reference No.',
    'last_name': 'Last name',
    'first_name': 'First name',
    'middle_name': 'Middle name',
    'extension_name': 'Extension name',
    'birth_place': 'Place of birth',
    'sex': 'Sex',
    'mother_tongue': 'Mother tongue',
    'is_ip': 'Indigenous Peoples community',
    'ip_community': 'Indigenous Peoples community name',
    'is_4ps': '4Ps beneficiary',
    'four_ps_id_no': '4Ps Household ID',
    'is_lwd': 'Learner with disability',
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
    'parent_guardian_name': 'Printed name of parent/guardian',
}

ENROLLMENT_CHOICES = {
    'grade_level': {'Kindergarten', 'Grade_1', 'Grade_2', 'Grade_3', 'Grade_4', 'Grade_5', 'Grade_6'},
    'has_lrn': {'yes', 'no'},
    'is_returning': {'yes', 'no'},
    'sex': {'male', 'female'},
    'is_ip': {'yes', 'no'},
    'is_4ps': {'yes', 'no'},
    'is_lwd': {'yes', 'no'},
    'same_address': {'yes', 'no'},
}

ENROLLMENT_REQUIRED_TEXT = [
    'last_name', 'first_name', 'middle_name', 'birth_place', 'mother_tongue',
    'current_house_no', 'current_street_name', 'current_barangay', 'current_municipality_city',
    'current_province', 'current_country',
    'legal_guardian_last_name', 'legal_guardian_first_name', 'legal_guardian_middle_name',
    'parent_guardian_name',
]

ENROLLMENT_OPTIONAL_TEXT = [
    'extension_name', 'father_last_name', 'father_first_name', 'father_middle_name',
    'mother_maiden_last_name', 'mother_maiden_first_name', 'mother_maiden_middle_name',
    'track', 'strand',
]

PERMANENT_ADDRESS_FIELDS = ['house_no', 'street_name', 'barangay', 'municipality_city', 'province', 'country']

DISABILITY_OPTIONS = {
    'Visual Impairment', 'Visual Impairment - Blind', 'Visual Impairment - Low Vision', 'Multiple Disorder',
    'Hearing Impairment', 'Autism Spectrum Disorder', 'Speech/Language Disorder', 'Learning Disability',
    'Emotional-Behavioral Disorder', 'Cerebral Palsy', 'Intellectual Disability',
    'Orthopedic/Physical Handicap', 'Special Health Problem/Chronic Disease', 'Special Health Problem - Cancer',
}

MODALITY_OPTIONS = {
    'Modular (Print)', 'Modular (Digital)', 'Online', 'Educational Television',
    'Radio-Based Instruction', 'Homeschooling', 'Blended',
}

PHONE_PATTERN = re.compile(r'[0-9]{4}-[0-9]{3}-[0-9]{4}')
SIGNATURE_PREFIX = 'data:image/png;base64,'
MAX_SIGNATURE_LENGTH = 65000    # signature_data is a TEXT column on MySQL
MAX_SIGNATURE_SIDE = 2000       # the signature canvas is 400 x 180
EARLIEST_BIRTH_YEAR = 1900
EARLIEST_LAST_SCHOOL_YEAR_END = 2002


def school_today():
    """Today's date at the school (Philippine time), whatever timezone the server uses."""
    return (utc_now() + timedelta(hours=8)).date()


def signature_problem(signature):
    """Return what is wrong with a signature, or None if it is a real drawn PNG."""
    if not signature:
        return 'Please add a signature.'
    if len(signature) > MAX_SIGNATURE_LENGTH:
        return 'The signature is too large. Please draw it again.'
    if not signature.startswith(SIGNATURE_PREFIX):
        return 'The signature is not valid. Please draw it again.'
    try:
        image = Image.open(BytesIO(base64.b64decode(signature[len(SIGNATURE_PREFIX):], validate=True)))
        if image.format != 'PNG' or max(image.size) > MAX_SIGNATURE_SIDE:
            return 'The signature is not valid. Please draw it again.'
        # Nothing drawn: every pixel of the canvas is still transparent
        if image.convert('RGBA').getchannel('A').getbbox() is None:
            return 'Please add a signature.'
    except Exception:   # a damaged image can fail in many ways, none of them are a valid signature
        return 'The signature is not valid. Please draw it again.'
    return None


def validate_enrollment(form, age_on=None, signature_required=True):
    """Check a submitted enrollment. Returns (values for the Enrollment model, list of errors).
    The age is worked out for the date age_on, or for today if it isn't given.
    signature_required is False only for a spreadsheet import, which can't carry a drawn signature."""
    errors = []
    values = {}
    today = school_today()
    age_on = age_on or today
    start_year = get_current_start_year()     # the school year under way, which turns over on June 1

    def text(name):
        return form.get(name, '').strip()

    def require(name):
        value = text(name)
        if not value:
            errors.append(f'{ENROLLMENT_LABELS[name]} is required.')
        return value

    def require_zip(name):
        value = require(name)
        if value and not re.fullmatch(r'[0-9]{4}', value):
            errors.append(f'{ENROLLMENT_LABELS[name]} must be exactly 4 digits.')
        return value

    def contact_number(name, required):
        value = require(name) if required else text(name)
        if value and not PHONE_PATTERN.fullmatch(value):
            errors.append(f'{ENROLLMENT_LABELS[name]} must look like 0912-345-6789.')
        return value

    def chosen(name, options):
        picked = form.getlist(name)
        if not set(picked) <= options:
            errors.append(f'{name.replace("_", " ").capitalize()} has an invalid option.')
        return picked

    for name, options in ENROLLMENT_CHOICES.items():
        values[name] = text(name)
        if values[name] not in options:
            errors.append(f'{ENROLLMENT_LABELS[name]}: please select a valid option.')

    for name in ENROLLMENT_REQUIRED_TEXT:
        values[name] = require(name)
    for name in ENROLLMENT_OPTIONAL_TEXT:
        values[name] = text(name)
    values['psa_birth_cert_no'] = text('psa_birth_cert_no') or None

    # The server works these out itself, so what the browser sends for them is ignored
    values['school_year'] = f'{start_year}-{start_year + 1}'
    values['date_signed'] = today
    values['age'] = None
    values['birthdate'] = None

    birthdate_text = text('birthdate')
    if not birthdate_text:
        errors.append('Birthdate is required.')
    else:
        try:
            birthdate = datetime.strptime(birthdate_text, '%Y-%m-%d').date()
            if birthdate > age_on or birthdate.year < EARLIEST_BIRTH_YEAR:
                errors.append('Birthdate must be a real date that is not in the future.')
            else:
                values['birthdate'] = birthdate
                values['age'] = age_on.year - birthdate.year - ((age_on.month, age_on.day) < (birthdate.month, birthdate.day))
        except ValueError:
            errors.append('Birthdate is not a valid date.')

    # With LRN?
    values['lrn_no'] = ''
    if values['has_lrn'] == 'yes':
        values['lrn_no'] = require('lrn_no')
        if values['lrn_no'] and not re.fullmatch(r'[0-9]{12}', values['lrn_no']):
            errors.append('Learner Reference No. must be exactly 12 digits.')

    # If Yes, specify: these are only kept when the answer is Yes
    values['ip_community'] = require('ip_community') if values['is_ip'] == 'yes' else None
    values['four_ps_id_no'] = require('four_ps_id_no') if values['is_4ps'] == 'yes' else None

    disabilities = chosen('disabilities', DISABILITY_OPTIONS)
    if values['is_lwd'] == 'yes':
        if not disabilities:
            errors.append('Please specify the type of disability.')
        if 'Visual Impairment' in disabilities and not {'Visual Impairment - Blind', 'Visual Impairment - Low Vision'} & set(disabilities):
            errors.append('Please choose blind or low vision.')
    else:
        disabilities = []
    values['disabilities'] = ', '.join(disabilities)

    # Addresses: "same as current" copies the current address here, not in the browser
    values['current_zip_code'] = require_zip('current_zip_code')
    if values['same_address'] == 'yes':
        for field in PERMANENT_ADDRESS_FIELDS:
            values[f'perm_{field}'] = values[f'current_{field}']
        values['perm_zip_code'] = values['current_zip_code']
    else:
        for field in PERMANENT_ADDRESS_FIELDS:
            values[f'perm_{field}'] = require(f'perm_{field}')
        values['perm_zip_code'] = require_zip('perm_zip_code')

    values['father_contact_number'] = contact_number('father_contact_number', required=False)
    values['mother_maiden_contact_number'] = contact_number('mother_maiden_contact_number', required=False)
    values['legal_guardian_contact_number'] = contact_number('legal_guardian_contact_number', required=True)

    # Returning learners must give their last school details; everyone else's are cleared
    values['last_grade_completed'] = ''
    values['last_school_year_completed'] = None
    values['last_school_attended'] = ''
    values['school_id'] = ''
    if values['is_returning'] == 'yes':
        values['last_grade_completed'] = require('last_grade_completed')
        if values['last_grade_completed'] and not re.fullmatch(r'[0-9]', values['last_grade_completed']):
            errors.append('Last grade level completed must be a single digit.')

        last_year = require('last_school_year_completed')
        if last_year:
            match = re.fullmatch(r'([0-9]{4})-([0-9]{4})', last_year)
            # Completed: ended no later than the year the current school year began (2025-2026 is done once 2026-2027 starts)
            if not match or int(match[2]) != int(match[1]) + 1 or not EARLIEST_LAST_SCHOOL_YEAR_END <= int(match[2]) <= start_year:
                errors.append('Last school year completed is not a valid school year.')
        values['last_school_year_completed'] = last_year or None

        values['last_school_attended'] = require('last_school_attended')
        values['school_id'] = require('school_id')
        if values['school_id'] and not re.fullmatch(r'[0-9]{1,6}', values['school_id']):
            errors.append('School ID must be up to 6 digits.')

    values['semester'] = text('semester') or None
    if values['semester'] not in (None, 'first_semester', 'second_semester'):
        errors.append('Semester: please select a valid option.')

    modalities = chosen('distance_learning_modalities', MODALITY_OPTIONS)
    if not modalities:
        errors.append('Please choose at least one distance learning modality.')
    values['distance_learning_modalities'] = ', '.join(modalities)

    values['signature_data'] = form.get('signature_data', '')
    problem = signature_problem(values['signature_data']) if signature_required else None
    if problem:
        errors.append(problem)

    # Nothing may be longer than its database column
    for name, value in values.items():
        limit = getattr(Enrollment.__table__.c[name].type, 'length', None)
        if limit and isinstance(value, str) and len(value) > limit:
            errors.append(f'{ENROLLMENT_LABELS.get(name, name)} must be {limit} characters or fewer.')

    return values, errors


def enrollment_form_data(form):
    """What was typed, so a rejected form can be shown again instead of coming back empty."""
    data = {name: form.getlist(name) for name in form if name != 'csrf_token'}
    if signature_problem(form.get('signature_data', '')):
        data.pop('signature_data', None)
        data.pop('date_signed', None)
    return data


# An added student's log entry says who it is, without copying the whole form into the log
NEW_STUDENT_LOG_FIELDS = {'school_year': 'School year', 'grade_level': ENROLLMENT_LABELS['grade_level'],
                          'lrn_no': ENROLLMENT_LABELS['lrn_no'], 'sex': ENROLLMENT_LABELS['sex']}


# Enrollment View
@main_bp.route("/enrollment", methods=['GET', 'POST'])
def enrollment():
    if request.method == 'POST':
        values, errors = validate_enrollment(request.form)
        if errors:
            flash('Please correct the following: ' + ' '.join(errors), 'danger')
            return render_template('enrollment.html', form_data=enrollment_form_data(request.form)), 400

        try:
            student = Enrollment(**values)
            db.session.add(student)
            log_activity('masterlist', 'POST', f'Added student {full_name(student)}',
                         log_changes({}, log_snapshot(student, NEW_STUDENT_LOG_FIELDS)))
            db.session.commit()

            flash('Enrollment application submitted successfully!', 'success')
            return redirect(url_for('main.enrollment'))

        except Exception:
            db.session.rollback()
            current_app.logger.exception("Failed to save the enrollment.")
            flash('Could not save the enrollment. Please try again.', 'danger')
            return render_template('enrollment.html', form_data=enrollment_form_data(request.form)), 500
    return render_template('enrollment.html')

# Enrolled Student View
# ENROLLED

FIRST_AUTO_CREATED_YEAR = 2025      # blank rows are only added from this year on, so earlier gaps stay as they are
SCHOOL_YEAR_ROLLOVER_MONTH = 6

@main_bp.route("/enrolled")
def enrolled():
    students = active(Enrollment).order_by(Enrollment.id.desc()).all()
    # Imported students have no signature until someone edits their form. Ids only, so the signatures stay unloaded.
    unsigned = {student_id for (student_id,) in active(Enrollment).with_entities(Enrollment.id)
                .filter(or_(Enrollment.signature_data.is_(None), Enrollment.signature_data == ''))}

    # Display number of enrollees in terminal for testing
    # print(f"DEBUG: found {len(students)} enrollments")

    return render_template('enrolled.html', students=students, unsigned=unsigned)

@main_bp.route("/enrolled/<int:student_id>")
def student_detail(student_id):
    # An archived student's form stays readable from the Archives
    student = unless_archived(Enrollment.query.get_or_404(student_id))
    return render_template('student.html', student=student)


def ticked_ids(field='ids'):
    """The rows ticked in a table's delete mode (delete-mode.js), or one row's id from its menu."""
    return request.form.getlist(field, type=int)


@main_bp.route("/enrolled/archive", methods=['POST'])
def archive_student():
    """Move the ticked students to the Archives. Their enrollment forms and report cards stay with them, untouched.
    Students already archived (e.g. from another tab) are skipped."""
    ids = ticked_ids()
    if not ids:
        abort(400)
    students = active(Enrollment).filter(Enrollment.id.in_(ids)).order_by(Enrollment.id).all()
    if not students:
        abort(404)
    # One query for every student's count, not one round trip to the cloud database each
    cards = dict(active(Grades).filter(Grades.student_id.in_([s.id for s in students]))
                 .with_entities(Grades.student_id, db.func.count()).group_by(Grades.student_id).all())
    for student in students:
        student.archived_at = utc_now()
        log_activity('masterlist', 'DELETE', f'Moved {full_name(student)} to the Archives',
                     log_changes({**log_snapshot(student, LOG_FIELDS[Enrollment]),
                                  'Report cards': str(cards.get(student.id, 0))}, {}))
    db.session.commit()
    message = (f'Moved {full_name(students[0])} to the Archives.' if len(students) == 1
               else f'Moved {len(students)} students to the Archives.')
    # The Masterlist's script (delete-mode.js) removes the rows itself, so the page keeps its search and page
    if request.headers.get('Sec-Fetch-Mode', 'navigate') != 'navigate':
        return {'message': message, 'ids': [student.id for student in students]}
    flash(message, 'success')
    return redirect(url_for('main.enrolled'))


# MASTERLIST SPREADSHEET
# The template, the export and the import share one layout (student_sheet.py). An import is checked row by row with
# the Enrollment Form's rules and saved in one commit, or not at all. Duplicates are asked about first: the browser
# sends the same file again with on_duplicate, so nothing is kept between the two requests.

XLSX_MIMETYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
SHEET_OPTIONS = {'disabilities': DISABILITY_OPTIONS, 'distance_learning_modalities': MODALITY_OPTIONS}
IMPORT_ERRORS_SHOWN = 50
STUDENT_KEY_FIELDS = ('lrn_no', 'last_name', 'first_name', 'middle_name', 'birthdate')


def sheet_download(data, name):
    return send_file(BytesIO(data), mimetype=XLSX_MIMETYPE, as_attachment=True, download_name=name)


@main_bp.route("/enrolled/template")
def student_template():
    return sheet_download(write_sheet([]), 'masterlist-template.xlsx')


@main_bp.route("/enrolled/export")
def export_students():
    # Newest first, as on the Masterlist
    return sheet_download(write_sheet(active(Enrollment).order_by(Enrollment.id.desc()).all()),
                          f'masterlist-{school_today():%Y-%m-%d}.xlsx')


def import_row_values(form):
    """One spreadsheet row checked like a submitted Enrollment Form, except that the school year and date signed come
    from the row (blank: the current ones, as the form sets them) and no signature is needed. Returns (values, errors)."""
    errors = []
    date_signed = None
    if form.get('date_signed'):
        try:
            date_signed = date.fromisoformat(form['date_signed'])
        except ValueError:
            pass
        if not date_signed or date_signed > school_today():
            errors.append('Date signed must be a real date (YYYY-MM-DD) that is not in the future.')
            date_signed = None

    values, form_errors = validate_enrollment(form, age_on=date_signed, signature_required=False)
    if form.get('school_year'):
        match = re.fullmatch(r'([0-9]{4})-([0-9]{4})', form['school_year'])
        if not match or int(match[2]) != int(match[1]) + 1 or int(match[1]) > get_current_start_year():
            errors.append('School year must look like 2025-2026 and not be a future school year.')
        values['school_year'] = form['school_year']
    if date_signed:
        values['date_signed'] = date_signed
    del values['signature_data']     # an overwrite keeps the student's signature; a new student has none
    return values, form_errors + errors


def student_keys(lrn, last, first, middle, birthdate):
    """What makes two records the same student: the same LRN, or the same full name and birthdate. LRN first."""
    name = tuple(' '.join((part or '').split()).lower() for part in (last, first, middle))
    return ([('lrn', lrn)] if lrn else []) + [('name', *name, birthdate)]


def import_errors(errors, status=400):
    return {'errors': errors[:IMPORT_ERRORS_SHOWN], 'more': max(0, len(errors) - IMPORT_ERRORS_SHOWN)}, status


def import_message(counts):
    """e.g. Imported the file: 35 added, 5 overwritten."""
    return 'Imported the file: ' + ', '.join(f'{count} {what}' for what, count in counts.items() if count) + '.'


@main_bp.route("/enrolled/import", methods=['POST'])
def import_students():
    upload = request.files.get('file')
    name, data = (upload.filename or '', upload.read()) if upload else ('', b'')
    try:
        rows = read_sheet(name, data, SHEET_OPTIONS)
    except SheetError as problem:
        return import_errors([str(problem)])

    errors, checked, seen = [], [], {}
    for row, form in rows:
        values, problems = import_row_values(form)
        errors += [f'Row {row}: {problem}' for problem in problems]
        keys = student_keys(*(values[field] for field in STUDENT_KEY_FIELDS))
        twin = next((seen[key] for key in keys if key in seen), None)
        if twin:
            errors.append(f'Row {row} is the same student as row {twin}.')
        for key in keys:
            seen.setdefault(key, row)
        checked.append((row, values, keys))
    if errors:
        return import_errors(errors)

    # Only active students: an overwrite must never change a student in the Archives
    existing = {}
    for student in active(Enrollment):
        for key in student_keys(*(getattr(student, field) for field in STUDENT_KEY_FIELDS)):
            existing.setdefault(key, student)
    matches, claimed = [], {}
    for row, values, keys in checked:
        student = next((existing[key] for key in keys if key in existing), None)
        if student and claimed.setdefault(student.id, row) != row:
            errors.append(f'Row {row} and row {claimed[student.id]} are both {full_name(student)} on the Masterlist.')
        matches.append((row, values, student))
    if errors:
        return import_errors(errors)

    choice = request.form.get('on_duplicate')
    duplicates = [{'row': row, 'name': full_name(student)} for row, _, student in matches if student]
    if duplicates and choice not in ('overwrite', 'skip'):
        return {'duplicates': duplicates}, 409

    counts = {'added': 0, 'overwritten': 0, 'skipped': 0}
    try:
        for row, values, student in matches:
            if student is None:
                student = Enrollment(**values)
                db.session.add(student)
                log_activity('masterlist', 'POST', f'Added student {full_name(student)}',
                             log_changes({}, log_snapshot(student, NEW_STUDENT_LOG_FIELDS)))
                counts['added'] += 1
            elif choice == 'skip':
                counts['skipped'] += 1
            else:
                fields = {name: ENROLLMENT_LABELS.get(name, name.replace('_', ' ').capitalize()) for name in values}
                before = log_snapshot(student, fields)
                for name, value in values.items():
                    setattr(student, name, value)
                changes = log_changes(before, log_snapshot(student, fields))
                if changes:     # re-importing an unchanged export adds nothing to the log
                    log_activity('masterlist', 'UPDATE', f'Overwrote the enrollment form of {full_name(student)} from an import',
                                 changes)
                counts['overwritten'] += 1
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Failed to save the import.")
        return import_errors(['Could not save the import. Please try again.'], 500)

    message = import_message(counts)
    flash(message, 'success')
    return {'message': message}


def student_form_data(student):
    """A saved record in the shape of a submitted form, so the edit page fills in the same way as a rejected form."""
    data = {name: ['' if getattr(student, name) is None else str(getattr(student, name))] for name in ENROLLMENT_LABELS}
    data['birthdate'] = [student.birthdate.isoformat() if student.birthdate else '']
    data['disabilities'] = (student.disabilities or '').replace(', ', ',').split(',')
    data['distance_learning_modalities'] = (student.distance_learning_modalities or '').replace(', ', ',').split(',')
    data['signature_data'] = [student.signature_data or '']
    return data


@main_bp.route("/enrolled/<int:student_id>/edit", methods=['GET', 'POST'])
def edit_student(student_id):
    student = active(Enrollment).filter_by(id=student_id).first_or_404()

    if request.method == 'GET':
        return render_template('student.html', student=student, editing=True, form_data=student_form_data(student))

    def show_rejected(status):
        # A field missing from the submission was left empty, so it comes back empty and not as it was saved
        typed = {**dict.fromkeys(student_form_data(student), ['']), **enrollment_form_data(request.form)}
        return render_template('student.html', student=student, editing=True, rejected=True, form_data=typed), status

    # The age stays the student's age when the form was signed, not their age on the day it is corrected
    values, errors = validate_enrollment(request.form, age_on=student.date_signed)
    if errors:
        flash('Please correct the following: ' + ' '.join(errors), 'danger')
        return show_rejected(400)

    # These record when the form was first submitted, so correcting it later doesn't change them
    del values['school_year'], values['date_signed']

    # The log lists each changed field; the signature only as changed, not the drawing itself
    fields = {name: ENROLLMENT_LABELS.get(name, name.replace('_', ' ').capitalize()) for name in values if name != 'signature_data'}
    before, signature_before = log_snapshot(student, fields), student.signature_data

    try:
        for name, value in values.items():
            setattr(student, name, value)
        changes = log_changes(before, log_snapshot(student, fields))
        if student.signature_data != signature_before:
            changes.append(['Signature', 'Previous signature', 'New signature'])
        log_activity('masterlist', 'UPDATE', f'Edited the enrollment form of {full_name(student)}', changes)
        db.session.commit()
        flash('Enrollment form updated.', 'success')
        return redirect(url_for('main.student_detail', student_id=student.id))

    except Exception:
        db.session.rollback()
        current_app.logger.exception("Failed to update the enrollment.")
        flash('Could not save the changes. Please try again.', 'danger')
        return show_rejected(500)


# Grade View

# GRADES

GRADE_LEVELS = [
    'Kindergarten', 'Grade 1', 'Grade 2', 'Grade 3', 'Grade 4',
    'Grade 5', 'Grade 6'
]

MAX_FILENAME_LENGTH = 255


def is_real_document(extension, data):
    """Check the file's contents match its extension, so a renamed file can't get through."""
    if extension == 'pdf':
        return data.startswith(b'%PDF-')

    folders = {'docx': 'word/', 'xlsx': 'xl/'}
    if extension not in folders:
        return False
    try:
        with zipfile.ZipFile(BytesIO(data)) as document:
            names = document.namelist()
    except zipfile.BadZipFile:
        return False
    return '[Content_Types].xml' in names and any(name.startswith(folders[extension]) for name in names)


@main_bp.route("/grades")
def grades():
    # The student list moved to the Masterlist. This stays so old links and bookmarks still work.
    return redirect(url_for('main.enrolled'))

@main_bp.route("/grades/<int:student_id>")
def student_grades(student_id):
    student = active(Enrollment).filter_by(id=student_id).first_or_404()

    reports = {
        level: active(Grades).filter_by(
            student_id=student.id,
            grade_level=level
        ).first()
        for level in GRADE_LEVELS
    }

    return render_template(
        "student_grades.html",
        student=student,
        grade_levels=GRADE_LEVELS,
        reports=reports
    )

@main_bp.route(
    "/grades/<int:student_id>/upload/<string:level>",
    methods=["POST"]
)

def upload_report_card(student_id, level):
    student = active(Enrollment).filter_by(id=student_id).first_or_404()

    if level not in GRADE_LEVELS:
        flash("Invalid grade level.", "danger")
        return redirect(
            url_for("main.student_grades", student_id=student.id)
        )

    # The Linkage/Files checks, but Excel only: checked first, so a PDF isn't told PDFs are allowed
    upload = request.files.get("report_card")
    if upload and upload.filename and get_extension(upload.filename) != "xlsx":
        error = "Invalid file type. Upload an Excel (.xlsx) file only."
    else:
        filename, file_data, mime_type, error = read_upload(upload)
    if error:
        flash(error, "danger")
        return redirect(url_for("main.student_grades", student_id=student.id))

    existing_report = Grades.query.filter_by(
        student_id=student.id,
        grade_level=level,
    ).first()

    # One row per student and level (unique_student_grade_level), so an archived one would be overwritten
    if existing_report and existing_report.archived_at:
        flash(
            f"The {level} report card is in the Archives. Restore it or delete it permanently there first.",
            "warning",
        )
        return redirect(
            url_for("main.student_grades", student_id=student.id)
        )

    who = full_name(student)
    try:
        if existing_report:
            old_filename = existing_report.original_filename
            existing_report.original_filename = filename
            existing_report.stored_filename = f"{uuid.uuid4().hex}.xlsx"
            existing_report.file_data = file_data
            existing_report.mime_type = mime_type
            existing_report.uploaded_at = utc_now()

            message = f"{level} report card replaced successfully."
            log_activity("masterlist", "UPDATE", f"Replaced the {level} report card of {who}",
                         [["Student", who, who], ["Grade level", level, level], ["File", old_filename, filename]])
        else:
            report = Grades(
                student_id=student.id,
                grade_level=level,
                original_filename=filename,
                stored_filename=f"{uuid.uuid4().hex}.xlsx",
                file_data=file_data,
                mime_type=mime_type,
            )
            db.session.add(report)
            message = f"{level} report card uploaded successfully."
            log_activity("masterlist", "POST", f"Uploaded the {level} report card of {who}",
                         log_changes({}, {"Student": who, **log_snapshot(report, LOG_FIELDS[Grades])}))

        db.session.commit()
        flash(message, "success")

    except Exception:
        db.session.rollback()
        current_app.logger.exception(
            "Failed to store report card in the database."
        )
        flash(
            "Could not save the report card. Please try again.",
            "danger",
        )

    return redirect(
        url_for("main.student_grades", student_id=student.id)
    )


@main_bp.route("/report-cards/<int:report_id>/view")
def view_report_card(report_id):
    """Display a report card retrieved from the MySQL BLOB column."""
    report = report_card(report_id)

    if not report.file_data:
        flash(
            "This report card has no file data stored in the database.",
            "warning",
        )
        return redirect(
            url_for("main.student_grades", student_id=report.student_id)
        )

    return send_file(
        BytesIO(report.file_data),
        mimetype=report.mime_type or "application/octet-stream",
        as_attachment=False,
        download_name=report.original_filename,
    )

@main_bp.route("/report-cards/<int:report_id>/download")
def download_report_card(report_id):
    """Download a report card retrieved from the MySQL BLOB column."""
    report = report_card(report_id)

    if not report.file_data:
        flash(
            "This report card has no file data stored in the database.",
            "warning",
        )
        return redirect(
            url_for("main.student_grades", student_id=report.student_id)
        )

    return send_file(
        BytesIO(report.file_data),
        mimetype=report.mime_type or "application/octet-stream",
        as_attachment=True,
        download_name=report.original_filename,
    )


# PREVIEW: a report card's sheets as tables, so it can be read without downloading it (Grade Files' preview popup)
PREVIEW_MAX_ROWS = 300
PREVIEW_MAX_COLUMNS = 40
# A report card unpacks to under 200 KB. A 10 MB .xlsx is zipped XML and can unpack to far more: a 2.8 MB file of
# 600,000 cells (28 MB unpacked) took about 6 s and 230 MB to read, which holds up the whole app, so bigger ones
# only download.
PREVIEW_MAX_UNPACKED = 5 * 1024 * 1024


def preview_text(cell):
    """A cell's value as Excel would show it, near enough: whole numbers without .0, percentages and dates readable."""
    value = cell.value
    if value is None:
        return ''
    if isinstance(value, bool):
        return 'TRUE' if value else 'FALSE'
    if isinstance(value, date):     # datetime too
        return f'{value:%b} {value.day}, {value.year}'
    if isinstance(value, (int, float)):
        if '%' in (cell.number_format or ''):
            value *= 100
        value = round(value, 2)
        text = str(int(value)) if float(value).is_integer() else str(value)
        return text + '%' if '%' in (cell.number_format or '') else text
    return str(value)


def sheet_preview(sheet):
    """(rows, cut_off) of a sheet's used part, or None when it is empty. Each row is a list of cells
    {text, rowspan, colspan, bold, center}; a cell inside a merged range is left out, its first cell spans it."""
    rows_shown = min(sheet.max_row, PREVIEW_MAX_ROWS)
    columns_shown = min(sheet.max_column, PREVIEW_MAX_COLUMNS)
    filled = [(cell.row, cell.column) for row in sheet.iter_rows(max_row=rows_shown, max_col=columns_shown)
              for cell in row if cell.value not in (None, '')]
    if not filled:
        return None
    last_row = max(row for row, _ in filled)
    last_column = max(column for _, column in filled)

    spans, covered = {}, set()
    for merged in sheet.merged_cells.ranges:
        if merged.min_row > last_row or merged.min_col > last_column:
            continue
        bottom, right = min(merged.max_row, last_row), min(merged.max_col, last_column)
        spans[(merged.min_row, merged.min_col)] = (bottom - merged.min_row + 1, right - merged.min_col + 1)
        covered.update((r, c) for r in range(merged.min_row, bottom + 1) for c in range(merged.min_col, right + 1))
        covered.discard((merged.min_row, merged.min_col))

    rows = []
    for row in sheet.iter_rows(max_row=last_row, max_col=last_column):
        cells = []
        for cell in row:
            if (cell.row, cell.column) in covered:
                continue
            rowspan, colspan = spans.get((cell.row, cell.column), (1, 1))
            cells.append({'text': preview_text(cell), 'rowspan': rowspan, 'colspan': colspan,
                          'bold': bool(cell.font.b), 'center': cell.alignment.horizontal in ('center', 'centerContinuous')})
        rows.append(cells)
    return rows, sheet.max_row > PREVIEW_MAX_ROWS or sheet.max_column > PREVIEW_MAX_COLUMNS


@main_bp.route("/report-cards/<int:report_id>/preview")
def preview_report_card(report_id):
    """The report card's visible sheets as tables: a piece of HTML for the Grade Files popup, not a page."""
    report = report_card(report_id)
    sheets, problem = [], None
    try:
        if not report.file_data:
            problem = 'This report card has no file stored.'
        else:
            with zipfile.ZipFile(BytesIO(report.file_data)) as package:
                unpacked = sum(item.file_size for item in package.infolist())
            if unpacked > PREVIEW_MAX_UNPACKED:
                problem = 'This file is too large to preview.'
            else:
                # data_only: the values formulas last worked out in Excel, not the formulas themselves
                book = openpyxl.load_workbook(BytesIO(report.file_data), data_only=True)
                for sheet in book.worksheets:
                    preview = sheet_preview(sheet) if sheet.sheet_state == 'visible' else None
                    if preview:
                        sheets.append((sheet.title, *preview))
    except Exception:   # a damaged or unusual file: it can still be downloaded
        current_app.logger.exception('Could not preview report card %s.', report_id)
        problem = "This file can't be previewed."
    return render_template('report_card_preview.html', sheets=sheets, problem=problem,
                           max_rows=PREVIEW_MAX_ROWS, max_columns=PREVIEW_MAX_COLUMNS)

@main_bp.route(
    "/report-cards/<int:report_id>/delete",
    methods=["POST"]
)
def delete_report_card(report_id):
    """Move the report card to the Archives."""
    report = active(Grades).filter_by(id=report_id).first_or_404()
    student_id = report.student_id

    # Only the name columns: a full student row carries the signature image
    student = active(Enrollment).with_entities(Enrollment.last_name, Enrollment.first_name).filter_by(id=student_id).first_or_404()

    try:
        report.archived_at = utc_now()
        log_activity("masterlist", "DELETE", f"Moved the {report.grade_level} report card of {full_name(student)} to the Archives",
                     log_changes({"Student": full_name(student), **log_snapshot(report, LOG_FIELDS[Grades])}, {}))
        db.session.commit()
        flash("Report card moved to the Archives.", "success")

    except Exception:
        db.session.rollback()
        current_app.logger.exception(
            "Failed to archive the report card."
        )
        flash("Could not delete the report card. Please try again.", "danger")

    return redirect(
        url_for("main.student_grades", student_id=student_id)
    )

# Calendar View
@main_bp.route("/calendar")
def calendar():
    return render_template('calendar.html')


CALENDAR_TAGS = {'holiday', 'event', 'exam'}
CALENDAR_MIN_YEAR = 1000   # catches typos like 0026 (same limit as calendar.js)
CALENDAR_MAX_DESCRIPTION = 500
 
 
def is_valid_http_url(url):
    """True for a complete http/https link (blocks things like javascript: links)."""
    try:
        parsed = urlparse(url)
        parsed.port                     # raises on a non-numeric port
    except ValueError:                  # e.g. "http://[bad"
        return False
    return parsed.scheme in ('http', 'https') and bool(parsed.netloc) and not any(c.isspace() for c in url)


def _parse_calendar_payload(data):
    """Validate and clean the JSON body. Returns (values, error)."""
    if not isinstance(data, dict):
        return None, 'Invalid data.'

    def text(name):
        value = data.get(name)
        return value.strip() if isinstance(value, str) else ''

    tag = text('tag').lower()
    if tag not in CALENDAR_TAGS:
        return None, 'Invalid tag.'

    link_url = text('link_url')
    if link_url and (len(link_url) > 2048 or not is_valid_http_url(link_url)):
        return None, 'Enter a valid link beginning with http:// or https://'
    try:
        event_date = datetime.strptime(text('date'), '%Y-%m-%d').date()
        # A missing end date means a single-day event
        end_date = datetime.strptime(text('end_date') or text('date'), '%Y-%m-%d').date()
    except ValueError:
        return None, 'Invalid date.'

    if event_date.year < CALENDAR_MIN_YEAR or end_date.year < CALENDAR_MIN_YEAR:
        return None, 'Invalid date.'
    if end_date < event_date:
        return None, 'End date cannot be before the start date.'

    description = text('description')
    if len(description) > CALENDAR_MAX_DESCRIPTION:
        return None, f'Description must be {CALENDAR_MAX_DESCRIPTION} characters or fewer.'
    return {'event_date': event_date, 'end_date': end_date, 'tag': tag, 'description': description, 'link_url': link_url}, None
 
 
@main_bp.route("/calendar/events", methods=['GET', 'POST'])
def calendar_events():
    if request.method == 'GET':
        events = active(CalendarEvent).order_by(CalendarEvent.event_date.asc(), CalendarEvent.id.asc()).all()
        return jsonify([e.to_dict() for e in events])
 
    values, error = _parse_calendar_payload(request.get_json(silent=True) or {})
    if error:
        return {'error': error}, 400
 
    event = CalendarEvent(**values)
    db.session.add(event)
    log_activity('calendar', 'POST', f'Added {event_label(event)}', log_changes({}, log_snapshot(event, LOG_FIELDS[CalendarEvent])))
    db.session.commit()
    return jsonify(event.to_dict()), 201
 
 
@main_bp.route("/calendar/events/<int:event_id>", methods=['PUT', 'DELETE'])
def calendar_event_detail(event_id):
    event = active(CalendarEvent).filter_by(id=event_id).first_or_404()
 
    if request.method == 'DELETE':
        event.archived_at = utc_now()
        log_activity('calendar', 'DELETE', f'Moved {event_label(event)} to the Archives',
                     log_changes(log_snapshot(event, LOG_FIELDS[CalendarEvent]), {}))
        db.session.commit()
        return {'success': True}
 
    values, error = _parse_calendar_payload(request.get_json(silent=True) or {})
    if error:
        return {'error': error}, 400
 
    before = log_snapshot(event, LOG_FIELDS[CalendarEvent])
    event.event_date = values['event_date']
    event.end_date = values['end_date']
    event.tag = values['tag']
    event.link_url = values['link_url']
    event.description = values['description']
    log_activity('calendar', 'UPDATE', f'Edited {event_label(event)}',
                 log_changes(before, log_snapshot(event, LOG_FIELDS[CalendarEvent])))
    db.session.commit()
    return jsonify(event.to_dict())


# Holidays from Google's Philippine holiday calendar (google_key in .env), shown on the Calendar beside the
# school's own entries. Read-only and never saved; the key stays on the server.
GOOGLE_HOLIDAYS_URL = ('https://www.googleapis.com/calendar/v3/calendars/'
                       'en.philippines%23holiday%40group.v.calendar.google.com/events')
HOLIDAYS_KEEP_SECONDS = 12 * 3600   # holidays rarely change, so Google is asked about twice a day
HOLIDAYS_RETRY_SECONDS = 10 * 60    # after a failure, so a refused key or a down API isn't asked on every page load
HOLIDAYS_TIMEOUT_SECONDS = 4
holidays_cache = {'holidays': [], 'expires': 0.0}
holidays_lock = threading.Lock()


def fetch_google_holidays(key):
    """Public holidays (not observances) from last year to the end of next year, shaped like CalendarEvent.to_dict()."""
    year = school_today().year
    query = urlencode({'key': key, 'timeMin': f'{year - 1}-01-01T00:00:00Z', 'timeMax': f'{year + 2}-01-01T00:00:00Z',
                       'singleEvents': 'true', 'orderBy': 'startTime', 'maxResults': 2500})
    with urlopen(f'{GOOGLE_HOLIDAYS_URL}?{query}', timeout=HOLIDAYS_TIMEOUT_SECONDS) as response:
        items = json.load(response).get('items', [])

    holidays = []
    for item in items:
        start, end = item['start'].get('date'), item['end'].get('date')
        if not (start and end and (item.get('description') or '').startswith('Public holiday')):
            continue
        last = (date.fromisoformat(end) - timedelta(days=1)).isoformat()   # Google's end is the day after
        holidays.append({'date': start, 'end_date': max(start, last), 'tag': 'holiday', 'link_url': '',
                         'description': (item.get('summary') or '')[:CALENDAR_MAX_DESCRIPTION]})
    return holidays


def cached_holidays():
    """The holidays, asked of Google at most once per HOLIDAYS_KEEP_SECONDS. Only one request at a time asks
    (waiting at most the timeout); every other request gets the last list straight away."""
    if time.monotonic() >= holidays_cache['expires'] and holidays_lock.acquire(blocking=False):
        try:
            if time.monotonic() >= holidays_cache['expires']:      # another request may have just refreshed it
                holidays_cache['holidays'] = fetch_google_holidays(os.environ['google_key'])
                holidays_cache['expires'] = time.monotonic() + HOLIDAYS_KEEP_SECONDS
        except Exception as error:      # no key, no network, a timeout, a refused key or an odd reply: the last list stays
            current_app.logger.warning('Could not load holidays from Google: %r', error)
            holidays_cache['expires'] = time.monotonic() + HOLIDAYS_RETRY_SECONDS
        finally:
            holidays_lock.release()
    return holidays_cache['holidays']


@main_bp.route("/calendar/holidays")
def calendar_holidays():
    return jsonify(cached_holidays())


# LINKAGES

FILE_MIME_TYPES = {
    'pdf': 'application/pdf',
    'docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
}
ALLOWED_EXTENSIONS = set(FILE_MIME_TYPES)
MAX_FILE_SIZE = 10 * 1024 * 1024
MAX_TITLE_LENGTH = 150
MAX_LINK_LENGTH = 500


def get_extension(filename):
    return filename.rsplit('.', 1)[1].lower() if '.' in filename else ''
 
 
def clean_url(raw):
    """Return a safe http/https link, or None if it isn't valid."""
    url = (raw or '').strip()
    if not url:
        return None
    if '://' not in url:
        url = 'https://' + url          # "example.com" becomes "https://example.com"
    return url if is_valid_http_url(url) else None
 
 
def read_upload(upload):
    """Check an uploaded file. Returns (filename, data, content_type, error)."""
    if not upload or not upload.filename:
        return None, None, None, 'Please choose a file.'
    ext = get_extension(upload.filename)
    if ext not in ALLOWED_EXTENSIONS:
        return None, None, None, 'Only PDF, DOCX and XLSX files are allowed.'
    base = secure_filename(upload.filename.rsplit('.', 1)[0]) or 'file'
    filename = f"{base}.{ext}"
    if len(filename) > MAX_FILENAME_LENGTH:
        return None, None, None, 'That filename is too long.'
    data = upload.read()
    if not data:
        return None, None, None, 'That file is empty.'
    if len(data) > MAX_FILE_SIZE:
        return None, None, None, 'That file is too large. The maximum size is 10 MB.'
    if not is_real_document(ext, data):
        return None, None, None, f'That file is not a valid {ext.upper()} file.'
    return filename, data, FILE_MIME_TYPES[ext], None


@main_bp.app_errorhandler(413)
def file_too_large(error):
    # Needs app.config['MAX_CONTENT_LENGTH'] to be set in create_app()
    if request.is_json:
        return {'error': 'That request is too large.'}, 413
    if request.endpoint == 'main.enrollment':
        flash('That submission is too large.', 'danger')
        return redirect(url_for('main.enrollment'))
    flash('That file is too large. The maximum size is 10 MB.', 'danger')
    if request.endpoint == 'main.upload_report_card':
        return redirect(url_for('main.student_grades', student_id=request.view_args['student_id']))
    return redirect(url_for('main.linkagefiles'))
 
 
@main_bp.route("/linkagefiles")
def linkagefiles():
    links = active(LinkItem).order_by(LinkItem.created_at.desc()).all()
    files = active(FileItem).order_by(FileItem.uploaded_at.desc()).all()
    pictures = active(PictureItem).order_by(PictureItem.uploaded_at.desc()).all()

    return render_template(
        'linkagefiles.html',
        links=links,
        files=files,
        pictures=pictures
    )
 
 
# ----- Links -----
 
@main_bp.route("/linkage/links/add", methods=['POST'])
def add_link():
    title = request.form.get('title', '').strip()
    url = clean_url(request.form.get('url'))

    if not title or not url:
        flash('Please enter a title and a valid link (http or https).', 'danger')
    elif len(title) > MAX_TITLE_LENGTH or len(url) > MAX_LINK_LENGTH:
        flash(f'Titles can be up to {MAX_TITLE_LENGTH} characters and links up to {MAX_LINK_LENGTH}.', 'danger')
    else:
        link = LinkItem(title=title, url=url)
        db.session.add(link)
        log_activity('linkage', 'POST', f'Added link {named(title)}', log_changes({}, log_snapshot(link, LOG_FIELDS[LinkItem])))
        db.session.commit()
        flash('Link added.', 'success')
    return redirect(url_for('main.linkagefiles'))
 
 
@main_bp.route("/linkage/links/<int:link_id>/edit", methods=['POST'])
def edit_link(link_id):
    link = active(LinkItem).filter_by(id=link_id).first_or_404()
    title = request.form.get('title', '').strip()
    url = clean_url(request.form.get('url'))
 
    if not title or not url:
        flash('Please enter a title and a valid link (http or https).', 'danger')
    elif len(title) > MAX_TITLE_LENGTH or len(url) > MAX_LINK_LENGTH:
        flash(f'Titles can be up to {MAX_TITLE_LENGTH} characters and links up to {MAX_LINK_LENGTH}.', 'danger')
    else:
        before = log_snapshot(link, LOG_FIELDS[LinkItem])
        link.title = title
        link.url = url
        log_activity('linkage', 'UPDATE', f'Edited link {named(title)}', log_changes(before, log_snapshot(link, LOG_FIELDS[LinkItem])))
        db.session.commit()
        flash('Link updated.', 'success')
    return redirect(url_for('main.linkagefiles'))
 
 
# ----- Files -----
 
@main_bp.route("/linkage/files/upload", methods=['POST'])
def upload_file():
    filename, data, content_type, error = read_upload(request.files.get('file'))
    if error:
        flash(error, 'danger')
        return redirect(url_for('main.linkagefiles'))
 
    title = request.form.get('title', '').strip() or filename[:MAX_TITLE_LENGTH]
    if len(title) > MAX_TITLE_LENGTH:
        flash(f'Titles can be up to {MAX_TITLE_LENGTH} characters.', 'danger')
        return redirect(url_for('main.linkagefiles'))
    item = FileItem(title=title, filename=filename, content_type=content_type, size=len(data), data=data)
    db.session.add(item)
    log_activity('linkage', 'POST', f'Uploaded file {named(title)}', log_changes({}, log_snapshot(item, LOG_FIELDS[FileItem])))
    db.session.commit()
    flash('File uploaded.', 'success')
    return redirect(url_for('main.linkagefiles'))
 
 
@main_bp.route("/linkage/files/<int:file_id>/edit", methods=['POST'])
def edit_file(file_id):
    item = active(FileItem).filter_by(id=file_id).first_or_404()
    title = request.form.get('title', '').strip()
    upload = request.files.get('file')
    before = log_snapshot(item, LOG_FIELDS[FileItem])
 
    if not title:
        flash('Please enter a title.', 'danger')
        return redirect(url_for('main.linkagefiles'))
    if len(title) > MAX_TITLE_LENGTH:
        flash(f'Titles can be up to {MAX_TITLE_LENGTH} characters.', 'danger')
        return redirect(url_for('main.linkagefiles'))

    # Optional: replace the stored file with a new one
    if upload and upload.filename:
        filename, data, content_type, error = read_upload(upload)
        if error:
            flash(error, 'danger')
            return redirect(url_for('main.linkagefiles'))
        item.filename = filename
        item.data = data
        item.content_type = content_type
        item.size = len(data)

    item.title = title
    replaced = f' and replaced it with {named(item.filename)}' if upload and upload.filename else ''
    log_activity('linkage', 'UPDATE', f'Edited file {named(title)}{replaced}', log_changes(before, log_snapshot(item, LOG_FIELDS[FileItem])))
    db.session.commit()
    flash('File updated.', 'success')
    return redirect(url_for('main.linkagefiles'))
 
 
@main_bp.route("/linkage/delete", methods=['POST'])
def delete_linkage():
    """Move the ticked links and files to the Archives in one step (the page's delete mode covers both tables).
    Ones already there (e.g. from another tab) are skipped."""
    moved = {}
    for model, noun in ((LinkItem, 'link'), (FileItem, 'file')):
        ids = ticked_ids(f'{noun}_ids')
        items = active(model).filter(model.id.in_(ids)).order_by(model.id).all() if ids else []
        for item in items:
            item.archived_at = utc_now()
            log_activity('linkage', 'DELETE', f'Moved {noun} {named(item.title)} to the Archives',
                         log_changes(log_snapshot(item, LOG_FIELDS[model]), {}))
        if items:
            moved[noun] = len(items)
    db.session.commit()

    total = sum(moved.values())
    if not total:
        flash('Nothing was moved: those items are already in the Archives.', 'warning')
    elif total == 1:
        flash(f'{next(iter(moved)).capitalize()} moved to the Archives.', 'success')
    else:
        counts = ' and '.join(f'{count} {noun}' + ('s' if count > 1 else '') for noun, count in moved.items())
        flash(f'Moved {counts} to the Archives.', 'success')
    return redirect(url_for('main.linkagefiles'))
 
 
@main_bp.route("/linkage/files/<int:file_id>/download")
def download_file(file_id):
    item = unless_archived(FileItem.query.get_or_404(file_id))
    return send_file(
        io.BytesIO(item.data),
        as_attachment=True,
        download_name=item.filename,
        mimetype=item.content_type or 'application/octet-stream',
    )

# ----- Pictures -----

ALLOWED_PICTURE_EXTENSIONS = {'png', 'jpg', 'jpeg', 'webp'}

PICTURE_MIME_TYPES = {
    'png': 'image/png',
    'jpg': 'image/jpeg',
    'jpeg': 'image/jpeg',
    'webp': 'image/webp'
}

MAX_PICTURE_SIZE = 5 * 1024 * 1024  # 5 MB


def read_picture(upload):
    """Validate an image and return its filename, data, MIME type, and error."""

    if not upload or not upload.filename:
        return None, None, None, 'Please choose an image.'

    filename = secure_filename(upload.filename)

    if not filename or '.' not in filename or len(filename) > MAX_FILENAME_LENGTH:
        return None, None, None, 'Invalid image filename.'

    extension = filename.rsplit('.', 1)[1].lower()

    if extension not in ALLOWED_PICTURE_EXTENSIONS:
        return None, None, None, 'Only PNG, JPG, JPEG, and WEBP images are allowed.'

    data = upload.read()

    if not data:
        return None, None, None, 'The selected image is empty.'

    if len(data) > MAX_PICTURE_SIZE:
        return None, None, None, 'Image size must not exceed 5 MB.'

    # Basic file signature validation
    valid_signatures = {
        'png': data.startswith(b'\x89PNG\r\n\x1a\n'),
        'jpg': data.startswith(b'\xff\xd8\xff'),
        'jpeg': data.startswith(b'\xff\xd8\xff'),
        'webp': (
            len(data) >= 12
            and data[:4] == b'RIFF'
            and data[8:12] == b'WEBP'
        )
    }

    if not valid_signatures[extension]:
        return None, None, None, 'The uploaded file is not a valid image.'

    return filename, data, PICTURE_MIME_TYPES[extension], None


@main_bp.route("/linkage/pictures/upload", methods=['POST'])
def upload_picture():
    filename, data, content_type, error = read_picture(
        request.files.get('picture')
    )

    if error:
        flash(error, 'danger')
        return redirect(url_for('main.linkagefiles'))

    title = request.form.get('title', '').strip()

    if not title:
        flash('Please enter a picture title.', 'danger')
        return redirect(url_for('main.linkagefiles'))
    if len(title) > MAX_TITLE_LENGTH:
        flash(f'Titles can be up to {MAX_TITLE_LENGTH} characters.', 'danger')
        return redirect(url_for('main.linkagefiles'))

    try:
        picture = PictureItem(
            title=title,
            filename=filename,
            content_type=content_type,
            size=len(data),
            data=data
        )

        db.session.add(picture)
        log_activity('linkage', 'POST', f'Uploaded picture {named(title)}', log_changes({}, log_snapshot(picture, LOG_FIELDS[PictureItem])))
        db.session.commit()

        flash('Picture uploaded successfully.', 'success')

    except Exception:
        db.session.rollback()
        current_app.logger.exception(
            "Failed to upload picture to the database."
        )
        flash('Could not upload the picture. Please try again.', 'danger')

    return redirect(url_for('main.linkagefiles'))


@main_bp.route("/linkage/pictures/<int:picture_id>/view")
def view_picture(picture_id):
    picture = unless_archived(PictureItem.query.get_or_404(picture_id))

    if not picture.data:
        abort(404)

    return send_file(
        BytesIO(picture.data),
        mimetype=picture.content_type or 'application/octet-stream',
        as_attachment=False
    )


@main_bp.route(
    "/linkage/pictures/<int:picture_id>/delete",
    methods=['POST']
)
def delete_picture(picture_id):
    picture = active(PictureItem).filter_by(id=picture_id).first_or_404()

    try:
        picture.archived_at = utc_now()
        log_activity('linkage', 'DELETE', f'Moved picture {named(picture.title)} to the Archives',
                     log_changes(log_snapshot(picture, LOG_FIELDS[PictureItem]), {}))
        db.session.commit()

        flash('Picture moved to the Archives.', 'success')

    except Exception:
        db.session.rollback()
        current_app.logger.exception(
            "Failed to archive the picture."
        )
        flash('Could not delete the picture. Please try again.', 'danger')

    return redirect(url_for('main.linkagefiles'))


# ARCHIVES

# The kind in an archive URL: (model, name used in messages, activity log area, column that names the item;
# None for a student, named by their full name)
ARCHIVE_KINDS = {
    'students': (Enrollment, 'Student', 'masterlist', None),
    'report-cards': (Grades, 'Report card', 'masterlist', 'original_filename'),
    'events': (CalendarEvent, 'Event', 'calendar', 'description'),
    'links': (LinkItem, 'Link', 'linkage', 'title'),
    'files': (FileItem, 'File', 'linkage', 'title'),
    'pictures': (PictureItem, 'Picture', 'linkage', 'title'),
    'metrics': (YearlyMetric, 'Yearly metric', 'metrics', 'school_year'),
}


def archived(model):
    """Rows in the Archives, most recently deleted first."""
    return model.query.filter(model.archived_at.isnot(None)).order_by(model.archived_at.desc())


def archived_item_name(label, values, name_column):
    """e.g. file "Memo", as log entries name an archived item."""
    name = getattr(values, name_column) if name_column else full_name(values)
    return f'{label.lower()} {named(name)}'.strip()     # an event can have no description


def delete_archived_rows(model, rows):
    """rows.delete(). A student's report cards, archived or not, go first in the same transaction: the foreign key
    refuses to leave them without their student. Only those of the students rows still matches are touched."""
    if model is Enrollment:
        Grades.query.filter(Grades.student_id.in_(rows.with_entities(Enrollment.id))).delete(synchronize_session=False)
    return rows.delete()


@main_bp.route("/archives")
def archives():
    # Only the columns the page shows: a full report card row carries the file itself
    report_cards = archived(Grades).outerjoin(Enrollment, Grades.student_id == Enrollment.id).with_entities(
        Grades.id, Grades.grade_level, Grades.original_filename, Grades.archived_at,
        Enrollment.last_name, Enrollment.first_name,
    ).all()

    # Each student with the report cards archived with them; ones deleted on their own before are under Report Cards
    students = archived(Enrollment).with_entities(
        Enrollment.id, Enrollment.last_name, Enrollment.first_name, Enrollment.lrn_no, Enrollment.grade_level,
        Enrollment.archived_at,
    ).all()
    cards = {}
    # No archived students, no query: each one is a round trip to the cloud database
    for card in active(Grades).filter(Grades.student_id.in_([s.id for s in students])).with_entities(
            Grades.id, Grades.student_id, Grades.grade_level, Grades.original_filename).order_by(Grades.id) if students else ():
        cards.setdefault(card.student_id, []).append(card)
    students = [SimpleNamespace(**s._asdict(), name=full_name(s), report_cards=cards.get(s.id, [])) for s in students]

    return render_template(
        'archives.html',
        students=students,
        report_cards=report_cards,
        events=archived(CalendarEvent).all(),
        links=archived(LinkItem).all(),
        files=archived(FileItem).all(),
        pictures=archived(PictureItem).all(),
        metrics=archived(YearlyMetric).all(),
    )


def change_archived(kind, restore):
    """Restores the ticked archived items (or one row's, from its menu), or deletes them for good.
    An item that isn't archived is never touched."""
    if kind not in ARCHIVE_KINDS:
        abort(404)
    model, label, area, name_column = ARCHIVE_KINDS[kind]
    ids = ticked_ids()

    # Queries, so a report card's file is never loaded: only the columns the log lists
    columns = LOG_FIELDS[model]
    rows = model.query.filter(model.id.in_(ids), model.archived_at.isnot(None))
    found = rows.with_entities(*[getattr(model, column) for column in columns]).order_by(model.id).all() if ids else []
    changed = bool(found) and (rows.update({'archived_at': None}) if restore else delete_archived_rows(model, rows))

    # Nothing changed when the items already left the Archives, e.g. a second click or another open tab
    if not changed:
        flash('That item is no longer in the Archives.' if len(ids) <= 1 else 'Those items are no longer in the Archives.',
              'warning')
        return redirect(url_for('main.archives'))

    for values in found:
        snapshot = log_snapshot(values, columns)
        item = archived_item_name(label, values, name_column)
        if restore:
            # The item itself is unchanged, so its values are listed as they are
            details = [['Status', 'In the Archives', 'Restored']] + [[field, value, value] for field, value in snapshot.items() if value]
            log_activity(area, 'UPDATE', f'Restored {item} from the Archives', details)
        else:
            log_activity(area, 'DELETE', f'Permanently deleted {item}', log_changes(snapshot, {}))
    db.session.commit()
    count, plural = len(found), label.lower() + 's'
    if restore:
        flash(f'{label} restored.' if count == 1 else f'Restored {count} {plural}.', 'success')
    else:
        flash(f'{label} deleted permanently.' if count == 1 else f'Deleted {count} {plural} permanently.', 'success')
    return redirect(url_for('main.archives'))


@main_bp.route("/archives/<kind>/restore", methods=['POST'])
def restore_archived(kind):
    return change_archived(kind, restore=True)


@main_bp.route("/archives/<kind>/delete", methods=['POST'])
def delete_archived(kind):
    # The popup's "I understand" box: ticked there before the button unlocks, and checked again here
    if request.form.get('understood') != 'yes':
        flash('Tick "I understand" to delete permanently.', 'danger')
        return redirect(url_for('main.archives'))
    return change_archived(kind, restore=False)


@main_bp.route('/welcome')
def landing():
    return render_template('landing.html')


# ACCOUNTS
# A Super Admin or an Admin creates the accounts of authorized personnel, changes their names, roles and passwords,
# and deletes them. An Admin does so only for accounts below Super Admin; a Principal can only look at the list.
USERNAME_PATTERN = re.compile(r'[A-Za-z0-9._-]{3,50}')
MAX_FULL_NAME_LENGTH = 100
MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 128
DELETE_ACCOUNT_WORD = 'confirm'     # typed in the delete popup, so an account is never deleted by a stray click


def account_values(form, user=None):
    """The name, username and role fields of a submitted form, and what is wrong with them."""
    values = {
        'full_name': ' '.join(form.get('full_name', '').split()),
        'username': form.get('username', '').strip(),
        'role': form.get('role', ''),
    }
    errors = []
    if not values['full_name'] or len(values['full_name']) > MAX_FULL_NAME_LENGTH:
        errors.append(f'Enter a name of up to {MAX_FULL_NAME_LENGTH} characters.')
    # An older username outside the rule can stay as it is
    if values['username'] != (user.username if user else None) and not USERNAME_PATTERN.fullmatch(values['username']):
        errors.append('A username is 3 to 50 letters, numbers, dots, dashes or underscores.')
    elif User.query.filter(db.func.lower(User.username) == values['username'].lower(),
                           User.id != (user.id if user else 0)).first():
        errors.append('That username is already taken.')
    if values['role'] not in ROLES:
        errors.append('Choose a role.')
    elif values['role'] not in assignable_roles(session.get('role')):
        errors.append('You can only give your own role or a lower one.')
    return values, errors


def password_errors(form):
    password = form.get('password', '')
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        return [f'A password is {MIN_PASSWORD_LENGTH} to {MAX_PASSWORD_LENGTH} characters.']
    if password != form.get('confirm_password', ''):
        return ['The two passwords do not match.']
    return []


def outranks_you(user):
    """True for an account above your own role (a Super Admin's, for an Admin), which you may not edit, give a
    new password or delete, as you may not create one."""
    role = session.get('role')
    return role != SUPER_ADMIN and user.role not in assignable_roles(role)


def account_delete_problem(user):
    """Why this user may not delete the account, or None. Never your own (nobody locks themselves out, and the
    last Super Admin stays), and only your own role or a lower one, as when creating."""
    if user.id == session.get('user_id'):
        return 'You cannot delete your own account.'
    if outranks_you(user):
        return 'You can only delete accounts with your own role or a lower one.'
    return None


def save_account(success_message):
    """Commits, or reports a username taken in the meantime by another save."""
    try:
        db.session.commit()
        flash(success_message, 'success')
    except IntegrityError:
        db.session.rollback()
        flash('That username is already taken.', 'danger')


@main_bp.route('/accounts')
def accounts():
    users = User.query.order_by(User.username).all()
    return render_template('accounts.html', users=users, roles=ROLES, assignable=assignable_roles(session.get('role')),
                           min_password=MIN_PASSWORD_LENGTH,
                           max_password=MAX_PASSWORD_LENGTH, max_name=MAX_FULL_NAME_LENGTH,
                           username_pattern=USERNAME_PATTERN.pattern,
                           outranks_you=outranks_you, delete_problem=account_delete_problem,
                           delete_word=DELETE_ACCOUNT_WORD)


@main_bp.route('/accounts/create', methods=['POST'])
def create_account():
    values, errors = account_values(request.form)
    errors += password_errors(request.form)
    if errors:
        flash(' '.join(errors), 'danger')
        return redirect(url_for('main.accounts'))

    user = User(**values)
    user.set_password(request.form['password'])
    db.session.add(user)
    save_account(f'Account created for {values["full_name"]}.')
    return redirect(url_for('main.accounts'))


@main_bp.route('/accounts/<int:user_id>/edit', methods=['POST'])
def edit_account(user_id):
    user = User.query.get_or_404(user_id)
    if outranks_you(user):
        flash('You can only edit accounts with your own role or a lower one.', 'danger')
        return redirect(url_for('main.accounts'))
    values, errors = account_values(request.form, user)
    if (user.role == SUPER_ADMIN and values['role'] != SUPER_ADMIN
            and User.query.filter_by(role=SUPER_ADMIN).count() == 1):
        errors.append('This is the only Super Admin, so its role cannot change. Make another account Super Admin first.')
    if errors:
        flash(' '.join(errors), 'danger')
        return redirect(url_for('main.accounts'))

    for column, value in values.items():
        setattr(user, column, value)
    save_account(f'Saved the changes to {values["full_name"]}.')
    # Someone who just gave themselves a role without the Accounts page can no longer open it
    if user.id == session['user_id'] and not can(user.role, 'view_accounts'):
        return redirect(url_for('main.index'))
    return redirect(url_for('main.accounts'))


@main_bp.route('/accounts/<int:user_id>/password', methods=['POST'])
def change_account_password(user_id):
    user = User.query.get_or_404(user_id)
    if outranks_you(user):     # a new password would hand over the account
        flash('You can only change the password of accounts with your own role or a lower one.', 'danger')
        return redirect(url_for('main.accounts'))
    errors = password_errors(request.form)
    if errors:
        flash(' '.join(errors), 'danger')
        return redirect(url_for('main.accounts'))

    user.set_password(request.form['password'])
    save_account(f'Password changed for {user.full_name or user.username}.')
    if user.id == session['user_id']:   # the new password ends every other login of this account, not this one
        session['pw'] = password_fingerprint(user)
    return redirect(url_for('main.accounts'))


@main_bp.route('/accounts/<int:user_id>/delete', methods=['POST'])
def delete_account(user_id):
    """Deletes for good: accounts never go to the Archives. Its owner is signed out on their next click
    (sync_session_with_account); their activity log entries keep the username they copied."""
    user = db.session.get(User, user_id)
    if user is None:    # a second click, or another tab deleted it first
        flash('That account is already deleted.', 'success')
        return redirect(url_for('main.accounts'))
    name = user.full_name or user.username
    problem = account_delete_problem(user)
    if request.form.get('confirm', '').strip() != DELETE_ACCOUNT_WORD:
        problem = f'Type "{DELETE_ACCOUNT_WORD}" to delete the account of {name}.'
    if problem:
        flash(problem, 'danger')
    else:
        db.session.delete(user)
        db.session.commit()
        flash(f'Deleted the account of {name} permanently.', 'success')
    return redirect(url_for('main.accounts'))