from sqlalchemy.orm import Session
from fastapi import HTTPException
from datetime import datetime

from app.models.observation_approval import ObservationApproval
from app.models.observation_substitute import ObservationSubstitute
from app.models.observation import Observation
from app.models.user import User
from app.models.coordinator_assignment import CoordinatorAssignment
from app.models.class_ import Class
from app.models.grade import Grade
from app.schemas.approval import ApprovalAction


# ─── Helpers ─────────────────────────────────────────────────────────────────

def get_school_level(class_id: int, db: Session) -> str:
    grade = get_grade_for_class(class_id, db)
    if not grade:
        raise HTTPException(status_code=404, detail="Grade not found for class")
    return grade.school_level


def get_grade_for_class(class_id: int, db: Session) -> Grade:
    class_ = db.query(Class).filter(Class.class_id == class_id).first()
    if not class_:
        return None
    return db.query(Grade).filter(Grade.grade_id == class_.grade_id).first()


def role_to_stage(role: str) -> int:
    return 1 if role in ["principal", "chief_coordinator"] else 2


def get_chief_coordinators(school_level: str, db: Session) -> list:
    coord_type = "chief_primary" if school_level == "primary" else "chief_secondary"
    assignments = db.query(CoordinatorAssignment).filter(
        CoordinatorAssignment.coordinator_type == coord_type
    ).all()
    if not assignments:
        return []
    user_ids = [a.user_id for a in assignments]
    return db.query(User).filter(User.user_id.in_(user_ids)).all()


def get_chief_coordinator(school_level: str, db: Session) -> User:
    coords = get_chief_coordinators(school_level, db)
    return coords[0] if coords else None


def get_peer_coordinators(class_id: int, db: Session) -> list:
    grade = get_grade_for_class(class_id, db)
    if not grade:
        return []
    assignments = db.query(CoordinatorAssignment).filter(
        CoordinatorAssignment.coordinator_type == "peer",
        CoordinatorAssignment.grade_id == grade.grade_id
    ).all()
    if not assignments:
        return []
    user_ids = [a.user_id for a in assignments]
    return db.query(User).filter(User.user_id.in_(user_ids)).all()


def get_peer_coordinator(class_id: int, db: Session) -> User:
    coords = get_peer_coordinators(class_id, db)
    return coords[0] if coords else None


def get_subject_coordinators(subject_id: int, db: Session) -> list:
    assignments = db.query(CoordinatorAssignment).filter(
        CoordinatorAssignment.coordinator_type == "subject",
        CoordinatorAssignment.subject_id == subject_id
    ).all()
    if not assignments:
        return []
    user_ids = [a.user_id for a in assignments]
    return db.query(User).filter(User.user_id.in_(user_ids)).all()


def get_subject_coordinator(subject_id: int, db: Session) -> User:
    coords = get_subject_coordinators(subject_id, db)
    return coords[0] if coords else None


def get_required_roles_for_stage(observation_id: int, stage: int, db: Session) -> list:
    obs = db.query(Observation).filter(
        Observation.observation_id == observation_id
    ).first()
    school_level = get_school_level(obs.class_id, db)

    if stage == 1:
        return ["principal", "chief_coordinator"]

    if school_level == "primary":
        return ["peer_coordinator"]

    subject_coords = get_subject_coordinators(obs.subject_id, db)
    if subject_coords:
        return ["peer_coordinator", "subject_coordinator"]
    return ["peer_coordinator"]


def stage_fully_approved(observation_id: int, stage: int, db: Session) -> bool:
    approvals = db.query(ObservationApproval).filter(
        ObservationApproval.observation_id == observation_id,
        ObservationApproval.stage == stage,
        ObservationApproval.action == "approved"
    ).all()
    approved_roles = {a.role_in_stage for a in approvals}

    pending_substitute = db.query(ObservationSubstitute).filter(
        ObservationSubstitute.observation_id == observation_id,
        ObservationSubstitute.is_filled == False
    ).first()
    if pending_substitute:
        return False

    required_roles = get_required_roles_for_stage(observation_id, stage, db)
    for role in required_roles:
        if role not in approved_roles:
            return False

    return True


# ─── Initialize approval chain on submission ──────────────────────────────────

