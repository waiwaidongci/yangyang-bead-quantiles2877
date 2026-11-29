from sqlalchemy import JSON, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from src.config.database import Base


class BatchLedger(Base):
    """Append-only batch ledger. Auto-increment id is the processing order for
    measurements, corrections, handovers and revocations that arrive together."""

    __tablename__ = 'batch_ledger'

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey('blind_batches.id'), index=True)
    kind: Mapped[str] = mapped_column(String(24))
    actor_id: Mapped[int | None] = mapped_column(ForeignKey('accounts.id'), nullable=True)
    created_at: Mapped[str] = mapped_column(String(32))
    payload: Mapped[dict] = mapped_column(JSON)
