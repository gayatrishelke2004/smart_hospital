from sqlalchemy import Boolean, Column, DateTime, Integer, String
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


class UserAccount(Base):
    __tablename__ = "users"
    id = Column(String(40), primary_key=True)
    username = Column(String(80), unique=True, nullable=False)
    password_hash = Column(String(120), nullable=False)
    role = Column(String(40), nullable=False)
    patient_id = Column(String(40))
    staff_id = Column(String(40))
    active = Column(Boolean, nullable=False, default=True)
    failed_attempts = Column(Integer, nullable=False, default=0)
    locked_until = Column(DateTime)


class Role(Base):
    __tablename__ = "roles"
    name = Column(String(40), primary_key=True)
    description = Column(String(200), nullable=False)
