from datetime import date
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from app.schemas.observation import ObservationResponse
from app.schemas.score import ScoreOverrideInput, ScoreDetailResponse
from app.services.auth_service import require_role

from app.database import get_db
from app.schemas.observation import (
    ObservationDraftCreate,
    ObservationDetailsUpdate,
    MCQResponseInput,
    RemarksInput,
)
from app.services.observation_service import (
    start_observation_draft,
    update_observation_details,
    save_mcq_response,
    save_remarks,
    get_full_observation_state,
    submit_observation,
    format_observation_response,
)
from app.services.chief_coordinator_service import get_section_observations
from app.services.observation_stats_service import get_monthly_observation_counts
from app.services.auth_service import get_current_user
from app.models.user import User
from app.services.score_override_service import override_score

router = APIRouter(prefix="/observations", tags=["Observations"])


@router.get("/monthly-count")
def get_teacher_monthly_observation_count(
    user_id: Optional[int] = Query(None),
    month: Optional[int] = Query(None, ge=1, le=12),
    year: Optional[int] = Query(None),
    principal: User = Depends(require_role(["principal"])),
    db: Session = Depends(get_db)
):
    return get_monthly_observation_counts(
        db=db,
        user_id=user_id,
        month=month,
        year=year,
    )


@router.get("/section", response_model=list[ObservationResponse])
def get_chief_section_observations(
    search: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    observee_id: Optional[int] = Query(None),
    observer_id: Optional[int] = Query(None),
    subject_id: Optional[int] = Query(None),
    class_id: Optional[int] = Query(None),
    grade_id: Optional[int] = Query(None),
    school_level: Optional[str] = Query(None),
    date_from: Optional[date] = Query(None),
    date_to: Optional[date] = Query(None),
    sort_by: str = Query("observed_at"),
    sort_order: str = Query("desc"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    observations = get_section_observations(
        current_user=current_user,
        db=db,
        search=search,
        status=status,
        observee_id=observee_id,
        observer_id=observer_id,
        subject_id=subject_id,
        class_id=class_id,
        grade_id=grade_id,
        school_level=school_level,
        date_from=date_from,
        date_to=date_to,
        sort_by=sort_by,
        sort_order=sort_order,
        limit=limit,
        offset=offset,
    )
    return [format_observation_response(obs, db) for obs in observations]


@router.post("/start-draft", response_model=ObservationResponse)
def create_draft(
    data: ObservationDraftCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    obser = start_observation_draft(data, current_user.user_id, db)
    return format_observation_response(obser, db)


@router.put("/{observation_id}/details", response_model=ObservationResponse)
def update_details(
    observation_id: int,
    data: ObservationDetailsUpdate,
    db: Session = Depends(get_db)
):
    updated_obser = update_observation_details(observation_id, data, db)
    return format_observation_response(updated_obser, db)


@router.post("/{observation_id}/mcq-response")
def add_mcq_response(
    observation_id: int,
    data: MCQResponseInput,
    db: Session = Depends(get_db)
):
    save_mcq_response(observation_id, data, db)
    return {"message": "saved"}


@router.patch("/{observation_id}/remarks")
def update_remarks(
    observation_id: int,
    data: RemarksInput,
    db: Session = Depends(get_db)
):
    save_remarks(observation_id, data, db)
    return {"message": "saved"}


@router.get("/{observation_id}/full-state")
def get_draft_state(
    observation_id: int,
    db: Session = Depends(get_db)
):
    return get_full_observation_state(observation_id, db)


@router.post("/{observation_id}/submit", response_model=ObservationResponse)
def submit(
    observation_id: int,
    db: Session = Depends(get_db)
):
    submitted_obser = submit_observation(observation_id, db)
    return format_observation_response(submitted_obser, db)


@router.put(
    "/{observation_id}/override-score",
    response_model=ScoreDetailResponse
)
def override_observation_score(
    observation_id: int,
    data: ScoreOverrideInput,
    principal: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    if principal.designation != "principal":
        raise HTTPException(
            status_code=403,
            detail="Only principals can override scores"
        )

    return override_score(
        observation_id=observation_id,
        data=data,
        principal=principal,
        db=db
    )
