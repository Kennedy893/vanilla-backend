from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    EventLot,
    EventStatus,
    EventType,
    Farm,
    Lot,
    LotStatus,
    TraceabilityEvent,
)
from app.services.exceptions import LotStateError

class LotStateError(Exception):
    """Le lot n'est pas dans un état qui permet cette action (-> 409)."""

def is_lot_archived(lot: Lot) -> bool:
    """True si le lot est archivé (le statut est la référence)."""
    return lot.status == LotStatus.ARCHIVED

def ensure_lot_not_archived(lot: Lot) -> None:
    """À appeler dans toute fonction qui modifie un lot, juste après l'avoir chargé :
    un lot archivé est en lecture seule.

    Raises:
        LotStateError: le lot est archivé (-> 409).
    """
    if is_lot_archived(lot):
        raise LotStateError("Ce lot est archivé : aucune action n'est possible.")

def get_harvest_date(db: Session, lot: Lot) -> datetime | None:
    """Date de la récolte du lot (événement `harvest` lié au lot), ou None."""
    return db.scalar(
        select(func.min(TraceabilityEvent.event_date))
        .join(EventLot, EventLot.event_id == TraceabilityEvent.id)
        .where(EventLot.lot_id == lot.id, TraceabilityEvent.event_type == EventType.HARVEST)
    )


def get_lot_current_location_id(db: Session, lot: Lot) -> int:
    """Lieu actuel du lot : celui de son dernier événement VALIDÉ ; à défaut, celui de son
    exploitation. (Les lots n'ont pas de colonne « lieu » : il se déduit de l'historique.)"""
    location_id = db.scalar(
        select(TraceabilityEvent.location_id)
        .join(EventLot, EventLot.event_id == TraceabilityEvent.id)
        .where(EventLot.lot_id == lot.id, TraceabilityEvent.status == EventStatus.VALIDATED)
        .order_by(TraceabilityEvent.event_date.desc(), TraceabilityEvent.id.desc())
        .limit(1)
    )
    if location_id is None:
        location_id = db.get(Farm, lot.farm_id).location_id
    return location_id