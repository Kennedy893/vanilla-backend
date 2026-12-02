from datetime import datetime, time, timezone
from typing_extensions import Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased

from app.models import (
    EventLot,
    EventLotRole,
    EventStatus,
    EventType,
    Location,
    Lot,
    LotStatus,
    MemberRole,
    Organization,
    QualityCheck,
    QualityResult,
    TraceabilityEvent,
    User,
)
from app.schemas.quality_check import QualityCheckCreate, QualityCheckListItem, QualityCheckListResponse
from app.services.exceptions import LotStateError
from app.services.lot_rules import (
    ensure_lot_not_archived,
    get_harvest_date,
    get_lot_current_location_id,
)
from app.services.lots_service import generate_event_code

QUALITY_CHECK_ROLES = {MemberRole.OPERATOR, MemberRole.MANAGER, MemberRole.OWNER}

# Un lot bloqué doit pouvoir être recontrôlé (c'est ce qui justifiera de le débloquer)
CHECKABLE_STATUSES = {LotStatus.AVAILABLE, LotStatus.BLOCKED}

REFUSAL_MESSAGES = {
    LotStatus.CREATED: "Un lot en attente de validation ne peut pas être contrôlé.",
    LotStatus.IN_TRANSFER: "Un lot en transfert ne peut pas être contrôlé : attendez sa réception.",
    LotStatus.PROCESSING: "Un lot en transformation ne peut pas être contrôlé.",
    LotStatus.EXPORTED: "Un lot exporté ne peut pas être contrôlé.",
}

VALIDATE_QUALITY_ROLES = {MemberRole.MANAGER, MemberRole.OWNER}

# La table users est jointe deux fois : le contrôleur et le validateur (peut être vide)
_checker = aliased(User)
_validator = aliased(User)


def _select_from_checks(*columns):
    """SELECT <columns> FROM quality_checks JOIN événement, lot, lieu, contrôleur LEFT JOIN validateur."""
    return (
        select(*columns)
        .select_from(QualityCheck)
        .join(TraceabilityEvent, TraceabilityEvent.id == QualityCheck.event_id)
        .join(Lot, Lot.id == QualityCheck.lot_id)
        .join(Location, Location.id == TraceabilityEvent.location_id)
        .join(_checker, _checker.id == QualityCheck.checked_by_id)
        .outerjoin(_validator, _validator.id == TraceabilityEvent.validated_by_id)
    )


def get_quality_checks(
    db: Session,
    organization: Organization,
    status: EventStatus | None = None,
    result: QualityResult | None = None,
    lot_id: int | None = None,
    order: Literal["asc", "desc"] = "desc",
    limit: int = 20,
    offset: int = 0,
) -> QualityCheckListResponse:
    """List the quality checks of the lots held by `organization`, filtered and paginated.

    Two uses: the "to validate" queue (status=PENDING, order="asc" to process the oldest
    first) and the general overview (by result, by lot). Every member can read the list;
    validating a check requires manager or owner.

    Like the rest of the lot data, only the CURRENT holder of a lot sees its checks.
    """
    # holder_id vient de l'organisation active validée côté serveur, jamais du client
    base = [Lot.holder_id == organization.id]
    if result:
        base.append(QualityCheck.result == result)
    if lot_id:
        base.append(QualityCheck.lot_id == lot_id)
    with_status = base + ([TraceabilityEvent.status == status] if status else [])

    # 1) Total pour la pagination (tous filtres)
    total = db.scalar(_select_from_checks(func.count(QualityCheck.id)).where(*with_status)) or 0

    # 2) Compteurs par état de validation (tous filtres sauf le statut), zéros inclus
    status_counts = {s.value: 0 for s in EventStatus}
    rows = db.execute(
        _select_from_checks(TraceabilityEvent.status, func.count(QualityCheck.id))
        .where(*base)
        .group_by(TraceabilityEvent.status)
    ).all()
    for event_status, count in rows:
        status_counts[event_status.value] = count

    # 3) La page demandée (QualityCheck.id en départage : ordre stable entre deux pages)
    primary = (
        QualityCheck.checked_at.asc().nulls_last()
        if order == "asc"
        else QualityCheck.checked_at.desc().nulls_last()
    )
    tie_breaker = QualityCheck.id.asc() if order == "asc" else QualityCheck.id.desc()
    page = db.execute(
        _select_from_checks(
            QualityCheck,
            TraceabilityEvent,
            Lot.lot_code,
            Location.name,
            _checker.username,
            _validator.username,
        )
        .where(*with_status)
        .order_by(primary, tie_breaker)
        .limit(limit)
        .offset(offset)
    ).all()

    items = [
        QualityCheckListItem(
            id=check.id,
            event_id=event.id,
            event_code=event.event_code,
            status=event.status,
            checked_at=check.checked_at,
            result=check.result,
            grade=check.grade,
            moisture_percentage=check.moisture_percentage,
            comments=check.comments,
            checked_by=checked_by,
            validated_by=validated_by,
            validated_at=event.validated_at,
            location_name=location_name,
            lot_id=check.lot_id,
            lot_code=lot_code,
        )
        for check, event, lot_code, location_name, checked_by, validated_by in page
    ]
    return QualityCheckListResponse(
        items=items, total=total, limit=limit, offset=offset, status_counts=status_counts
    )

