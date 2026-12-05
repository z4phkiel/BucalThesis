from backend import db
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime, timezone
from sqlalchemy.dialects.mysql import MEDIUMBLOB
from sqlalchemy.orm import deferred


def utc_now():
    """The time in UTC with no time zone attached, as every DateTime column stores it.
    Same result as datetime.utcnow(), which is deprecated since Python 3.12."""
    return datetime.now(timezone.utc).replace(tzinfo=None)

# Account roles: stored value -> label. What each may do is in permissions.py.
# Least powerful first: a dropdown with no option selected falls on its first one.
SUPER_ADMIN = 'super_admin'
ROLES = {'faculty': 'Faculty', 'principal': 'Principal', 'admin': 'Admin', SUPER_ADMIN: 'Super Admin'}


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(50), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False) # Stores the scrambled password
    role = db.Column(db.String(20), default='admin')  # a key of ROLES
    full_name = db.Column(db.String(100), nullable=True)
    activity_seen = db.Column(db.JSON, nullable=True)  # area -> id of the newest activity entry this user has seen there

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class Enrollment(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    school_year = db.Column(db.String(20))
    grade_level = db.Column(db.String(20))
    has_lrn = db.Column(db.String(5))
    is_returning = db.Column(db.String(5))
    psa_birth_cert_no = db.Column(db.String(50))
    lrn_no = db.Column(db.String(12))

    last_name = db.Column(db.String(100))
    first_name = db.Column(db.String(100))
    middle_name = db.Column(db.String(100))
    extension_name = db.Column(db.String(20))

    birthdate = db.Column(db.Date)
    birth_place = db.Column(db.String(150))
    sex = db.Column(db.String(10))
    age = db.Column(db.Integer)
    mother_tongue = db.Column(db.String(50))

    is_ip = db.Column(db.String(5))
    ip_community = db.Column(db.String(100))
    is_4ps = db.Column(db.String(5))
    four_ps_id_no = db.Column(db.String(20))

    is_lwd = db.Column(db.String(5))
    disabilities = db.Column(db.Text)

    current_house_no = db.Column(db.String(50))
    current_street_name = db.Column(db.String(100))
    current_barangay = db.Column(db.String(100))
    current_municipality_city = db.Column(db.String(100))
    current_province = db.Column(db.String(100))
    current_country = db.Column(db.String(100))
    current_zip_code = db.Column(db.String(4))

    same_address = db.Column(db.String(5))
    perm_house_no = db.Column(db.String(50))
    perm_street_name = db.Column(db.String(100))
    perm_barangay = db.Column(db.String(100))
    perm_municipality_city = db.Column(db.String(100))
    perm_province = db.Column(db.String(100))
    perm_country = db.Column(db.String(100))
    perm_zip_code = db.Column(db.String(4))

    father_last_name = db.Column(db.String(100))
    father_first_name = db.Column(db.String(100))
    father_middle_name = db.Column(db.String(100))
    father_contact_number = db.Column(db.String(20))

    mother_maiden_last_name = db.Column(db.String(100))
    mother_maiden_first_name = db.Column(db.String(100))
    mother_maiden_middle_name = db.Column(db.String(100))
    mother_maiden_contact_number = db.Column(db.String(20))

    legal_guardian_last_name = db.Column(db.String(100))
    legal_guardian_first_name = db.Column(db.String(100))
    legal_guardian_middle_name = db.Column(db.String(100))
    legal_guardian_contact_number = db.Column(db.String(20))

    last_grade_completed = db.Column(db.String(5))
    last_school_year_completed = db.Column(db.String(20))
    last_school_attended = db.Column(db.String(150))
    school_id = db.Column(db.String(6))

    semester = db.Column(db.String(20))
    track = db.Column(db.String(100))
    strand = db.Column(db.String(100))

    distance_learning_modalities = db.Column(db.Text)
    # Up to 64 KB each, so lists like the Masterlist skip it; it loads only when one student's form shows it
    signature_data = deferred(db.Column(db.Text))

    parent_guardian_name = db.Column(db.String(150))
    date_signed = db.Column(db.Date)

    date_submitted = db.Column(db.DateTime, default=utc_now)
    archived_at = db.Column(db.DateTime, nullable=True)     # NULL = active; set when archived, which moves the student and their report cards to the Archives

    def __repr__(self):
        return f'<Enrollment {self.last_name}, {self.first_name}>'


class YearlyMetric(db.Model):
    __tablename__ = 'yearly_metric'
    
    id = db.Column(db.Integer, primary_key=True)
    school_year = db.Column(db.String(20), nullable=False)
    promotion_rate = db.Column(db.Float)
    cohort_survival_rate = db.Column(db.Float)
    completion_rate = db.Column(db.Float)
    transition_rate = db.Column(db.Float)
    dropout_rate = db.Column(db.Float)
    graduation_rate = db.Column(db.Float)
    retention_rate = db.Column(db.Float)
    enrollee_count = db.Column(db.Integer)
    abnormal_reason = db.Column(db.String(255))     # why the forecast should leave this year out (e.g. a pandemic); blank for a normal year
    archived_at = db.Column(db.DateTime, nullable=True)     # NULL = active; set when moved to the Archives, which takes it out of the table and the forecast

    def __repr__(self):
        return f'<YearlyMetric {self.school_year}>'

class ActivityLog(db.Model):
    """One add, change or delete on the Masterlist, Calendar or Linkage/Files, shown in the sidebar's activity card."""
    __tablename__ = 'activity_log'

    id = db.Column(db.Integer, primary_key=True)
    created_at = db.Column(db.DateTime, default=utc_now, nullable=False)
    username = db.Column(db.String(50), nullable=False)     # a copy, so the entry still says who after the account is gone
    area = db.Column(db.String(20), nullable=False)         # masterlist / calendar / linkage / metrics
    action = db.Column(db.String(10), nullable=False)       # POST / UPDATE / DELETE
    description = db.Column(db.String(255), nullable=False)
    details = db.Column(db.JSON, nullable=True)       # [[label, old value, new value], ...]; NULL on entries made before details were kept

    def __repr__(self):
        return f'<ActivityLog {self.action} {self.area}>'

class Grades(db.Model):
    __tablename__ = 'student_grades'

    id = db.Column(db.Integer, primary_key=True)

    student_id = db.Column(
        db.Integer,
        db.ForeignKey("enrollment.id"),
        nullable=False
    )

    grade_level = db.Column(db.String(30), nullable=False)
    original_filename = db.Column(db.String(255), nullable=False)
    stored_filename = db.Column(db.String(255), nullable=False)
    

    # MEDIUMBLOB (16 MB) for the 10 MB files allowed, like the other file columns; a plain LargeBinary is a 64 KB BLOB on MySQL.
    # Deferred: loaded only when a report card is viewed or downloaded, not for the grades page's list.
    file_data = deferred(db.Column(db.LargeBinary().with_variant(MEDIUMBLOB(), 'mysql'), nullable=True))
    mime_type = db.Column(db.String(100), nullable=True)

    uploaded_at = db.Column(db.DateTime, default=utc_now)
    archived_at = db.Column(db.DateTime, nullable=True)     # NULL = active; set when deleted, which moves it to the Archives

    __table_args__ = (
        db.UniqueConstraint(
            'student_id',
            'grade_level',
            name="unique_student_grade_level"
        ),
    )
class CalendarEvent(db.Model):
    __tablename__ = 'calendar_events'
 
    id = db.Column(db.Integer, primary_key=True)
    event_date = db.Column(db.Date, nullable=False, index=True)
    end_date = db.Column(db.Date, nullable=True)            # NULL on older rows = single day
    tag = db.Column(db.String(20), nullable=False)          # holiday / event / exam
    link_url = db.Column(db.String(2048), nullable=True)
    description = db.Column(db.Text, default='')
    created_at = db.Column(db.DateTime, default=utc_now)
    archived_at = db.Column(db.DateTime, nullable=True)     # NULL = active; set when deleted, which moves it to the Archives
 
    def to_dict(self):
        return {
            'id': self.id,
            'date': self.event_date.strftime('%Y-%m-%d'),
            'end_date': (self.end_date or self.event_date).strftime('%Y-%m-%d'),
            'tag': self.tag,
            'link_url': self.link_url,
            'description': self.description or '',
        }


class LinkItem(db.Model):
    __tablename__ = 'link_item'
 
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(150), nullable=False)
    url = db.Column(db.String(500), nullable=False)
    created_at = db.Column(db.DateTime, default=utc_now)
    archived_at = db.Column(db.DateTime, nullable=True)     # NULL = active; set when deleted, which moves it to the Archives
 
    def __repr__(self):
        return f'<LinkItem {self.title}>'
 
 
