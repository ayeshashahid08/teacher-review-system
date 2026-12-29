import calendar
from datetime import date
from typing import Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.observation import Observation
from app.models.user import User

PENDING_STATUSES = {
    "submitted",
    "substitute_needed",
    "stage1_in_progress",
    "stage2_in_progress",
}


def get_monthly_observation_counts(
    db: Session,
    user_id: Optional[int] = None,
    month: Optional[int] = None,
    year: Optional[int] = None,
) -> dict:
    today = date.today()
    target_month = month or today.month
    target_year = year or today.year

    start_date = date(target_year, target_month, 1)
    last_day = calendar.monthrange(target_year, target_month)[1]
    end_date = date(target_year, target_month, last_day)

    if user_id is not None:
        teacher = db.query(User).filter(User.user_id == user_id).first()
        if not teacher:
            raise HTTPException(status_code=404, detail="Teacher not found")
        teachers = [teacher]
    else:
        teachers = (
            db.query(User)
            .filter(User.designation == "teacher", User.is_active == True)
            .order_by(User.first_name.asc(), User.last_name.asc())
            .all()
        )

    teacher_ids = [t.user_id for t in teachers]
    observations = []
    if teacher_ids:
        observations = (
            db.query(Observation)
            .filter(
                Observation.observee_id.in_(teacher_ids),
                Observation.observed_at >= start_date,
                Observation.observed_at <= end_date,
            )
            .all()
        )

    counts_by_teacher = {
        uid: {
            "total_observations": 0,
            "approved_observations": 0,
            "pending_observations": 0,
            "draft_observations": 0,
        }
        for uid in teacher_ids
    }

    for obs in observations:
        bucket = counts_by_teacher[obs.observee_id]
        bucket["total_observations"] += 1
        if obs.status == "approved":
            bucket["approved_observations"] += 1
        elif obs.status == "draft":
            bucket["draft_observations"] += 1
        elif obs.status in PENDING_STATUSES:
            bucket["pending_observations"] += 1

    return {
        "month": target_month,
        "year": target_year,
        "teachers": [
            {
                "user_id": t.user_id,
                "teacher_name": f"{t.first_name} {t.last_name}",
                **counts_by_teacher[t.user_id],
            }
            for t in teachers
        ],
    }
