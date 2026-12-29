from datetime import date
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import or_
from sqlalchemy.orm import Session, aliased

from app.models.acr import ACRReport
from app.models.class_ import Class
from app.models.coordinator_assignment import CoordinatorAssignment
from app.models.grade import Grade
from app.models.monthly_report import MonthlyReport
from app.models.observation import Observation
from app.models.subject import Subject
from app.models.teacher_assignment import TeacherAssignment
from app.models.user import User

VALID_SCHOOL_LEVELS = ["primary", "secondary", "higher_secondary"]


def get_allowed_sections(user: User, db: Session) -> dict:
    if user.designation == "principal":
        return {"primary": True, "secondary": True, "all_grades": True}

    assignments = db.query(CoordinatorAssignment).filter(
        CoordinatorAssignment.user_id == user.user_id,
        CoordinatorAssignment.coordinator_type.in_(["chief_primary", "chief_secondary"])
    ).all()

    if not assignments:
        raise HTTPException(
            status_code=403,
            detail="Only principal or chief coordinators can access this endpoint"
        )

    coord_types = {a.coordinator_type for a in assignments}
    has_primary = "chief_primary" in coord_types
    has_secondary = "chief_secondary" in coord_types
    return {
        "primary": has_primary,
        "secondary": has_secondary,
        "all_grades": has_primary and has_secondary,
    }


def _grade_condition(sections: dict):
    if sections["all_grades"]:
        return None
    if sections["primary"]:
        return Grade.grade_number.between(1, 5)
    return Grade.grade_number >= 6


def _validate_school_level(school_level: Optional[str]):
    if school_level and school_level not in VALID_SCHOOL_LEVELS:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid school_level. Must be one of: {VALID_SCHOOL_LEVELS}"
        )


def _validate_sort(sort_by: str, sort_columns: dict, sort_order: str):
    if sort_by not in sort_columns:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid sort_by. Must be one of: {list(sort_columns.keys())}"
        )
    if sort_order.lower() not in ("asc", "desc"):
        raise HTTPException(status_code=400, detail="sort_order must be 'asc' or 'desc'")


def _apply_sort(query, column, sort_order: str):
    if sort_order.lower() == "asc":
        return query.order_by(column.asc())
    return query.order_by(column.desc())


def _get_user_ids_for_grade_filters(
    db: Session,
    grade_condition=None,
    grade_id: Optional[int] = None,
    school_level: Optional[str] = None,
) -> set:
    filters = []
    if grade_condition is not None:
        filters.append(grade_condition)
    if grade_id is not None:
        filters.append(Grade.grade_id == grade_id)
    if school_level is not None:
        filters.append(Grade.school_level == school_level)

    teacher_user_ids = [
        row[0]
        for row in (
            db.query(TeacherAssignment.user_id)
            .join(Class, TeacherAssignment.class_id == Class.class_id)
            .join(Grade, Class.grade_id == Grade.grade_id)
            .filter(*filters)
            .distinct()
            .all()
        )
    ]

    peer_user_ids = [
        row[0]
        for row in (
            db.query(CoordinatorAssignment.user_id)
            .join(Grade, CoordinatorAssignment.grade_id == Grade.grade_id)
            .filter(
                CoordinatorAssignment.coordinator_type == "peer",
                *filters,
            )
            .distinct()
            .all()
        )
    ]

    return set(teacher_user_ids) | set(peer_user_ids)


# ─── Observations ─────────────────────────────────────────────────────────────

