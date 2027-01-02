"""Translate the versioned job contract into the existing generation input."""

from immich_memories.analysis.runtime.plan import EditorialSelection
from immich_memories.api.models import AssetType, VideoClipInfo
from immich_memories.config import Config
from immich_memories.config.models.effects import EffectsConfig
from immich_memories.config.models.network import NetworkConfig
from immich_memories.config.models.render import RenderWorkerConfig, TitleScreenConfig
from immich_memories.generate import GenerationParams
from immich_memories.generate_film_places import FilmPlaces, ShotPlace
from immich_memories.generate_heads import FilmHeads
from immich_memories.generate_shot_layout import shot_layout
from immich_memories.processing.song_cues import SongCues
from immich_memories_render_worker.film_effects import film_effects, seen_heads
from immich_memories_render_worker.settings import HardwareBackend


def worker_config(request, *, backend: HardwareBackend = "auto") -> Config:
    """Rebuild the film-shaping half of the app's config from the envelope alone.

    The timing policy the app froze into its binding is derived from these
    fields, so anything omitted here turns every job into a spurious 409. Geocoding
    stays off whatever the envelope says: the places arrive named (`film_places`).
    """
    config = Config()
    config.render = RenderWorkerConfig()
    config.output.format = "mp4"
    config.output.codec = request.output.codec
    config.output.codec_policy = request.output.codec_policy
    config.output.hdr_mode = request.output.hdr_mode
    config.output.quality = request.output.quality
    config.hardware.enabled = True
    config.hardware.backend = backend
    config.title_screens = TitleScreenConfig.model_validate(
        request.titles.model_dump(exclude={"title", "subtitle"})
    )
    config.network = NetworkConfig.model_validate(
        request.network.model_dump() | {"geocoding": False, "geocoding_url": ""}
    )
    if request.effects is not None:
        config.effects = EffectsConfig.model_validate(request.effects.settings.model_dump())
    config.photos.duration = request.options.photo_duration
    config.trips.homebase_latitude = request.options.homebase_latitude
    config.trips.homebase_longitude = request.options.homebase_longitude
    return config


def _song_cues(request) -> SongCues:
    cues = request.plan.song_cues
    return SongCues(
        bars=tuple(cues.bars),
        peak=cues.peak,
        moment=cues.moment,
        chapters=tuple(cues.chapters),
        quiet=tuple(cues.quiet),
        chorus=tuple(cues.chorus),
    )


def generation_params(
    request,
    directory,
    client,
    progress,
    *,
    backend: HardwareBackend = "auto",
) -> GenerationParams:
    """Preserve cut order and intervals; keep all generated state in the job workspace."""
    from immich_memories_render_worker.access import immich_config

    config = worker_config(request, backend=backend)
    config.immich = immich_config(request)
    config.cache.directory = str(directory / "cache")
    config.cache.database = str(directory / "run.sqlite")
    config.cache.video_cache_enabled = False
    config.output.directory = str(directory)
    clips = []
    for chosen in request.plan.clips:
        asset = client.get_asset(str(chosen.asset_id))
        account = request.asset_accounts.get(chosen.asset_id)
        if account is not None:
            asset = asset.model_copy(update={"access_accounts": (account,)})
        clip = VideoClipInfo(
            asset=asset,
            duration_seconds=asset.duration_seconds or chosen.end,
            width=asset.width,
            height=asset.height,
            llm_emotion=chosen.llm_emotion,
        )
        if chosen.live is not None:
            _restore_live(clip, chosen.live)
        elif asset.type == AssetType.IMAGE and chosen.render_mode == "motion":
            raise ValueError("Moving Live Photos require their certified source material")
        clips.append(clip)
    params = GenerationParams(
        clips=clips,
        output_path=directory / "render.mp4",
        config=config,
        client=client,
        transition=request.plan.transition,
        transition_duration=request.plan.transition_duration,
        beat_times=tuple(request.plan.beats),
        beat_period=request.plan.beat_period,
        song_cues=_song_cues(request),
        output_resolution=request.output.resolution,
        output_orientation=request.output.orientation,
        output_crf=request.output.crf,
        output_format=None,
        no_music=True,
        upload_enabled=False,
        title=request.titles.title or None,
        subtitle=request.titles.subtitle or None,
        memory_type=request.memory.memory_type,
        person_name=request.memory.person_name,
        memory_people=request.memory.memory_people,
        memory_preset_params=request.memory.preset_params,
        date_start=request.memory.date_start,
        date_end=request.memory.date_end,
        target_duration_seconds=request.memory.target_duration_seconds,
        editorial_render_timing=request.timing.model_dump(mode="json"),
        memory_key_override=request.memory_key,
        progress_callback=progress,
        clip_segments={str(c.asset_id): (c.start, c.end) for c in request.plan.clips},
        clip_rotations={
            str(c.asset_id): c.rotation_override
            for c in request.plan.clips
            if c.rotation_override is not None
        },
        scale_mode=request.options.scale_mode,
        add_date_overlay=request.options.add_date_overlay,
        add_place_overlay=request.options.add_place_overlay,
        privacy_mode=request.options.privacy_mode,
        film_places=film_places(request.places, request.effects),
        film_effects=film_effects(request),
        heads=FilmHeads(seen_heads(request)),
        map_seconds=request.memory.map_seconds,
        editorial_selections=tuple(
            EditorialSelection(
                str(c.asset_id),
                c.start,
                c.end,
                c.render_mode,
                c.render_frame_seconds,
                has_music=c.has_music,
                sound_off=c.sound_off,
                speech=tuple(c.speech),
            )
            for c in request.plan.clips
        ),
    )
    # The app decided which neighbours share a slot (#2468); none means none here too.
    params.shot_layout = shot_layout(
        params, [[str(asset_id) for asset_id in slot] for slot in request.plan.shared_slots]
    )
    return params


def film_places(places, effects=None) -> FilmPlaces:
    """The app's place texts as the renderer reads them, keyed the way its clips are."""
    return FilmPlaces(
        {str(key): ShotPlace(place.name, place.caption) for key, place in places.shots.items()},
        None
        if places.trip_stops is None
        else tuple((stop.lat, stop.lon, stop.name) for stop in places.trip_stops),
        {} if effects is None else effects.captions,
    )


def _restore_live(clip, certificate) -> None:
    from immich_memories.processing.editorial_live_render import validate_editorial_live_clip
    from immich_memories.processing.live_material import LiveRenderMaterial

    material = LiveRenderMaterial.from_dict(certificate.material)
    clip.duration_seconds = material.duration_seconds
    clip.live_burst_still_ids = list(material.still_ids)
    clip.live_burst_video_ids = list(material.video_ids)
    clip.live_burst_trim_points = list(material.trim_points)
    clip.live_burst_shutter_timestamps = list(material.shutter_timestamps)
    clip.live_burst_material = material.as_dict()
    clip.editorial_live_manifest = certificate.model_dump(mode="json")
    validate_editorial_live_clip(clip)
