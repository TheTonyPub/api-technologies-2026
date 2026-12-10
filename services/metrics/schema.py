import re

from pydantic import AwareDatetime, BaseModel, Field, field_validator


DATE_TIME = re.compile(
    r'[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}'
    r'(?:\.[0-9]+)?(?:[Zz]|[+-][0-9]{2}:[0-9]{2})'
)


class MetricSample(BaseModel):
    serverId: str = Field(min_length=1, max_length=255)
    timestamp: AwareDatetime
    cpuPercent: float = Field(ge=0, le=100, allow_inf_nan=False, strict=True)
    ramPercent: float = Field(ge=0, le=100, allow_inf_nan=False, strict=True)
    diskPercent: float = Field(ge=0, le=100, allow_inf_nan=False, strict=True)

    @field_validator('serverId')
    @classmethod
    def valid_server_id(cls, value):
        if not value.strip() or '\x00' in value:
            raise ValueError('serverId must contain text and cannot contain a null character')
        return value

    @field_validator('timestamp', mode='before')
    @classmethod
    def timestamp_has_timezone(cls, value):
        if not isinstance(value, str) or not DATE_TIME.fullmatch(value):
            raise ValueError('timestamp must be a date-time string with a timezone')
        return value
