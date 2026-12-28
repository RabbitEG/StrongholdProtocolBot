"""Deployment-owned group profiles. A prepared profile never grants membership."""

from collections.abc import Mapping
from dataclasses import dataclass
import re

from .config_profiles import PROFILES, profile_key, resolve_settings
from .runtime_config import _setting_change


@dataclass(frozen=True)
class GroupPolicy:
    group: str
    config_user: str = ""
    preset: str = ""

    @property
    def prefix(self) -> str:
        return f"QQ_GROUP_{self.group}_" if self.config_user else ""

    def defaults(self) -> dict[str, str]:
        if not self.prefix:
            return {}
        options = resolve_settings({"preset": self.preset}, "openai")
        options.update(mode="local", command_scheme="slash_mention")
        return dict(_setting_change(k, v, options["provider"]) for k, v in options.items())


def group_policies(values: Mapping[str, str]) -> list[GroupPolicy]:
    """Keep the original group's unprefixed configuration. Extra groups fail closed."""
    raw = values.get("QQ_GROUP_IDS", "").strip()
    groups = [g.strip() for g in raw.split(",")] if raw else []
    if len(set(groups)) != len(groups) or any(not re.fullmatch(r"[1-9][0-9]{0,19}", g) for g in groups):
        raise ValueError("QQ_GROUP_IDS 必须是逗号分隔且不重复的数字群号")
    result = []
    for index, group in enumerate(groups):
        prefix = f"QQ_GROUP_{group}_"
        if index == 0 and not any(key.startswith(prefix) for key in values):
            result.append(GroupPolicy(group))
            continue
        user = values.get(prefix + "CONFIG_USER_ID", "").strip()
        preset = profile_key(values.get(prefix + "PRESET", "deepseek"))
        # Existing private group configurations may still use the retired deployment keys.
        if preset == "economy":
            preset = "deepseek"
        if not re.fullmatch(r"[1-9][0-9]{0,19}", user) or preset not in PROFILES:
            raise ValueError("独立群必须指定唯一数字配置账号和有效模型预设")
        result.append(GroupPolicy(group, user, preset))
    return result


def selected_group(policies: list[GroupPolicy], requested: str | None) -> str:
    groups = [policy.group for policy in policies]
    if requested and requested in groups:
        return requested
    if not requested and len(groups) == 1:
        return groups[0]
    raise ValueError("请用 --group-id 指定 QQ_GROUP_IDS 中的一个群号")
