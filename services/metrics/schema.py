from pydantic import AwareDatetime, BaseModel, Field, field_validator


class MetricSample(BaseModel):
    serverId: str = Field(min_length=1, max_length=255)
    timestamp: AwareDatetime
    cpuPercent: float = Field(ge=0, le=100, allow_inf_nan=False, strict=True)
    ramPercent: float = Field(ge=0, le=100, allow_inf_nan=False, strict=True)
    diskPercent: float = Field(ge=0, le=100, allow_inf_nan=False, strict=True)

    @field_validator('timestamp', mode='before')
    @classmethod
    def timestamp_is_a_string(cls, value):
        if not isinstance(value, str):
            raise ValueError('timestamp must be an ISO 8601 string')
        return value
