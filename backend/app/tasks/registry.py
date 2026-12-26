"""Реестр встроенных задач: поиск семейства, генерация, проверка ответа и действия.

Новое семейство описывается записью ``FAMILY`` в своём модуле.
Чтобы включить его в платформу, добавьте модуль в ``FAMILY_MODULES`` ниже.
"""

from __future__ import annotations

import hashlib
import json
from typing import NamedTuple

from app.task_support.family import State, TaskFamily, Transition

from . import (
    chess_coverage,
    classic_math,
    dice_chess,
    dynamic_geometry,
    fold_punch,
    geo_probability,
    geo_transform,
    hidden_wiring,
    machine_reach,
)
from .zendo import graph, grid, point, token


class GeneratedTask(NamedTuple):
    public_state: State
    private_state: State


# Этот порядок используется в конструкторе контеста и песочнице.
FAMILY_MODULES = (
    graph,
    token,
    point,
    grid,
    hidden_wiring,
    machine_reach,
    fold_punch,
    chess_coverage,
    geo_transform,
    geo_probability,
    dice_chess,
    classic_math,
    dynamic_geometry,
)
FAMILIES: dict[str, TaskFamily] = {
    module.FAMILY.key: module.FAMILY for module in FAMILY_MODULES
}
ALIASES: dict[str, str] = {}
for family in FAMILIES.values():
    for alias in (family.key, *family.aliases):
        ALIASES[alias.casefold()] = family.key


def resolve_family(name: object) -> str | None:
    """Найти ключ семейства по его имени или одному из допустимых сокращений."""

    if not isinstance(name, str):
        return None
    normalized_name = name.strip().casefold()
    return ALIASES.get(normalized_name)


def family_for(key: str, version: str | None = None) -> TaskFamily:
    family = FAMILIES.get(key)
    if family is None or version not in (
        None,
        family.version,
        *family.readable_versions,
    ):
        raise ValueError(f"Unsupported task family: {key!r}, version={version!r}")
    return family


def derive_task_seed(
    attempt_seed: int, ordinal: int, family: str, generator_version: str
) -> int:
    """Получить воспроизводимый seed из seed попытки, номера задачи и версии генератора."""

    identity = json.dumps(
        [attempt_seed, ordinal, family, generator_version],
        ensure_ascii=True,
        separators=(",", ":"),
    ).encode("ascii")
    digest = hashlib.sha256(identity).digest()
    # 63 бита помещаются в знаковый BigInteger базы данных.
    return int.from_bytes(digest[:8], byteorder="big") & ((1 << 63) - 1)


def generate_task(
    *,
    family: str,
    generator_version: str,
    seed: int,
    difficulty: int,
    context: State | None = None,
) -> GeneratedTask:
    selected_family = family_for(family, generator_version)
    if generator_version != selected_family.version:
        raise ValueError(
            f"{family!r} tasks are generated only as {selected_family.version!r}"
        )
    public_state, private_state = selected_family.generate(
        seed, difficulty, context or {}
    )
    return GeneratedTask(public_state, private_state)


def evaluate_task(
    *, family: str, generator_version: str, answer: str, private_state: State
) -> State:
    return family_for(family, generator_version).evaluate(answer, private_state)


def interact_task(
    *,
    family: str,
    generator_version: str,
    action_type: str,
    action_payload: State,
    public_state: State,
    private_state: State,
) -> Transition:
    action = family_for(family, generator_version).actions.get(action_type)
    if action is None:
        raise ValueError(
            f"Unsupported task interaction: family={family!r}, action={action_type!r}"
        )
    return action(action_payload, public_state, private_state)


def generator_version_for(family: str) -> str:
    return family_for(family).version
