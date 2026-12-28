from typing import Optional
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
from app.database import get_db

from app.services.auth_service import get_current_user
from app.models.user import User

from app.schemas.acr import AcrCreate, AcrResponseInput, ACRReportResponse, AcrApprovalAction, AcrApprovalResponse
from app.services.acr_service import start_acr, save_acr_response, recalculate_acr_report, finalize_acr, get_acr_full_state, format_acr_response
from app.services.acr_approval_service import (
    submit_acr_for_approval,
    approve_acr,
    get_pending_acr_approvals,
    format_acr_approval_response,
)
from app.services.chief_coordinator_service import get_section_acrs

router = APIRouter(prefix="/acr", tags=["ACR Report"])


@router.get("/section", response_model=list[ACRReportResponse])
def get_chief_section_acrs(
    search: Optional[str] = Query(None),
    academic_year: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    grade: Optional[str] = Query(None),
    reported_id: Optional[int] = Query(None),
    reporter_id: Optional[int] = Query(None),
    grade_id: Optional[int] = Query(None),
    school_level: Optional[str] = Query(None),
    min_percentage: Optional[float] = Query(None),
    max_percentage: Optional[float] = Query(None),
    sort_by: str = Query("acr_id"),
    sort_order: str = Query("desc"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    reports = get_section_acrs(
        current_user=current_user,
        db=db,
        search=search,
        academic_year=academic_year,
        status=status,
        grade=grade,
        reported_id=reported_id,
        reporter_id=reporter_id,
        grade_id=grade_id,
        school_level=school_level,
        min_percentage=min_percentage,
        max_percentage=max_percentage,
        sort_by=sort_by,
        sort_order=sort_order,
        limit=limit,
        offset=offset,
    )
    return [format_acr_response(r, db) for r in reports]


@router.get("/pending-approval")
def pending_approvals(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    return get_pending_acr_approvals(current_user, db)


@router.post("/start-draft", response_model=ACRReportResponse)
def create_draft(data: AcrCreate, reporter: User = Depends(get_current_user), db: Session = Depends(get_db)):
    acr = start_acr(data, reporter.user_id, db)
    return format_acr_response(acr, db)


@router.post("/{acr_id}/response")
def save_response(acr_id: int, data: AcrResponseInput, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    save_acr_response(acr_id, current_user.user_id, data, db)
    return {"message": "saved"}


@router.post("/{acr_id}/finalize")
def finalise(acr_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    recalculate_acr_report(acr_id, db)
    return finalize_acr(acr_id, current_user.user_id, db)


@router.get("/{acr_id}/full-state")
def get_full_state(acr_id: int, db: Session = Depends(get_db)):
    state = get_acr_full_state(acr_id, db)
    return {
        "acr_report": format_acr_response(state["acr_report"], db),
        "responses": state["responses"]
    }


@router.post("/{acr_id}/submit-for-approval")
def submit_for_approval(
    acr_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    return submit_acr_for_approval(acr_id, current_user, db)


@router.post("/{acr_id}/approve", response_model=AcrApprovalResponse)
def approve(
    acr_id: int,
    data: AcrApprovalAction,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    result = approve_acr(acr_id, data, current_user, db)
    if isinstance(result, dict):
        return result  # revision_requested case returns dict
    return format_acr_approval_response(result, db)
