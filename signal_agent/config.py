"""Typed configuration: user safety rules, objective weights, and seed policy."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator


class Rules(BaseModel):
    """User-supplied signal timing constraints. Every plan must satisfy these."""

    model_config = ConfigDict(extra="forbid")

    min_green_through: int = Field(10, ge=1, description="Min green for a through stage (s)")
    min_green_left: int = Field(5, ge=1, description="Min green for a protected-left stage (s)")
    max_green: int = Field(90, ge=5, description="Max green for any stage (s)")
    min_cycle: int = Field(50, ge=10, description="Min cycle length (s)")
    max_cycle: int = Field(150, ge=20, description="Max cycle length (s)")
    yellow: int = Field(3, ge=3, description="Yellow change interval (s)")
    all_red: int = Field(1, ge=0, description="All-red clearance interval (s)")
    ped_walk: float = Field(7.0, ge=0, description="Pedestrian WALK interval (s)")
    ped_speed: float = Field(1.07, gt=0, description="Pedestrian clearance speed (m/s), 3.5 ft/s per MUTCD")
    lane_width: float = Field(3.2, gt=0, description="Lane width used for crossing distance (m)")
    common_cycle: bool = Field(True, description="All signals share one cycle so offsets stay meaningful")

    @model_validator(mode="after")
    def _ordered(self) -> "Rules":
        if self.min_cycle >= self.max_cycle:
            raise ValueError("min_cycle must be below max_cycle")
        return self


class ObjectiveWeights(BaseModel):
    """How traffic metrics combine into the single score the agent minimises."""

    model_config = ConfigDict(extra="forbid")

    # 0.0 won the pilot: 0.25 was worse on both mean and slowest-origin delay. The gate still
    # refuses any step that makes the slowest origin much worse.
    worst_origin: float = Field(0.0, ge=0, description="Weight on (worst origin delay - mean delay)")
    teleport_per_100: float = Field(5.0, ge=0, description="Seconds added per teleport per 100 vehicles")
    spillback: float = Field(0.5, ge=0, description="Seconds added per percentage point of spillback")
    unfinished_per_100: float = Field(1.0, ge=0, description="Seconds added per unfinished trip per 100 vehicles")


class Gate(BaseModel):
    """The no-new-jams check a candidate must pass, beyond improving the objective."""

    model_config = ConfigDict(extra="forbid")

    min_improvement: float = Field(0.1, ge=0, description="Objective gain required to accept (s)")
    max_spillback_rise: float = Field(1.0, ge=0, description="Allowed rise in spillback share (points)")
    max_worst_origin_rise: float = Field(0.10, ge=0, description="Allowed relative rise in worst origin delay")
    max_teleport_rise: float = Field(0.0, ge=0, description="Allowed rise in mean teleports")


class SeedPolicy(BaseModel):
    """Seeds the optimizer sees are disjoint from those used to report results."""

    model_config = ConfigDict(extra="forbid")

    train: list[int] = [101, 102, 103, 104, 105]
    validation: list[int] = [501, 502, 503, 504, 505]
    holdout: list[int] = list(range(9001, 9021))

    @model_validator(mode="after")
    def _disjoint(self) -> "SeedPolicy":
        t, v, h = set(self.train), set(self.validation), set(self.holdout)
        if t & v or t & h or v & h:
            raise ValueError("train, validation and holdout seeds must be disjoint")
        return self


class LLMConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str = "llama3:8b"
    host: str = "http://localhost:11434"
    temperature: float = 0.2
    num_predict: int = 200
    num_ctx: int = 2048
    timeout_s: float = 600.0
    max_retries: int = 2
    think: bool | None = None  # False turns off step-by-step thinking in models that have it, such as Qwen3


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rules: Rules = Rules()
    objective: ObjectiveWeights = ObjectiveWeights()
    gate: Gate = Gate()
    seeds: SeedPolicy = SeedPolicy()
    llm: LLMConfig = LLMConfig()
    workers: int = Field(6, ge=1)
    build_dir: str = "build"
    results_dir: str = "results"


def load_settings(path: str | Path | None = None) -> Settings:
    if path is None:
        return Settings()
    with open(path, encoding="utf-8") as f:
        return Settings.model_validate(yaml.safe_load(f) or {})