def get_section_observations(
    current_user: User,
    db: Session,
    search: Optional[str] = None,
    status: Optional[str] = None,
    observee_id: Optional[int] = None,
    observer_id: Optional[int] = None,
    subject_id: Optional[int] = None,
    class_id: Optional[int] = None,
    grade_id: Optional[int] = None,
    school_level: Optional[str] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    sort_by: str = "observed_at",
    sort_order: str = "desc",
    limit: int = 50,
    offset: int = 0,
) -> list:
    sections = get_allowed_sections(current_user, db)
    _validate_school_level(school_level)

    Observee = aliased(User)
    Observer = aliased(User)

    query = (
        db.query(Observation)
        .join(Class, Observation.class_id == Class.class_id)
        .join(Grade, Class.grade_id == Grade.grade_id)
        .join(Subject, Observation.subject_id == Subject.subject_id)
        .join(Observee, Observation.observee_id == Observee.user_id)
        .join(Observer, Observation.observer_id == Observer.user_id)
    )

    grade_filter = _grade_condition(sections)
    if grade_filter is not None:
        query = query.filter(grade_filter)

    if status:
        query = query.filter(Observation.status == status)
    if observee_id is not None:
        query = query.filter(Observation.observee_id == observee_id)
    if observer_id is not None:
        query = query.filter(Observation.observer_id == observer_id)
    if subject_id is not None:
        query = query.filter(Observation.subject_id == subject_id)
    if class_id is not None:
        query = query.filter(Observation.class_id == class_id)
    if grade_id is not None:
        query = query.filter(Grade.grade_id == grade_id)
    if school_level is not None:
        query = query.filter(Grade.school_level == school_level)
    if date_from is not None:
        query = query.filter(Observation.observed_at >= date_from)
    if date_to is not None:
        query = query.filter(Observation.observed_at <= date_to)

    if search and search.strip():
        pattern = f"%{search.strip()}%"
        query = query.filter(
            or_(
                (Observee.first_name + " " + Observee.last_name).ilike(pattern),
                (Observer.first_name + " " + Observer.last_name).ilike(pattern),
                Subject.subject_name.ilike(pattern),
                Observation.topic.ilike(pattern),
                Observation.status.ilike(pattern),
            )
        )

    sort_columns = {
        "observed_at": Observation.observed_at,
        "submitted_at": Observation.submitted_at,
        "status": Observation.status,
        "observation_id": Observation.observation_id,
    }
    _validate_sort(sort_by, sort_columns, sort_order)

    query = _apply_sort(query, sort_columns[sort_by], sort_order)
    return query.order_by(Observation.observation_id.desc()).offset(offset).limit(limit).all()


# ─── ACR Reports ──────────────────────────────────────────────────────────────

def get_section_acrs(
    current_user: User,
    db: Session,
    search: Optional[str] = None,
    academic_year: Optional[str] = None,
    status: Optional[str] = None,
    grade: Optional[str] = None,
    reported_id: Optional[int] = None,
    reporter_id: Optional[int] = None,
    grade_id: Optional[int] = None,
    school_level: Optional[str] = None,
    min_percentage: Optional[float] = None,
    max_percentage: Optional[float] = None,
    sort_by: str = "acr_id",
    sort_order: str = "desc",
    limit: int = 50,
    offset: int = 0,
) -> list:
    sections = get_allowed_sections(current_user, db)
    _validate_school_level(school_level)

    grade_filter = _grade_condition(sections)

    Reported = aliased(User)
    Reporter = aliased(User)

    query = (
        db.query(ACRReport)
        .join(Reported, ACRReport.reported_id == Reported.user_id)
        .join(Reporter, ACRReport.reporter_id == Reporter.user_id)
    )

    if grade_filter is not None or grade_id is not None or school_level is not None:
        section_user_ids = _get_user_ids_for_grade_filters(
            db,
            grade_condition=grade_filter,
            grade_id=grade_id,
            school_level=school_level,
        )
        if not section_user_ids:
            return []
        query = query.filter(ACRReport.reported_id.in_(section_user_ids))

    if academic_year:
        query = query.filter(ACRReport.academic_year == academic_year)
    if status:
        query = query.filter(ACRReport.status == status)
    if grade:
        query = query.filter(ACRReport.grade == grade)
    if reported_id is not None:
        query = query.filter(ACRReport.reported_id == reported_id)
    if reporter_id is not None:
        query = query.filter(ACRReport.reporter_id == reporter_id)
    if min_percentage is not None:
        query = query.filter(ACRReport.percentage >= min_percentage)
    if max_percentage is not None:
        query = query.filter(ACRReport.percentage <= max_percentage)

    if search and search.strip():
        pattern = f"%{search.strip()}%"
        query = query.filter(
            or_(
                (Reported.first_name + " " + Reported.last_name).ilike(pattern),
                (Reporter.first_name + " " + Reporter.last_name).ilike(pattern),
                ACRReport.academic_year.ilike(pattern),
                ACRReport.grade.ilike(pattern),
                ACRReport.status.ilike(pattern),
            )
        )

    sort_columns = {
        "acr_id": ACRReport.acr_id,
        "submitted_at": ACRReport.submitted_at,
        "percentage": ACRReport.percentage,
        "total_marks": ACRReport.total_marks,
        "academic_year": ACRReport.academic_year,
        "status": ACRReport.status,
    }
    _validate_sort(sort_by, sort_columns, sort_order)

    query = _apply_sort(query, sort_columns[sort_by], sort_order)
    return query.order_by(ACRReport.acr_id.desc()).offset(offset).limit(limit).all()


