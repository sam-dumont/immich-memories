"""Put the shots of a shared slot on one canvas, each in its own cell (#2468).

Each video cell is decoded by the assembly's own decoder at the cell's size, so it
gets what a lone video gets: its rotation, the film's transfer, and the GPU scaling
where the machine has one; it fills its cell, cropped about its centre (there is no
framing for videos). A still was already made at its cell's size by preparation,
cropped around its faces and held still (`generate_photos`). Each frame is the
slot's wash with the cells on top (`slot_motion`), and streams into an intermediate
the film decodes like any other shot, so its joins, captions, music and timing
treat the slot as one shot.

Memory stays flat: one frame per cell and one canvas, whatever the slot's length.

A video cell shorter than the slot holds its last frame. The slot's sound is its
longest video's, the others muted; a slot of stills has none.
"""

from __future__ import annotations

import logging
import subprocess
from collections.abc import Generator, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from immich_memories.analysis.facts.framing_target import PictureFaces
from immich_memories.processing.assembly_config import AssemblyClip, AssemblySettings
from immich_memories.processing.encoding_plan import (
    hdr_pipe_format,
    intermediate_encoding_plan,
    software_fallback_plan,
)
from immich_memories.processing.ffmpeg_threads import with_cpu_threads
from immich_memories.processing.join_canvas import JOIN_RATE, Canvas
from immich_memories.processing.join_policy import FADE, fitting_join, overlap_seconds
from immich_memories.processing.picture_mix import mix
from immich_memories.processing.shot_layout import (
    CellBox,
    SharedSlot,
    ShotLayout,
    cell_boxes,
    grouped,
)
from immich_memories.processing.slot_motion import (
    CellPose,
    cell_pose,
    cell_shift,
    paint_cell,
    wash,
)
from immich_memories.processing.slot_timing import SlotTiming, slot_entrances

if TYPE_CHECKING:
    from immich_memories.processing.ffmpeg_prober import FFmpegProber

logger = logging.getLogger(__name__)

__all__ = ["CanvasFrame", "compose_shared_slots", "render_shared_slot"]

_SLOT_ERRORS = (OSError, subprocess.SubprocessError, RuntimeError, ValueError)