def initialize_approval_chain(observation_id: int, db: Session):
    obs = db.query(Observation).filter(
        Observation.observation_id == observation_id
    ).first()

    school_level = get_school_level(obs.class_id, db)
    substitutes_needed = []

    chief_ids = {u.user_id for u in get_chief_coordinators(school_level, db)}
    if obs.observee_id in chief_ids:
        substitutes_needed.append("chief_coordinator")

    peer_ids = {u.user_id for u in get_peer_coordinators(obs.class_id, db)}
    if obs.observee_id in peer_ids:
        substitutes_needed.append("peer_coordinator")

    if school_level != "primary":
        subject_coord_ids = {u.user_id for u in get_subject_coordinators(obs.subject_id, db)}
        if obs.observee_id in subject_coord_ids:
            substitutes_needed.append("subject_coordinator")

    if substitutes_needed:
        for role in substitutes_needed:
            db.add(ObservationSubstitute(
                observation_id=observation_id,
                original_role=role,
                is_filled=False
            ))
        obs.status = "substitute_needed"
    else:
        obs.status = "stage1_in_progress"

    db.commit()
    return substitutes_needed


# ─── Assign substitute ────────────────────────────────────────────────────────

def assign_substitute(
    observation_id: int,
    original_role: str,
    substitute_user_id: int,
    principal: User,
    db: Session
):
    if principal.designation != "principal":
        raise HTTPException(status_code=403, detail="Only principal can assign substitutes")

    substitute_record = db.query(ObservationSubstitute).filter(
        ObservationSubstitute.observation_id == observation_id,
        ObservationSubstitute.original_role == original_role,
        ObservationSubstitute.is_filled == False
    ).first()

    if not substitute_record:
        raise HTTPException(status_code=404, detail="No pending substitute needed for this role")

    substitute_user = db.query(User).filter(User.user_id == substitute_user_id).first()
    if not substitute_user:
        raise HTTPException(status_code=404, detail="Substitute user not found")

    # substitute cannot be the observee
    obs = db.query(Observation).filter(
        Observation.observation_id == observation_id
    ).first()
    if not obs:
        raise HTTPException(status_code=404, detail="Observation not found")
    if substitute_user_id == obs.observee_id:
        raise HTTPException(status_code=400, detail="Substitute cannot be the observee")

    substitute_record.substitute_user_id = substitute_user_id
    substitute_record.assigned_by = principal.user_id
    substitute_record.assigned_at = datetime.utcnow()
    substitute_record.is_filled = True

    db.flush()

    remaining = db.query(ObservationSubstitute).filter(
        ObservationSubstitute.observation_id == observation_id,
        ObservationSubstitute.is_filled == False
    ).first()

    if not remaining:
        obs.status = "stage1_in_progress"

    db.commit()
    return {"message": f"Substitute assigned for {original_role}"}


# ─── Determine approver role ──────────────────────────────────────────────────

def determine_approver_role(
    approver: User,
    observation_id: int,
    obs: Observation,
    school_level: str,
    db: Session
) -> tuple:
    current_stage = 1 if obs.status == "stage1_in_progress" else 2

    filled_subs = db.query(ObservationSubstitute).filter(
        ObservationSubstitute.observation_id == observation_id,
        ObservationSubstitute.is_filled == True
    ).all()
    substituted_roles = {s.original_role for s in filled_subs}

    # Build candidate (role, stage, is_substitute) entries for this user
    candidates = []

    for sub in filled_subs:
        if sub.substitute_user_id == approver.user_id:
            candidates.append((sub.original_role, role_to_stage(sub.original_role), True))

    # Regular roles are blocked if this user is the observee
    if obs.observee_id != approver.user_id:
        if approver.designation == "principal":
            candidates.append(("principal", 1, False))

        if "chief_coordinator" not in substituted_roles:
            chief_ids = {u.user_id for u in get_chief_coordinators(school_level, db)}
            if approver.user_id in chief_ids:
                candidates.append(("chief_coordinator", 1, False))

        if "peer_coordinator" not in substituted_roles:
            peer_ids = {u.user_id for u in get_peer_coordinators(obs.class_id, db)}
            if approver.user_id in peer_ids:
                candidates.append(("peer_coordinator", 2, False))

        if school_level != "primary" and "subject_coordinator" not in substituted_roles:
            subject_coord_ids = {u.user_id for u in get_subject_coordinators(obs.subject_id, db)}
            if approver.user_id in subject_coord_ids:
                candidates.append(("subject_coordinator", 2, False))

    if not candidates:
        if obs.observee_id == approver.user_id:
            raise HTTPException(
                status_code=403,
                detail="You cannot approve your own observation"
            )
        raise HTTPException(
            status_code=403,
            detail="You are not authorized to approve this observation"
        )

    stage_candidates = [c for c in candidates if c[1] == current_stage]
    if not stage_candidates:
        raise HTTPException(
            status_code=400,
            detail=f"Observation is not at the correct stage for your role. Current: {obs.status}"
        )

    existing_approvals = db.query(ObservationApproval).filter(
        ObservationApproval.observation_id == observation_id,
        ObservationApproval.stage == current_stage
    ).all()
    acted_roles_by_user = {
        a.role_in_stage for a in existing_approvals if a.approver_id == approver.user_id
    }
    approved_roles = {
        a.role_in_stage for a in existing_approvals if a.action == "approved"
    }

    for role, stage, is_sub in stage_candidates:
        if role not in acted_roles_by_user and role not in approved_roles:
            return role, stage, is_sub

    if any(role in acted_roles_by_user for role, _, _ in stage_candidates):
        raise HTTPException(
            status_code=400,
            detail="You have already acted on this observation at this stage"
        )

    raise HTTPException(
        status_code=400,
        detail="This role has already been approved at this stage"
    )


