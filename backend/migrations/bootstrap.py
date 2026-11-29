from src.config.database import Base, engine
from src.models import account, audit, batch, dataset, ledger, review, run, version  # noqa: F401


def bootstrap():
    Base.metadata.create_all(engine)
