from shcommon.db import utcnow
from sqlalchemy import Column, DateTime, String
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


class Item(Base):
    """Replace with the service's own tables. This service's data is private to it."""
    __tablename__ = "items"
    id = Column(String(20), primary_key=True)
    label = Column(String(80), nullable=False)
    created_at = Column(DateTime, nullable=False, default=utcnow)
