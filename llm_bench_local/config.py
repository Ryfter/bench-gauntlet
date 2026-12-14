from __future__ import annotations

import fnmatch
import ipaddress
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import yaml
from pydantic import BaseModel, Field, ValidationError, model_validator

from llm_bench_local import errors, legacy


class Target(BaseModel):
    name: str
    base_url: str
    api: Literal["openai"] = "openai"
    enrich: str | None = None
    box: str | None = None


class Box(BaseModel):
    id: str
    hardware: str  # public label, e.g. "RTX 5090 desktop"
    vram_gb: float
    usage_class: Literal["tight", "broad"] = "broad"
    busy: bool = False


class ModelProfile(BaseModel):
    """A load profile: model @ context — the unit under test."""
    target: str
    id: str
    context: int
    judge: bool = True  # set False for models that can't output valid JSON verdicts


class LLMBenchConfig(BaseModel):
    targets: list[Target] = Field(default_factory=list)
    boxes: list[Box] = Field(default_factory=list)
    models: list[ModelProfile] = Field(default_factory=list)
    keep_list: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_references(self) -> LLMBenchConfig:
        # Lookups take the first match, so a duplicate would hide a `busy: true` entry.
        for kind, names in (("box id", [box.id for box in self.boxes]),
                            ("target name", [target.name for target in self.targets])):
            duplicates = sorted({name for name in names if names.count(name) > 1})
            if duplicates:
                raise ValueError(f"duplicate {kind}(s): {', '.join(map(repr, duplicates))}")
        target_names = {target.name for target in self.targets}
        box_ids = {box.id for box in self.boxes}
        for target in self.targets:
            if target.box is None or target.box not in box_ids:
                raise ValueError(f"target {target.name!r} has no configured box")
        for model in self.models:
            if model.target not in target_names:
                raise ValueError(f"model {model.id!r} has no configured target")
        return self

    def target_by_name(self, name: str) -> Target | None:
        return next((t for t in self.targets if t.name == name), None)

    def box_by_id(self, box_id: str) -> Box | None:
        return next((b for b in self.boxes if b.id == box_id), None)

    def box_for_target(self, target_name: str) -> Box | None:
        target = self.target_by_name(target_name)
        if target is None or target.box is None:
            return None
        return self.box_by_id(target.box)

    def require_runnable_target(self, target_name: str) -> tuple[Target, Box]:
        target = self.target_by_name(target_name)
        if target is None:
            raise errors.LLMBenchError("configured inference target was not found")
        box = self.box_for_target(target_name)
        if box is None:
            raise errors.LLMBenchError("configured inference target has no box")
        if box.busy:
            raise errors.BoxBusy(f"box {box.id} is busy")
        return target, box

    def is_kept(self, model_id: str) -> bool:
        """True if a keep_list glob matches (case-insensitive)."""
        mid = model_id.lower()
        return any(fnmatch.fnmatch(mid, pat.lower()) for pat in self.keep_list)


def machine_of(base_url: str) -> str:
    """The host a target's URL points at, with every spelling of "here" as one."""
    host = (urlsplit(base_url).hostname or base_url).lower()
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host
    return "localhost" if address.is_loopback or address.is_unspecified else host


def busy_checker(path: str | None) -> Callable[[str], bool]:
    """Ask whether a box is busy *now*, by re-reading the config file, so that
    setting `busy: true` stops a run that is already going. An unreadable file
    (an editor mid-save) keeps the last answer."""
    last: dict[str, bool] = {}

    def is_busy(box_id: str) -> bool:
        try:
            box = load_config(path).box_by_id(box_id)
        except (errors.LLMBenchError, OSError, ValueError, yaml.YAMLError):
            return last.get(box_id, False)
        last[box_id] = bool(box and box.busy)
        return last[box_id]

    return is_busy


def _user_config_dir(name: str = legacy.CONFIG_DIR) -> Path:
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / name
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / name


def config_path(explicit: str | None = None) -> Path:
    """Resolution order: --config flag > $LLM_BENCH_LOCAL_CONFIG > user-config dir (new, then the
    pre-0.8.0 one) > ./targets.yaml."""
    if explicit:
        return Path(explicit)
    env = legacy.env("CONFIG")
    if env:
        return Path(env)
    for name in (legacy.CONFIG_DIR, legacy.OLD_CONFIG_DIR):
        user = _user_config_dir(name) / "targets.yaml"
        if user.exists():
            return user
    return Path("targets.yaml")


def load_config(explicit: str | None = None) -> LLMBenchConfig:
    path = config_path(explicit)
    if not path.exists():
        raise errors.ConfigNotFound(str(path))
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise errors.ConfigInvalid(str(path), f"YAML parse error: {exc}") from exc
    try:
        return LLMBenchConfig.model_validate(data)
    except ValidationError as exc:
        raise errors.ConfigInvalid(str(path), str(exc)) from exc