@dataclass(frozen=True)
class CanvasFrame:
    """A planar 4:2:0 frame the cells are copied into: 8-bit SDR, or 10-bit in 16-bit words."""

    width: int
    height: int
    ten_bit: bool
    transfer: str | None = None

    def blank(self) -> np.ndarray:
        """Black at video range: Y 16 (64 in 10 bits), chroma at its middle."""
        luma, chroma = (64, 512) if self.ten_bit else (16, 128)
        dtype = np.uint16 if self.ten_bit else np.uint8
        frame = np.full(self.width * self.height * 3 // 2, chroma, dtype=dtype)
        frame[: self.width * self.height] = luma
        return frame

    def compose(
        self,
        frame: np.ndarray,
        cells: Sequence[np.ndarray],
        boxes: Sequence[CellBox],
        t: float,
        timing: SlotTiming,
    ) -> None:
        """Fill ``frame`` with the slot at ``t``: its wash, then each cell as present as it
        is then (`slot_motion`). The frame and the boxes never move."""
        canvas = (self.width, self.height)
        stacked = self.height > self.width
        poses = [cell_pose(index, t, timing, stacked=stacked) for index in range(len(cells))]
        shifts = [cell_shift(pose, box, canvas) for pose, box in zip(poses, boxes, strict=True)]
        coming = {
            index: pose.opacity
            for index, pose in enumerate(poses)
            if self.transfer is not None and 0 < pose.opacity < 1
        }
        # In an HDR film a cell that fades in is drawn whole, and mixed with what was there below.
        poses = [
            replace(pose, opacity=0.0) if index in coming else pose
            for index, pose in enumerate(poses)
        ]
        for plane, scale in zip(range(3), (1, 2, 2), strict=True):
            target = _plane(frame, self.width, self.height, plane)
            planes = [
                _plane(cell, box.width, box.height, plane)
                for cell, box in zip(cells, boxes, strict=True)
            ]
            wash(planes, boxes, target)
            for picture, box, pose, shift in zip(planes, boxes, poses, shifts, strict=True):
                paint_cell(target, picture, box, pose, scale, shift)
        for index, share in coming.items():
            self._fade_in(frame, cells[index], boxes[index], shifts[index], share)

    def _fade_in(
        self,
        frame: np.ndarray,
        cell: np.ndarray,
        box: CellBox,
        shift: tuple[int, int],
        share: float,
    ) -> None:
        """Mix one cell with what the frame shows in its place."""
        # Boxes and shifts are even: whole pixels of the planes of colour too.
        x, y = box.x + shift[0], box.y + shift[1]
        left, right = max(0, x), min(self.width, x + box.width)
        top, bottom = max(0, y), min(self.height, y + box.height)
        if left >= right or top >= bottom:
            return
        parts = [
            _plane(frame, self.width, self.height, plane)[
                top // scale : bottom // scale, left // scale : right // scale
            ]
            for plane, scale in zip(range(3), (1, 2, 2), strict=True)
        ]
        before = np.concatenate([part.ravel() for part in parts])
        whole = CellPose()
        for plane, scale in zip(range(3), (1, 2, 2), strict=True):
            target = _plane(frame, self.width, self.height, plane)
            paint_cell(target, _plane(cell, box.width, box.height, plane), box, whole, scale, shift)
        after = np.concatenate([part.ravel() for part in parts])
        mixed = np.empty_like(before)
        size = right - left, bottom - top
        mix(before, after, share, mixed, Canvas(*size, JOIN_RATE, transfer=self.transfer))
        for plane, part in enumerate(parts):
            part[:] = _plane(mixed, *size, plane)


def _plane(frame: np.ndarray, width: int, height: int, index: int) -> np.ndarray:
    luma = width * height
    chroma = luma // 4
    if index == 0:
        return frame[:luma].reshape(height, width)
    start = luma + (index - 1) * chroma
    return frame[start : start + chroma].reshape(height // 2, width // 2)


def _sound_cell(cells: Sequence[AssemblyClip], prober: FFmpegProber) -> AssemblyClip | None:
    """The slot's sound: its longest video with an audio stream, the first on a tie."""
    heard = [
        c for c in cells if not (c.is_photo or c.sound_off) and prober.has_audio_stream(c.path)
    ]
    return max(heard, key=lambda c: c.duration) if heard else None


def _faces(cells: Sequence[AssemblyClip]) -> PictureFaces:
    return PictureFaces(
        tuple(face for cell in cells for face in cell.known_faces.faces),
        frozenset().union(*(cell.known_faces.subject_ids for cell in cells)),
    )


def _delayed(frames: Generator[np.ndarray, None, object], count: int):
    """The cell's first frame ``count`` more times, then the rest: a video cell starts
    playing where the slot's budget starts, and holds its first picture coming in."""
    try:
        first = next(frames, None)
        if first is None:
            return
        for _ in range(count + 1):
            yield first
        yield from frames
    finally:
        frames.close()


def _held_frames(frames: Generator[np.ndarray, None, object], limit: int):
    """The cell's frames up to its own length; past its end the canvas keeps the last one."""
    try:
        for count, frame in enumerate(frames):
            if count >= limit:
                return
            yield frame
    finally:
        frames.close()


def _cell_frames(
    cell: AssemblyClip,
    box: CellBox,
    fps: int,
    settings: AssemblySettings,
    prober: FFmpegProber,
    hdr_type: str | None,
    pipe_format: str,
    software: bool,
    limit: int,
):
    from immich_memories.processing.assembly_engine import create_assembly_context
    from immich_memories.processing.streaming_frame_decoder import make_decoder

    ctx = create_assembly_context(
        settings, prober, [cell], box.width, box.height, announce_mixed_hdr=False
    )
    if software:
        ctx = replace(ctx, decode_capabilities=None)
    decoder = make_decoder(
        cell,
        0,
        box.width,
        box.height,
        fps,
        ctx,
        # The film's own privacy blur and captions run over the whole slot later.
        privacy_mode=False,
        # Every cell is filled: no bars or blurred fill inside it, whatever the film's look.
        scale_mode="cover",
        hdr_type=hdr_type,
        probe_cache=prober.probe_cache,
        planar_sdr=True,
        hdr_pipe_format=pipe_format,
    )
    return _held_frames(decoder.iter_borrowed_frames(), limit)


def _take_cells(
    sources: Sequence[Generator[np.ndarray, None, None]], latest: list[np.ndarray]
) -> None:
    """Each cell's next frame into ``latest``; a cell past its end keeps its last one."""
    first = not latest
    for number, source in enumerate(sources):
        cell = next(source, None)
        if cell is None:
            if first:
                raise RuntimeError("a shot of the slot decoded to no frame")
            continue
        # Decoders lend their buffer: the copy outlives the next read.
        if first:
            latest.append(np.array(cell))
        else:
            latest[number][:] = cell


def _encode(
    cells: Sequence[AssemblyClip],
    boxes: Sequence[CellBox],
    canvas: tuple[int, int],
    timing: SlotTiming,
    fps: int,
    settings: AssemblySettings,
    prober: FFmpegProber,
    output: Path,
    *,
    software: bool,
) -> None:
    from immich_memories.processing.streaming_assembler import StreamingEncoder

    # Software x264 near-lossless: its 4:2:0 planes are what the cells arrive in,
    # on every machine, and the film's own encode stays the only lossy step that counts.
    plan = intermediate_encoding_plan(software_fallback_plan(settings.encoding_plan))
    hdr_type = plan.target_transfer.value if plan.hdr else None
    pipe_format = hdr_pipe_format(plan)
    layout = CanvasFrame(*canvas, ten_bit=plan.hdr, transfer=hdr_type)
    frames_total = max(1, round(timing.seconds * fps))
    lead = round(timing.lead * fps)
    sources = [
        # A still was made for the whole slot and is read for all of it, past the hold it
        # counts; a video plays its own length from where the budget starts.
        _cell_frames(
            replace(cell, duration=timing.seconds),
            box,
            fps,
            settings,
            prober,
            hdr_type,
            pipe_format,
            software,
            frames_total,
        )
        if cell.is_photo
        else _delayed(
            _cell_frames(
                cell,
                box,
                fps,
                settings,
                prober,
                hdr_type,
                pipe_format,
                software,
                max(1, int(cell.duration * fps)),
            ),
            lead,
        )
        for cell, box in zip(cells, boxes, strict=True)
    ]
    frame = layout.blank()
    latest: list[np.ndarray] = []
    encoder = StreamingEncoder(output, canvas[0], canvas[1], fps, plan)
    encoder.start()
    try:
        for index in range(frames_total):
            _take_cells(sources, latest)
            layout.compose(frame, latest, boxes, index / fps, timing)
            encoder.write_frame(frame)
    finally:
        for source in sources:
            source.close()
        encoder.finish()


def _with_sound(video: Path, sound: AssemblyClip | None, timing: SlotTiming, output: Path) -> Path:
    """The slot's picture with its one sound, from where the budget starts (its video
    starts playing there), padded with silence to the slot's length."""
    if sound is None:
        return video
    command = [
        "ffmpeg", "-y", "-v", "error",
        "-i", str(video),
        "-ss", f"{sound.input_seek:.6f}", "-t", f"{sound.duration:.6f}", "-i", str(sound.path),
        "-map", "0:v", "-map", "1:a:0",
        "-c:v", "copy", "-af", f"adelay={round(timing.lead * 1000)}:all=1,apad",
        "-c:a", "aac", "-b:a", "256k",
        "-t", f"{timing.seconds:.6f}", "-movflags", "+faststart",
        str(output),
    ]  # fmt: skip
    subprocess.run(with_cpu_threads(command), check=True, capture_output=True, timeout=600)  # noqa: S603
    video.unlink(missing_ok=True)
    return output


def render_shared_slot(
    cells: Sequence[AssemblyClip],
    canvas: tuple[int, int],
    fps: int,
    settings: AssemblySettings,
    prober: FFmpegProber,
    work_dir: Path,
    joins: tuple[float, float] = (0.0, 0.0),
    entrance: str = "none",
    *,
    seconds: float | None = None,
    there: bool = False,
) -> AssemblyClip:
    """One shot showing ``cells`` side by side (or stacked): the longest of them in place,
    with the cells' way in and out added around it, and long enough to look at each of
    them (`slot_timing`).

    ``joins`` are the seconds the film's joins before and after the slot overlap it;
    ``entrance`` is how its cells come in (`slot_timing.ENTRANCES`). ``seconds`` is the
    length the music's beat gave the slot: its cells hold for what that adds. ``there``
    has them in place from the first frame to the last.
    """
    from immich_memories.processing.streaming_frame_decoder import HardwareDecodeFailed

    boxes = cell_boxes(canvas, len(cells))
    slot = SharedSlot.of((cell.asset_id, cell.duration, not cell.is_photo) for cell in cells)
    timing = SlotTiming.of(slot, *joins, entrance)
    frames_total = (
        max(1, round(timing.seconds * fps)) if seconds is None else int(seconds * fps + 1e-6)
    )
    timing = replace(timing, seconds=frames_total / fps, there=there)
    first = cells[0]
    picture = work_dir / f"{first.asset_id}_shared_picture.mp4"
    try:
        _encode(
            cells,
            boxes,
            canvas,
            timing,
            fps,
            settings,
            prober,
            picture,
            software=False,
        )
    except HardwareDecodeFailed:
        logger.warning("Hardware decoding failed; putting the shared slot together in software")
        _encode(
            cells,
            boxes,
            canvas,
            timing,
            fps,
            settings,
            prober,
            picture,
            software=True,
        )
    sound = _sound_cell(cells, prober)
    path = _with_sound(picture, sound, timing, work_dir / f"{first.asset_id}_shared.mp4")
    return replace(
        first,
        path=path,
        duration=frames_total / fps,
        input_seek=0.0,
        rotation_override=None,
        is_photo=all(cell.is_photo for cell in cells),
        gain_map_hdr=any(cell.gain_map_hdr for cell in cells),
        has_music=sound is not None and sound.has_music,
        outgoing_transition=cells[-1].outgoing_transition,
        known_faces=_faces(cells),
        # The first shot's speech and margin sound are its own: the slot has one sound,
        # with no J or L cut across it.
        speech=(),
        sound_margins=None,
        cells=tuple(cells),
        slot_timing=timing,
    )


def _join_overlaps(
    cells: Sequence[AssemblyClip],
    before: AssemblyClip | None,
    after: AssemblyClip | None,
    settings: AssemblySettings,
) -> tuple[float, float]:
    """Seconds the film's joins into and out of the slot will overlap it.

    Read with the film's own join rules from the slot's facts (its first shot's) and
    its neighbours'. A slot at either end meets the opening title or the ending card
    with a fade; a card put next to it later only makes that join a fade or a dip.
    """
    from immich_memories.processing.assembly_engine import decide_transitions

    fade = settings.effective_transition_duration
    slot = replace(
        cells[0],
        outgoing_transition=cells[-1].outgoing_transition,
        duration=max(cell.duration for cell in cells),
        cells=tuple(cells),
    )
    # The kind the join rules pick, then shortened to what its two shots can give it,
    # as the assembler plays it (a long fade beside a short shot plays as a fade).
    kinds = [
        fitting_join(
            decide_transitions([first, second], settings.transition, fade)[0],
            first.duration,
            second.duration,
            fade,
        )
        if first is not None and second is not None
        else FADE
        for first, second in ((before, slot), (slot, after))
    ]
    return overlap_seconds(kinds[0], fade), overlap_seconds(kinds[1], fade)


def compose_shared_slots(
    clips: list[AssemblyClip],
    layout: ShotLayout | None,
    canvas: tuple[int, int],
    fps: int,
    settings: AssemblySettings,
    prober: FFmpegProber,
    work_dir: Path,
) -> list[AssemblyClip]:
    """The film's shots with each shared slot's neighbours made into one.

    The shots of a made slot leave ``settings.certified_content_intervals``: the
    title pass checks the film's shots, and the slot is one.

    A slot left with one shot (its partner failed to prepare or the budget let it
    go) plays it alone. A slot that cannot be put together plays its shots one
    after the other, as without the layout: one slot never costs the film.
    """
    if layout is None or not layout.slots:
        return clips
    composed: list[AssemblyClip] = []
    groups = grouped(clips, (slot.asset_ids for slot in layout.slots))
    entrance_of = {
        asset_id: entrance
        for slot, entrance in zip(layout.slots, slot_entrances(layout.slots), strict=True)
        for asset_id in slot.asset_ids
    }
    for number, group in enumerate(groups):
        if len(group) < 2:
            composed.extend(group)
            continue
        before = groups[number - 1][-1] if number else None
        after = groups[number + 1][0] if number + 1 < len(groups) else None
        joins = _join_overlaps(group, before, after, settings)
        entrance = entrance_of[group[0].asset_id]
        there = settings.soft_look is not None
        try:
            composed.append(
                render_shared_slot(
                    group,
                    canvas,
                    fps,
                    settings,
                    prober,
                    work_dir,
                    joins,
                    entrance,
                    there=there,
                )
            )
            logger.info(
                "A shared slot of %d shots comes in with %s",
                len(group),
                "its join" if there else entrance,
            )
        except _SLOT_ERRORS as exc:
            logger.warning("A shared slot plays its shots one by one: %s", exc)
            composed.extend(group)
            continue
        # A certified Live interval was checked whole on the shot itself; inside the
        # slot it plays whole in its cell, and the slot is checked as the film's shot.
        for cell in group:
            settings.certified_content_intervals.pop(cell.asset_id, None)
    shared = sum(1 for clip in composed if clip.cells)
    if shared:
        logger.info("%d shared slots show %d shots", shared, sum(len(c.cells) for c in composed))
    return composed
