"""Say which effects this setup's films may use, without planning one."""

from immich_memories.analysis.dynamic.cost import Level, ceiling, draws_slowly
from immich_memories.analysis.dynamic.render_budget import MEMORY_FLOOR, memory_limit
from immich_memories.config.loader import Config
from immich_memories.preflight import CheckResult, CheckStatus


def _auto_limits(config: Config) -> str:
    if config.render.enabled:
        return " The worker reports no CPU or memory limit. Auto uses the two-core estimate."
    memory = memory_limit(config)
    if memory is not None and memory < MEMORY_FLOOR:
        return " Below 4 GB, Auto skips the arch and tilted maps."
    return ""


def check_effects(config: Config) -> CheckResult:
    """The effects the setting and the machine that renders leave."""
    name = "Film effects"
    if not config.effects.enabled:
        return CheckResult(name, CheckStatus.SKIPPED, "Classic (effects off)")
    most = ceiling(config, config.output.resolution_tuple)
    if most is Level.NONE:
        return CheckResult(
            name,
            CheckStatus.WARNING,
            "None: the render worker is older than the app and draws no effects",
            "Films rendered there show their shots plainly. Update the render worker",
        )
    said = f"Up to {most.name.lower()} effects"
    if config.effects.level == "auto":
        return CheckResult(
            name,
            CheckStatus.OK,
            f"{said}. Auto keeps estimated extra time under 20% of the time to generate "
            f"the same film with effects off. Route maps count separately.{_auto_limits(config)}",
        )
    if most is Level.HEAVY and draws_slowly(config, config.output.resolution_tuple):
        return CheckResult(
            name,
            CheckStatus.WARNING,
            f"{said}. The processor draws them",
        )
    return CheckResult(name, CheckStatus.OK, said)