# ─── Main approve function ────────────────────────────────────────────────────

def approve_observation(
    data: ApprovalAction,
    observation_id: int,
    approver: User,
    db: Session
):
    obs = db.query(Observation).filter(
        Observation.observation_id == observation_id
    ).first()
    if not obs:
        raise HTTPException(status_code=404, detail="Observation not found")

    if obs.status == "substitute_needed":
        raise HTTPException(
            status_code=400,
            detail="Principal must assign substitute reviewers before approval can proceed"
        )

    if obs.status not in ["stage1_in_progress", "stage2_in_progress"]:
        raise HTTPException(
            status_code=400,
            detail=f"Observation cannot be approved in its current status: {obs.status}"
        )

    # handle revision — cancel everything, send back to draft
    if data.action == "revision_requested":
        if approver.designation != "principal":
            raise HTTPException(
                status_code=403,
                detail="Only principal can request revision"
            )
        if obs.status != "stage1_in_progress":
            raise HTTPException(
                status_code=400,
                detail=f"Observation is not at principal approval stage. Current: {obs.status}"
            )
        db.query(ObservationApproval).filter(
            ObservationApproval.observation_id == observation_id
        ).delete()
        db.query(ObservationSubstitute).filter(
            ObservationSubstitute.observation_id == observation_id
        ).delete()
        obs.status = "draft"
        db.commit()
        return {"message": "Observation sent back for revision. All approvals cancelled."}

    if data.action != "approved":
        raise HTTPException(
            status_code=400,
            detail="Unsupported action. Must be 'approved' or 'revision_requested'."
        )

    school_level = get_school_level(obs.class_id, db)
    role_in_stage, stage, is_substitute = determine_approver_role(
        approver, observation_id, obs, school_level, db
    )

    # record the approval
    new_approval = ObservationApproval(
        observation_id=observation_id,
        approver_id=approver.user_id,
        stage=stage,
        role_in_stage=role_in_stage,
        action=data.action,
        comments=data.comments,
        acted_at=datetime.utcnow(),
        is_substitute=is_substitute
    )
    db.add(new_approval)
    db.commit()

    # check if stage is now complete
    if stage_fully_approved(observation_id, stage, db):
        if stage == 1:
            obs.status = "stage2_in_progress"
            db.commit()
        else:
            obs.status = "approved"
            db.commit()
            # trigger score calculation
            try:
                from app.services.score_service import calculate_observation_score
                calculate_observation_score(observation_id, db)
            except Exception as e:
                print(f"Score calculation failed for obs {observation_id}: {e}")

    return new_approval


# ─── Queue endpoints ──────────────────────────────────────────────────────────

