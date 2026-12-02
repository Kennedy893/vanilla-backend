from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models import EventStatus, QualityResult


def _blank_to_none(value: str | None) -> str | None:
    value = value.strip() if isinstance(value, str) else value
    return value or None


class QualityCheckCreate(BaseModel):
    """Ce que le contrôleur saisit. Le lot vient de l'URL ; le contrôleur, le lieu, le statut
    et l'organisation sont déduits par le serveur."""

    checked_date: date
    moisture_percentage: Decimal | None = Field(default=None, ge=0, le=100, max_digits=5, decimal_places=2)
    grade: str | None = Field(default=None, max_length=50)
    result: QualityResult
    comments: str | None = Field(default=None, max_length=1000)

    @field_validator("checked_date")
    @classmethod
    def checked_date_not_in_future(cls, value: date) -> date:
        if value > date.today():
            raise ValueError("La date du contrôle ne peut pas être dans le futur.")
        return value

    @field_validator("grade", "comments")
    @classmethod
    def blank_is_none(cls, value: str | None) -> str | None:
        return _blank_to_none(value)

    @model_validator(mode="after")
    def comments_required_unless_passed(self) -> "QualityCheckCreate":
        if self.result != QualityResult.PASSED and not self.comments:
            raise ValueError("Un commentaire est obligatoire pour un résultat non conforme ou conditionnel.")
        return self


class QualityCheckRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    event_id: int
    lot_id: int
    checked_at: datetime | None
    moisture_percentage: Decimal | None
    grade: str | None
    result: QualityResult
    comments: str | None
    checked_by_id: int

class QualityCheckListItem(BaseModel):
    """Une ligne de la liste des contrôles qualité de l'organisation."""

    id: int  # identifiant du contrôle
    event_id: int  # identifiant de l'événement : c'est lui qu'on valide
    event_code: str
    status: EventStatus  # état de validation de l'événement (pending, validated...)
    checked_at: datetime | None
    result: QualityResult
    grade: str | None
    moisture_percentage: Decimal | None  # chaîne dans le JSON
    comments: str | None
    checked_by: str  # nom d'utilisateur du contrôleur
    validated_by: str | None  # vide tant que l'événement n'est pas décidé
    validated_at: datetime | None
    location_name: str
    lot_id: int
    lot_code: str


class QualityCheckListResponse(BaseModel):
    items: list[QualityCheckListItem]
    total: int
    limit: int
    offset: int
    # Compteurs pour les onglets (À valider, Validés...) : tous les filtres SAUF le statut
    status_counts: dict[str, int]