"""Say which effects this setup's films may use, without planning one."""

from immich_memories.analysis.dynamic.cost import Level, ceiling, draws_slowly
from immich_memories.config.loader import Config
from immich_memories.preflight import CheckResult, CheckStatus


def check_effects(config: Config) -> CheckResult:
    """The effects the setting and the machine that renders leave."""
    name = "Film effects"
    if not config.effects.enabled:
        return CheckResult(name, CheckStatus.SKIPPED, "Effects are switched off")
    most = ceiling(config)
    if most is Level.NONE:
        return CheckResult(
            name,
            CheckStatus.WARNING,
            "None: the render worker is older than the app and draws no effects",
            "Films rendered there show their shots plainly. Update the render worker",
        )
    said = f"Up to {most.name.lower()} ones"
    if most is Level.HEAVY and draws_slowly(config, config.output.resolution_tuple):
        return CheckResult(
            name,
            CheckStatus.WARNING,
            f"{said}, though this machine has no graphics chip to draw them",
            "They take long on the processor. effects.level: medium leaves them out",
        )
    return CheckResult(name, CheckStatus.OK, said)