def get_pending_approvals(approver: User, db: Session) -> list:
    is_principal = approver.designation == "principal"

    # Collect ALL coordinator assignments for this user (not just .first())
    assignments = db.query(CoordinatorAssignment).filter(
        CoordinatorAssignment.user_id == approver.user_id
    ).all()

    has_chief_primary = any(a.coordinator_type == "chief_primary" for a in assignments)
    has_chief_secondary = any(a.coordinator_type == "chief_secondary" for a in assignments)
    peer_grade_ids = {a.grade_id for a in assignments if a.coordinator_type == "peer" and a.grade_id is not None}
    subject_ids = {a.subject_id for a in assignments if a.coordinator_type == "subject" and a.subject_id is not None}

    # Collect ALL filled substitute assignments for this user
    user_sub_records = db.query(ObservationSubstitute).filter(
        ObservationSubstitute.substitute_user_id == approver.user_id,
        ObservationSubstitute.is_filled == True
    ).all()
    user_sub_obs_ids = {s.observation_id for s in user_sub_records}

    # Exit early if user has no approval responsibilities at all
    if not (
        is_principal
        or has_chief_primary
        or has_chief_secondary
        or peer_grade_ids
        or subject_ids
        or user_sub_obs_ids
    ):
        return []

    candidate_observations = db.query(Observation).filter(
        Observation.status.in_(["stage1_in_progress", "stage2_in_progress"])
    ).all()
    if not candidate_observations:
        return []

    candidate_ids = [obs.observation_id for obs in candidate_observations]

    # Preload class -> (grade_id, school_level)
    classes = db.query(Class).all()
    grades = {g.grade_id: g.school_level for g in db.query(Grade).all()}
    class_info = {
        c.class_id: (c.grade_id, grades.get(c.grade_id))
        for c in classes
    }

    # Preload filled substitutes for candidate observations
    filled_subs = db.query(ObservationSubstitute).filter(
        ObservationSubstitute.observation_id.in_(candidate_ids),
        ObservationSubstitute.is_filled == True
    ).all()
    subs_by_obs = {}
    for sub in filled_subs:
        subs_by_obs.setdefault(sub.observation_id, {})[sub.original_role] = sub.substitute_user_id

    # Preload approvals for candidate observations
    approvals = db.query(ObservationApproval).filter(
        ObservationApproval.observation_id.in_(candidate_ids)
    ).all()
    approved_role_keys = {
        (a.observation_id, a.stage, a.role_in_stage)
        for a in approvals
        if a.action == "approved"
    }
    user_acted_keys = {
        (a.observation_id, a.stage, a.role_in_stage)
        for a in approvals
        if a.approver_id == approver.user_id
    }

    pending = []
    for obs in candidate_observations:
        info = class_info.get(obs.class_id)
        if not info:
            continue
        grade_id, school_level = info
        if not school_level:
            continue

        stage = 1 if obs.status == "stage1_in_progress" else 2
        subs_for_obs = subs_by_obs.get(obs.observation_id, {})
        eligible_roles = set()

        # 1. Substitute roles assigned to this user at the current stage
        for role, sub_user_id in subs_for_obs.items():
            if sub_user_id == approver.user_id and role_to_stage(role) == stage:
                eligible_roles.add(role)

        # 2. Regular roles (never allowed for the observee's own observation)
        if obs.observee_id != approver.user_id:
            if stage == 1:
                if is_principal:
                    eligible_roles.add("principal")
                if "chief_coordinator" not in subs_for_obs:
                    if school_level == "primary" and has_chief_primary:
                        eligible_roles.add("chief_coordinator")
                    elif school_level != "primary" and has_chief_secondary:
                        eligible_roles.add("chief_coordinator")
            else:
                if "peer_coordinator" not in subs_for_obs and grade_id in peer_grade_ids:
                    eligible_roles.add("peer_coordinator")
                if (
                    "subject_coordinator" not in subs_for_obs
                    and school_level != "primary"
                    and obs.subject_id in subject_ids
                ):
                    eligible_roles.add("subject_coordinator")

        # Keep observation if at least one eligible role still needs action
        has_pending_role = any(
            (obs.observation_id, stage, role) not in approved_role_keys
            and (obs.observation_id, stage, role) not in user_acted_keys
            for role in eligible_roles
        )
        if has_pending_role:
            pending.append(obs)

    return pending


def get_substitute_needed_queue(principal: User, db: Session) -> list:
    if principal.designation != "principal":
        raise HTTPException(status_code=403, detail="Only principal can view this queue")

    return db.query(ObservationSubstitute).filter(
        ObservationSubstitute.is_filled == False
    ).all()


def format_approval_response(approval: ObservationApproval, db: Session) -> dict:
    approver = db.query(User).filter(User.user_id == approval.approver_id).first()
    return {
        "approval_id": approval.approval_id,
        "observation_id": approval.observation_id,
        "approver_name": f"{approver.first_name} {approver.last_name}",
        "stage": approval.stage,
        "role_in_stage": approval.role_in_stage,
        "action": approval.action,
        "comments": approval.comments,
        "acted_at": approval.acted_at,
        "is_substitute": approval.is_substitute,
    }