from sqlalchemy import JSON, Boolean, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from src.config.database import Base


class BlindBatch(Base):
    """A sealed blind batch: predictions frozen before any measurement lands."""

    __tablename__ = 'blind_batches'

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(140), unique=True)
    created_by: Mapped[int] = mapped_column(ForeignKey('accounts.id'))
    created_at: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), index=True)
    incumbent_version_id: Mapped[int] = mapped_column(ForeignKey('map_versions.id'), index=True)
    candidate_version_id: Mapped[int] = mapped_column(ForeignKey('map_versions.id'), index=True)
    reverification: Mapped[bool] = mapped_column(Boolean, default=False)
    settings: Mapped[dict] = mapped_column(JSON)
    bags: Mapped[list] = mapped_column(JSON)
    predictions: Mapped[list] = mapped_column(JSON)
    measurements: Mapped[dict] = mapped_column(JSON)
    evaluation: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    decision: Mapped[dict | None] = mapped_column(JSON, nullable=True)
