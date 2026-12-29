"""Say which effects this setup's films may use, without planning one."""

from immich_memories.analysis.dynamic.cost import Machine, allowance, draws_slowly
from immich_memories.config.loader import Config
from immich_memories.preflight import CheckResult, CheckStatus


def check_effects(config: Config) -> CheckResult:
    """The effects the settings, the tier and the rendering machine leave."""
    name = "Film effects"
    if not config.effects.enabled:
        return CheckResult(name, CheckStatus.SKIPPED, "Effects are switched off")
    chosen_for = allowance(config)
    if chosen_for is Machine.WORKER:
        return CheckResult(
            name,
            CheckStatus.WARNING,
            "None: a render worker draws no effects yet",
            "Films rendered there show their shots plainly. Leave render.worker_base_url empty "
            "to render here, with effects",
        )
    if chosen_for is Machine.CPU:
        return CheckResult(name, CheckStatus.OK, "Those a plain processor draws well")
    if draws_slowly(config, config.output.resolution_tuple):
        return CheckResult(
            name,
            CheckStatus.WARNING,
            "All, though this machine has no graphics chip to draw the heavy ones",
            "They take long on the processor. effects.heavy: false leaves them out",
        )
    return CheckResult(name, CheckStatus.OK, "All")
