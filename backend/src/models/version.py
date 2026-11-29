from sqlalchemy import JSON, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from src.config.database import Base


class MapVersion(Base):
    """A frozen calibration map with its own lifecycle and defeat lineage."""

    __tablename__ = 'map_versions'

    id: Mapped[int] = mapped_column(primary_key=True)
    label: Mapped[str] = mapped_column(String(140), unique=True)
    created_by: Mapped[int] = mapped_column(ForeignKey('accounts.id'))
    created_at: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), index=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey('datasets.id'), index=True)
    settings: Mapped[dict] = mapped_column(JSON)
    calibration: Mapped[dict] = mapped_column(JSON)
    fingerprint: Mapped[str] = mapped_column(String(64))
    # Blind batches whose measured values were folded into this fit. A batch in
    # this set is no longer an independent test for this version.
    fit_batch_ids: Mapped[list] = mapped_column(JSON)
    # The opponent this version beat when it most recently took over. Successors
    # are followed through this link when a win is revoked.
    defeated_version_id: Mapped[int | None] = mapped_column(ForeignKey('map_versions.id'), nullable=True)