# ─── Monthly Reports (Principal: all grades) ──────────────────────────────────

def get_all_monthly_reports(
    current_user: User,
    db: Session,
    search: Optional[str] = None,
    user_id: Optional[int] = None,
    month: Optional[int] = None,
    year: Optional[int] = None,
    status: Optional[str] = None,
    grade_id: Optional[int] = None,
    school_level: Optional[str] = None,
    min_score: Optional[float] = None,
    max_score: Optional[float] = None,
    sort_by: str = "report_id",
    sort_order: str = "desc",
    limit: int = 50,
    offset: int = 0,
) -> list:
    if current_user.designation != "principal":
        raise HTTPException(
            status_code=403,
            detail="Only principal can view all monthly reports"
        )

    _validate_school_level(school_level)

    Teacher = aliased(User)
    query = db.query(MonthlyReport).join(Teacher, MonthlyReport.user_id == Teacher.user_id)

    if grade_id is not None or school_level is not None:
        matching_user_ids = _get_user_ids_for_grade_filters(
            db,
            grade_id=grade_id,
            school_level=school_level,
        )
        if not matching_user_ids:
            return []
        query = query.filter(MonthlyReport.user_id.in_(matching_user_ids))

    if user_id is not None:
        query = query.filter(MonthlyReport.user_id == user_id)
    if month is not None:
        query = query.filter(MonthlyReport.month == month)
    if year is not None:
        query = query.filter(MonthlyReport.year == year)
    if status:
        query = query.filter(MonthlyReport.status == status)
    if min_score is not None:
        query = query.filter(MonthlyReport.average_score >= min_score)
    if max_score is not None:
        query = query.filter(MonthlyReport.average_score <= max_score)

    if search and search.strip():
        pattern = f"%{search.strip()}%"
        query = query.filter(
            or_(
                (Teacher.first_name + " " + Teacher.last_name).ilike(pattern),
                MonthlyReport.status.ilike(pattern),
                MonthlyReport.ai_suggestions.ilike(pattern),
                MonthlyReport.human_suggestions.ilike(pattern),
            )
        )

    sort_columns = {
        "report_id": MonthlyReport.report_id,
        "year": MonthlyReport.year,
        "month": MonthlyReport.month,
        "average_score": MonthlyReport.average_score,
        "total_observations": MonthlyReport.total_observations,
        "generated_at": MonthlyReport.generated_at,
        "approved_at": MonthlyReport.approved_at,
        "status": MonthlyReport.status,
    }
    _validate_sort(sort_by, sort_columns, sort_order)

    query = _apply_sort(query, sort_columns[sort_by], sort_order)
    return query.order_by(MonthlyReport.report_id.desc()).offset(offset).limit(limit).all()