class FileItem(db.Model):
    __tablename__ = 'file_item'
 
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(150), nullable=False)
    filename = db.Column(db.String(255), nullable=False)
    content_type = db.Column(db.String(150))
    size = db.Column(db.Integer)
    uploaded_at = db.Column(db.DateTime, default=utc_now)
    archived_at = db.Column(db.DateTime, nullable=True)     # NULL = active; set when deleted, which moves it to the Archives
 
    data = deferred(db.Column(db.LargeBinary().with_variant(MEDIUMBLOB(), 'mysql'), nullable=False))
 
    def __repr__(self):
        return f'<FileItem {self.title}>'


class PictureItem(db.Model):
    __tablename__ = 'picture_item'

    id = db.Column(db.Integer, primary_key=True)

    title = db.Column(db.String(150), nullable=False)
    filename = db.Column(db.String(255), nullable=False)

    content_type = db.Column(db.String(100), nullable=False)
    size = db.Column(db.Integer, nullable=False)

    # Store the actual image inside MySQL
    data = deferred(
        db.Column(
            db.LargeBinary().with_variant(MEDIUMBLOB(), 'mysql'),
            nullable=False
        )
    )

    uploaded_at = db.Column(db.DateTime, default=utc_now)
    archived_at = db.Column(db.DateTime, nullable=True)     # NULL = active; set when deleted, which moves it to the Archives

    def __repr__(self):
        return f'<PictureItem {self.title}>'