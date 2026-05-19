from sqlalchemy import Boolean, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from src.shared.db.base import Base


class CapitalComEpic(Base):
    __tablename__ = "capital_com_epics"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    epic: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    tradeable: Mapped[bool] = mapped_column(Boolean, nullable=False)
    keyword: Mapped[str | None] = mapped_column(String, nullable=True)
    leverage: Mapped[int | None] = mapped_column(Integer, nullable=True)