def create_quality_check(
    db: Session,
    lot_id: int,
    data: QualityCheckCreate,
    user: User,
    organization: Organization,
    role: MemberRole,
) -> QualityCheck:
    """Record a quality check on a lot: a `quality_check` event (PENDING) + its quality_checks row.

    A pending check has NO effect on the lot: the consequences (e.g. a failed check blocks the
    lot) apply when the event is validated, which is a separate step.

    Raises:
        PermissionError: the role cannot record quality checks (-> 403).
        LookupError: the lot does not exist or is not held by the organization (-> 404).
        LotStateError: the lot is archived or its status does not allow a check (-> 409).
        ValueError: the check date is before the harvest (-> 422).
    """
    if role not in QUALITY_CHECK_ROLES:
        raise PermissionError("Votre rôle ne permet pas d'enregistrer un contrôle qualité.")

    # Verrou : pas de contrôle qui croise un transfert ou un archivage du même lot
    lot = db.scalar(
        select(Lot)
        .where(Lot.id == lot_id, Lot.holder_id == organization.id)
        .with_for_update()
    )
    if lot is None:
        raise LookupError("Lot introuvable.")

    ensure_lot_not_archived(lot)
    if lot.status not in CHECKABLE_STATUSES:
        raise LotStateError(
            REFUSAL_MESSAGES.get(lot.status, "Ce lot ne peut pas être contrôlé dans son état actuel.")
        )

    checked_at = datetime.combine(data.checked_date, time.min)
    harvest_date = get_harvest_date(db, lot)
    harvest_date = None
    if harvest_date is not None and checked_at < harvest_date:
        raise ValueError("La date du contrôle ne peut pas précéder la récolte.")

    try:
        event = TraceabilityEvent(
            event_code=generate_event_code(db),
            event_type=EventType.QUALITY_CHECK,
            event_date=checked_at,
            status=EventStatus.PENDING,  # validé ensuite par un manager ou owner
            recorded_by_id=user.id,
            location_id=get_lot_current_location_id(db, lot),  # le contrôle a lieu là où est le lot
            organization_id=organization.id,
        )
        db.add(event)
        db.flush()

        db.add(
            EventLot(
                event_id=event.id,
                lot_id=lot.id,
                role=EventLotRole.CHECKED,
                # la contrainte de la table exige une quantité > 0 (ou aucune)
                quantity_kg=lot.quantity_kg if lot.quantity_kg > 0 else None,
            )
        )

        check = QualityCheck(
            event_id=event.id,
            lot_id=lot.id,
            checked_by_id=user.id,  # le contrôleur est l'utilisateur connecté
            checked_at=checked_at,
            moisture_percentage=data.moisture_percentage,
            grade=data.grade,
            result=data.result,
            comments=data.comments,
        )
        db.add(check)
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(check)
    return check

def validate_quality_check(
    db: Session,
    check_id: int,
    user: User,
    organization: Organization,
    role: MemberRole,
) -> QualityCheck:
    """Validate a pending quality check. Only now does it have an effect on the lot:
    a FAILED result blocks the lot (AVAILABLE -> BLOCKED).

    A PASSED or CONDITIONAL result changes nothing on the lot, and a PASSED result never
    unblocks it automatically: unblocking is an explicit action.

    The validator is a manager/owner of the organization that holds the lot. It may be the
    person who recorded the check (so that a one-person organization is not stuck).

    Raises:
        PermissionError: the role cannot validate (-> 403).
        LookupError: check not found, or its lot is not held by the organization (-> 404).
        LotStateError: lot archived or in a state that does not allow it, or check already
            decided (-> 409).
    """
    if role not in VALIDATE_QUALITY_ROLES:
        raise PermissionError("Votre rôle ne permet pas de valider un contrôle qualité.")

    # On verrouille le LOT du contrôle (et seulement s'il est détenu par l'organisation) :
    # deux validations simultanées, ou une validation qui croise un transfert, sont impossibles.
    lot = db.scalar(
        select(Lot)
        .join(QualityCheck, QualityCheck.lot_id == Lot.id)
        .where(QualityCheck.id == check_id, Lot.holder_id == organization.id)
        .with_for_update()
    )
    if lot is None:
        raise LookupError("Contrôle qualité introuvable.")

    ensure_lot_not_archived(lot)
    if lot.status not in CHECKABLE_STATUSES:
        raise LotStateError(
            "Ce contrôle ne peut pas être validé dans l'état actuel du lot "
            "(par exemple pendant un transfert)."
        )

    check = db.get(QualityCheck, check_id)
    event = db.get(TraceabilityEvent, check.event_id)
    if (
        event is None
        or event.event_type != EventType.QUALITY_CHECK
        or event.status != EventStatus.PENDING
    ):
        raise LotStateError("Ce contrôle n'est pas en attente de validation.")

    try:
        event.status = EventStatus.VALIDATED
        event.validated_by_id = user.id
        event.validated_at = datetime.now(timezone.utc).replace(tzinfo=None)

        if check.result == QualityResult.FAILED and lot.status == LotStatus.AVAILABLE:
            lot.status = LotStatus.BLOCKED  # updated_at est mis à jour automatiquement
        db.commit()
    except Exception:
        db.rollback()
        raise

    db.refresh(check)
    return check