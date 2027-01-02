"""The audience gate of one film, as selection asks it about its shots and about extra pictures."""

from __future__ import annotations

from functools import partial
from pathlib import Path

from immich_memories.analysis.audience.exposure_chains import ExposureChains
from immich_memories.analysis.audience.shareability import SHAREABLE
from immich_memories.analysis.audience.tiers import audience_check_for
from immich_memories.analysis.audience.verdicts import AudienceBank, AudienceGate
from immich_memories.analysis.film.contract import StructurePlannerPorts, StructurePlanningInput
from immich_memories.analysis.film.material import Material, refresh_candidates, starred_of


def film_gate(
    source: StructurePlanningInput,
    ports: StructurePlannerPorts,
    material: Material,
    library: AudienceBank,
    *,
    bank_path: Path,
) -> AudienceGate:
    """The gate at this film's sharing level, over the facts this film reads."""
    chains = ExposureChains(source.assets, source.audience_annotations, source.companion_detectors)
    return AudienceGate(
        ports.judge,
        audience=source.audience,
        annotations=source.audience_annotations,
        flag_rows=source.shareability_flags,
        lines=source.annotations,
        bank_path=bank_path,
        library=library,
        check_audience=audience_check_for(
            source.config.editorial.preparation.tier,
            strict_sharing=source.config.editorial.strict_sharing and source.audience == SHAREABLE,
            local_reader=ports.laya is not None,
        ),
        chains=chains,
        companion_heads=source.companion_detectors,
        activity_reader=ports.laya.activity_answers if ports.laya else None,
        prepare_candidates=partial(refresh_candidates, source, ports, material, chains)
        if ports.prepare_candidates
        else None,
        ocr_text_of=ports.document_ocr_text,
        protected=source.owner_required_asset_ids,
        starred=starred_of(source.assets),
    )
