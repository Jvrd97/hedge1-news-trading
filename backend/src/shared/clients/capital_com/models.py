from sqlalchemy.orm import Mapped, mapped_column

from src.shared.db.base import Base


class CapitalComEpic(Base):
    __tablename__ = "capital_com_epics"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    epic: Mapped[str] = mapped_column(unique=True, nullable=False)
    tradeable: Mapped[bool] = mapped_column(nullable=False)
    keyword: Mapped[str | None] = mapped_column(nullable=True)
