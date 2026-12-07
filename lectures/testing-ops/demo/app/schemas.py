"""Pydantic-схемы Task Tracker (как в лекции по FastAPI)."""

from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictFloat, model_validator


class Priority(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class TaskCreate(BaseModel):
    title: str = Field(min_length=3, max_length=100, examples=["Подготовить семинар"])
    description: Optional[str] = Field(default=None, max_length=1000)
    priority: Priority = Field(default=Priority.MEDIUM, examples=["high"])
    # Strict*: true не превращается в 1.0, 0 не превращается в False — как и обещает схема.
    estimate_hours: StrictFloat = Field(default=1.0, gt=0, le=40, examples=[2.5])


class TaskUpdate(BaseModel):
    # minProperties: правило «хотя бы одно поле» попадает в контракт, а не только в код.
    model_config = ConfigDict(json_schema_extra={"minProperties": 1})

    title: Optional[str] = Field(default=None, min_length=3, max_length=100)
    description: Optional[str] = Field(default=None, max_length=1000)
    priority: Optional[Priority] = None
    estimate_hours: Optional[StrictFloat] = Field(default=None, gt=0, le=40)
    done: Optional[StrictBool] = None

    @model_validator(mode="after")
    def require_any_field(self) -> "TaskUpdate":
        if not self.model_fields_set:  # то же правило, что minProperties: 1 в схеме
            raise ValueError("Нужно передать хотя бы одно поле")
        return self


class TaskResponse(TaskCreate):
    task_id: int
    done: bool = False
    created_at: datetime


class ErrorResponse(BaseModel):
    detail: str
