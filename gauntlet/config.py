from __future__ import annotations

import fnmatch
import os
import sys
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, ValidationError, model_validator

from gauntlet import errors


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


class GauntletConfig(BaseModel):
    targets: list[Target] = Field(default_factory=list)
    boxes: list[Box] = Field(default_factory=list)
    models: list[ModelProfile] = Field(default_factory=list)
    keep_list: list[str] = Field(default_factory=list)

    def target_by_name(self, name: str) -> Target | None:
        return next((t for t in self.targets if t.name == name), None)

    def box_by_id(self, box_id: str) -> Box | None:
        return next((b for b in self.boxes if b.id == box_id), None)

    def box_for_target(self, target_name: str) -> Box | None:
        target = self.target_by_name(target_name)
        if target is None or target.box is None:
            return None
        return self.box_by_id(target.box)

    def is_kept(self, model_id: str) -> bool:
        """True if a keep_list glob matches (case-insensitive)."""
        mid = model_id.lower()
        return any(fnmatch.fnmatch(mid, pat.lower()) for pat in self.keep_list)

    @model_validator(mode="after")
    def _references_resolve(self) -> GauntletConfig:
        """Reject dangling box/target names. A typo used to skip `busy: true`."""
        box_ids = [box.id for box in self.boxes]
        if len(box_ids) != len(set(box_ids)):
            dupes = sorted({box_id for box_id in box_ids if box_ids.count(box_id) > 1})
            raise ValueError(
                f"duplicate box id(s) {dupes}; box ids must be unique so busy/VRAM rules bind once"
            )
        target_names = [target.name for target in self.targets]
        if len(target_names) != len(set(target_names)):
            dupes = sorted({name for name in target_names if target_names.count(name) > 1})
            raise ValueError(
                f"duplicate target name(s) {dupes}; target names must be unique"
            )
        known_boxes = set(box_ids)
        known_targets = set(target_names)
        for target in self.targets:
            if target.box is not None and target.box not in known_boxes:
                raise ValueError(
                    f"target {target.name!r} references unknown box {target.box!r}; "
                    "fix the box id (a typo skips busy: true and runs inference on that machine)"
                )
        for profile in self.models:
            if profile.target not in known_targets:
                raise ValueError(
                    f"model {profile.id!r} references unknown target {profile.target!r}; "
                    "fix the target name so the run can open a client"
                )
        return self


def _user_config_dir() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "gauntlet"
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "gauntlet"


def config_path(explicit: str | None = None) -> Path:
    """Resolution order: --config flag > $GAUNTLET_CONFIG > user-config dir > ./targets.yaml."""
    if explicit:
        return Path(explicit)
    env = os.environ.get("GAUNTLET_CONFIG")
    if env:
        return Path(env)
    user = _user_config_dir() / "targets.yaml"
    if user.exists():
        return user
    return Path("targets.yaml")


def load_config(explicit: str | None = None) -> GauntletConfig:
    path = config_path(explicit)
    if not path.exists():
        raise errors.ConfigNotFound(str(path))
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise errors.ConfigInvalid(str(path), f"YAML parse error: {exc}") from exc
    try:
        return GauntletConfig.model_validate(data)
    except ValidationError as exc:
        raise errors.ConfigInvalid(str(path), str(exc)) from exc
