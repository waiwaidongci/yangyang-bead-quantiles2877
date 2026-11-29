from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from src.constants.workflow import VersionStatus


class VersionCreate(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    label: str = Field(min_length=2, max_length=140)
    dataset_id: int = Field(gt=0)
    settings: dict[str, Any] = Field(default_factory=dict, max_length=20)
    status: VersionStatus = VersionStatus.CANDIDATE
    fit_batch_ids: list[int] = Field(default_factory=list, max_length=200)


class VersionInfo(BaseModel):
    id: int
    label: str
    status: str
    created_at: str
    dataset_id: int
    fingerprint: str
    defeated_version_id: int | None
    fit_batch_ids: list[int]


class BagIn(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    sample_id: str = Field(min_length=1, max_length=80)
    role: Literal['sealed', 'transfer']
    d50_um: float = Field(gt=0, le=10_000)


class BatchSeal(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    name: str = Field(min_length=2, max_length=140)
    incumbent_version_id: int = Field(gt=0)
    candidate_version_id: int = Field(gt=0)
    settings: dict[str, Any] = Field(default_factory=dict, max_length=20)
    bags: list[BagIn] = Field(min_length=1, max_length=5000)
    reverification: bool = False


class MeasurementIn(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    sample_id: str = Field(min_length=1, max_length=80)
    bench: Literal['test', 'reference'] = 'reference'
    d50_um: float = Field(gt=0, le=10_000)


class MeasurementsIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    measurements: list[MeasurementIn] = Field(min_length=1, max_length=5000)


class BatchSummary(BaseModel):
    id: int
    name: str
    status: str
    created_at: str
    incumbent_version_id: int
    candidate_version_id: int
    reverification: bool
