from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import EventStatus, QualityResult
from app.schemas.quality_check import QualityCheckCreate, QualityCheckListResponse, QualityCheckRead
from app.services.dependencies import OrgContext, get_org_context
from app.services.exceptions import LotStateError
from app.services.quality_check_service import (
    create_quality_check as create_quality_check_service,
    get_quality_checks,
    validate_quality_check as validate_quality_check_service,
)

router = APIRouter(prefix="/quality-checks", tags=["Quality checks"])


@router.get("", response_model=QualityCheckListResponse)
def list_quality_checks(
    status: EventStatus | None = None,
    result: QualityResult | None = None,
    lot_id: int | None = Query(default=None, ge=1),
    order: Literal["asc", "desc"] = "desc",
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    ctx: OrgContext = Depends(get_org_context),
):
    """List quality checks for lots currently held by the active organization."""
    return get_quality_checks(
        db=db,
        organization=ctx.organization,
        status=status,
        result=result,
        lot_id=lot_id,
        order=order,
        limit=limit,
        offset=offset,
    )

@router.post("/{lot_id}", response_model=QualityCheckRead, status_code=201)
def create_quality_check(
    lot_id: int,
    data: QualityCheckCreate,
    db: Session = Depends(get_db),
    ctx: OrgContext = Depends(get_org_context),
):
    """Create a new quality check for a lot."""
    try:
        return create_quality_check_service(
            db=db,
            lot_id=lot_id,
            data=data,
            user=ctx.user,
            organization=ctx.organization,
            role=ctx.role,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except LotStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

@router.post("/{check_id}/validate", response_model=QualityCheckRead)
def validate_quality_check(
    check_id: int,
    db: Session = Depends(get_db),
    ctx: OrgContext = Depends(get_org_context),
):
    """Validate a pending quality check."""
    try:
        return validate_quality_check_service(
            db=db,
            check_id=check_id,
            user=ctx.user,
            organization=ctx.organization,
            role=ctx.role,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except LotStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc