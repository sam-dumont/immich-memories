"""Upload and album management API service."""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

if TYPE_CHECKING:
    from immich_memories.api.permissions import ApiKeyCapabilities
    from immich_memories.timeperiod import DateRange

from immich_memories.api.album_refs import (
    AlbumNotFoundError,
    AlbumRef,
    AmbiguousAlbumError,
    FilmScope,
    album_ref,
)
from immich_memories.api.compatibility import ResolvedApiVersion
from immich_memories.api.film_label import FilmLabel
from immich_memories.api.generated_asset_tags import GENERATED_MEMORY_TAG, generated_asset_ids
from immich_memories.api.upload_fields import (
    READ_WAIT_POLLS,
    UPLOAD_DEVICE_ID,
    UploadWaits,
    build_upload_fields,
    file_sha1,
    upload_asset_id,
    upload_media_type,
    upload_waits,
)
from immich_memories.operational_warnings import coded, render_warning

RequestFn = Callable[..., Any]
ApiVersionFn = Callable[[], Awaitable[ResolvedApiVersion]]


logger = logging.getLogger(__name__)

# How often to ask Immich whether it has read an upload (see upload_fields.READ_WAIT_POLLS).
_POLL_SECONDS = 0.5
_TAG_ATTEMPTS = 3

# The key right that lets the app write a film's description.
DESCRIBE = "asset.update"


def tag_rights_missing(allows: Callable[[str], bool]) -> list[str]:
    """The tag rights this key lacks to file a film under a tag."""
    return [permission for permission in ("tag.create", "tag.asset") if not allows(permission)]


class AlbumService:
    """Upload and album management operations against the Immich API."""

    def __init__(
        self,
        request_fn: RequestFn,
        api_version_fn: ApiVersionFn,
        key_capabilities_fn: Callable[[], Awaitable[ApiKeyCapabilities]] | None = None,
    ) -> None:
        self._request = request_fn
        self._get_api_version = api_version_fn
        self._get_key_capabilities = key_capabilities_fn

    async def upload_asset(
        self,
        file_path: Path,
        *,
        captured_at: datetime | None = None,
        shown_name: str | None = None,
    ) -> str:
        """Upload a file to Immich. Returns the asset ID.

        ``captured_at`` files the asset on the day its content happened; without
        one it lands on the day the file was written. ``shown_name`` is the file
        name Immich shows (the film's language); the local file is not renamed.
        """
        if not file_path.exists():
            raise FileNotFoundError(f"File not found: {file_path}")

        content_type = upload_media_type(file_path)
        version = await self._get_api_version()
        stat = file_path.stat()
        modified_at = datetime.fromtimestamp(stat.st_mtime, tz=UTC)
        fields = build_upload_fields(version, file_path, modified_at, captured_at, shown_name)

        checksum = file_sha1(file_path)

        with file_path.open("rb") as f:
            data = await self._request(
                "POST",
                "/assets",
                data=fields,
                files={"assetData": (shown_name or file_path.name, f, content_type)},
                # WHY: Immich answers "duplicate" instead of storing a second copy
                # of a file whose SHA-1 it already holds for this user.
                headers={"x-immich-checksum": checksum},
                timeout=600.0,  # 10 min for large video uploads on slow connections
                before_retry=lambda: self._stored_upload(checksum),
            )
        return upload_asset_id(data)

    async def _stored_upload(self, checksum: str) -> dict[str, str] | None:
        """The asset a failed attempt stored anyway, so a retry does not store it twice.

        A 5xx or a timeout can arrive after Immich has written the asset. The
        library is asked for the file's checksum first; only a file it does not
        hold (or holds only in the trash) is sent again.
        """
        try:
            data = await self._request(
                "POST",
                "/assets/bulk-upload-check",
                json={"assets": [{"id": "upload", "checksum": checksum}]},
            )
        except Exception:  # WHY: an unanswered check still leaves the checksum header
            logger.debug("Upload check failed; retrying the upload", exc_info=True)
            return None
        results = data.get("results") if isinstance(data, dict) else None
        found = results[0] if isinstance(results, list) and results else {}
        asset_id = found.get("assetId") if isinstance(found, dict) else None
        if not isinstance(asset_id, str) or found.get("isTrashed"):
            return None
        logger.info("An earlier upload attempt already stored this film as %s", asset_id)
        return {"id": asset_id, "status": "duplicate"}

    async def create_album(self, name: str, description: str | None = None) -> str:
        """Create an album in Immich. Returns the album ID.

        A timeout or 5xx can arrive after Immich stored the album; a retry that sent the
        request again made a second one, and every later lookup by name then refused the
        name as ambiguous (#2354). So each retry first looks for the album by name.
        """
        body: dict = {"albumName": name}
        if description:
            body["description"] = description
        data = await self._request(
            "POST", "/albums", json=body, before_retry=lambda: self._stored_album(name)
        )
        return data["id"]

    async def _stored_album(self, name: str) -> dict[str, str] | None:
        try:
            # One look, not a read's own 45 s of backoff inside the write's.
            albums = await self._request("GET", "/albums", retry=False)
        except Exception:  # WHY: an unanswered lookup only means the create is sent again
            logger.debug("Album lookup failed; retrying the create", exc_info=True)
            return None
        found = next(
            (
                album
                for album in (albums if isinstance(albums, list) else [])
                if isinstance(album, dict) and album.get("albumName") == name
            ),
            None,
        )
        return {"id": found["id"]} if found and found.get("id") else None

    async def add_assets_to_album(self, album_id: str, asset_ids: list[str]) -> list[dict]:
        """Add assets to an album; Immich's answer per id (`success`, else an `error` such as
        `duplicate` for one already there), or an empty list when it gives none."""
        data = await self._request("PUT", f"/albums/{album_id}/assets", json={"ids": asset_ids})
        return [row for row in data if isinstance(row, dict)] if isinstance(data, list) else []

    async def get_albums(self) -> list[dict]:
        return await self._request("GET", "/albums")

    async def albums_containing(self, asset_id: str) -> list[AlbumRef]:
        """Every album holding one asset."""
        data = await self._request("GET", "/albums", params={"assetId": asset_id})
        albums = data if isinstance(data, list) else []
        return [album_ref(a) for a in albums if isinstance(a, dict) and a.get("id")]

    async def album_holding_most(self, asset_ids: Sequence[str], *, scope: FilmScope) -> str | None:
        """The name of the album this cut mostly sits in, if one was made for it.

        Answers "what did this family day get called" for a title, from a name
        somebody typed rather than anything invented. Only albums curated for a
        film of this ``scope`` take part (see `FilmScope.is_curated_for`): a
        picture that only the phone's catch-all holds is filed nowhere. The bar
        comes from the cut's own composition: the leading album has to hold more
        of the cut than the pictures no such album claims. A day filed across
        two albums still learns the bigger one's name; two pictures out of ten
        learn nothing. Between albums holding as much of the cut as each other,
        the smaller album wins.

        One request per picture of the cut, once per film.
        """
        cut = list(dict.fromkeys(asset_ids))
        held: Counter[str] = Counter()
        refs: dict[str, AlbumRef] = {}
        unfiled = 0
        for asset_id in cut:
            albums = [ref for ref in await self._albums_of(asset_id) if scope.is_curated_for(ref)]
            unfiled += not albums
            for ref in albums:
                held[ref.id] += 1
                refs[ref.id] = ref
        if not held:
            logger.info("No album made for this film holds any of the cut's %d pictures", len(cut))
            return None
        leader = max(held, key=lambda album: (held[album], -refs[album].asset_count))
        logger.info(
            "Leading album holds %d of the cut's %d pictures, %d of which sit in no album "
            "made for this film",
            held[leader],
            len(cut),
            unfiled,
        )
        return refs[leader].name if held[leader] > unfiled else None

    async def _albums_of(self, asset_id: str) -> list[AlbumRef]:
        try:
            return await self.albums_containing(asset_id)
        except Exception:  # WHY: one deleted asset must not cost the whole answer
            logger.debug("Album lookup failed for %s", asset_id, exc_info=True)
            return []

    async def list_albums(self) -> list[AlbumRef]:
        """Albums that could make a memory, largest first.

        Empty albums are dropped: they cannot produce anything, so offering them
        in a picker only invites a dead end.
        """
        albums = await self.get_albums()
        refs = [album_ref(a) for a in albums if (a.get("assetCount") or 0) > 0]
        refs.sort(key=lambda ref: ref.asset_count, reverse=True)
        return refs

    async def resolve_album(self, name_or_id: str) -> AlbumRef:
        """Resolve an album reference to its ID, name and asset count.

        Matches an album ID first, then an exact name, then a case-insensitive
        name, so users can pass what they see in Immich.

        Raises:
            AmbiguousAlbumError: the name matches several albums.
            AlbumNotFoundError: nothing matches.
        """
        albums = await self.get_albums()

        by_id = {a.get("id"): a for a in albums}
        if name_or_id in by_id:
            return album_ref(by_id[name_or_id])

        exact = [a for a in albums if a.get("albumName") == name_or_id]
        folded = name_or_id.casefold()
        matches = exact or [a for a in albums if (a.get("albumName") or "").casefold() == folded]

        if len(matches) == 1:
            return album_ref(matches[0])
        if matches:
            raise AmbiguousAlbumError(
                f"{len(matches)} albums are named {name_or_id!r}. Pass the ID instead:\n"
                + "\n".join(
                    f"  {a['id']}  ({a.get('assetCount') or 0} assets)"
                    for a in sorted(matches, key=lambda a: -(a.get("assetCount") or 0))
                )
            )

        known = ", ".join(sorted({n for a in albums if (n := a.get("albumName"))})) or "none"
        raise AlbumNotFoundError(
            f"No Immich album named or with ID {name_or_id!r}. Albums: {known}"
        )

    async def find_album_by_name(self, name: str) -> str | None:
        """Returns album ID if found, None otherwise."""
        albums = await self.get_albums()
        for album in albums:
            if album.get("albumName") == name:
                return album["id"]
        return None

    async def list_album_assets(self, album_id: str) -> list[dict]:
        """Every asset in an album, via search: /albums/{id} omits them on Immich 3.x.

        Search answers at most 1000 per page, so the pages are followed until
        Immich stops naming a next one.
        """
        assets: list[dict] = []
        page: int | None = 1
        while page:
            data = await self._request(
                "POST",
                "/search/metadata",
                json={"albumIds": [album_id], "size": 1000, "page": page},
            )
            found = (data or {}).get("assets", {})
            assets.extend(found.get("items", []))
            page = int(found["nextPage"]) if found.get("nextPage") else None
        return assets

    async def tag_as_generated(self, asset_id: str) -> None:
        """File one asset under this app's provenance tag, creating the tag if needed.

        The tag is how a later run knows the film is ours on any API version: it
        refuses it as source footage and may replace it with a re-render.
        """
        tags = await self._request("PUT", "/tags", json={"tags": [GENERATED_MEMORY_TAG]})
        tag_id = next(
            tag["id"]
            for tag in tags
            if isinstance(tag, dict) and tag.get("value") == GENERATED_MEMORY_TAG
        )
        await self._request("PUT", f"/tags/{tag_id}/assets", json={"ids": [asset_id]})

    async def tag_as_generated_once_read(
        self, asset_id: str, *, waits: UploadWaits = UploadWaits()
    ) -> bool:
        """Tag a fresh upload as this app's own once Immich has finished reading it.

        Tagging sooner loses the tag to Immich's own metadata job, and an untagged
        v3 film is never recognised as ours: it is kept beside its re-render and can
        come back as source footage. Waits for the read (a minute by default; `upload_waits`
        sizes it for a film), then tags, waits for Immich to finish reading the film again and
        reads the tag back, re-applying it if it did not stick. A tag written before the read
        is not verified.
        """
        if not await self._read_by_immich(asset_id, waits.read_polls):
            logger.warning("Immich had not read the uploaded film yet; tagging it anyway")
            await self.tag_as_generated(asset_id)
            return False
        for _ in range(_TAG_ATTEMPTS):
            await self.tag_as_generated(asset_id)
            await self.settled(asset_id, waits.quiet_polls)
            if await self._carries_generated_tag(asset_id):
                return True
        logger.warning("The provenance tag did not stay on the uploaded film")
        return False

    async def apply_label_once_read(
        self,
        asset_id: str,
        label: FilmLabel,
        *,
        description: bool = True,
        tags: bool = True,
        waits: UploadWaits = UploadWaits(),
        already_read: bool = False,
    ) -> list[str]:
        """Give a fresh upload its description and tags once Immich has read it (#2505).

        The same timing as the provenance tag, for the same reason: Immich's metadata job
        overwrites both. Reads them back and applies them again if they did not stick;
        returns what still did not stay, as "description" and "tags". Written before
        Immich's read, both are returned as not kept: the read can still take them back.
        `already_read` is for a film Immich read long ago (a re-label, #2627): there is no first
        read to wait for, so nothing is held back as unverified.
        """
        wanted = {
            "description": description and bool(label.description),
            "tags": tags and bool(label.tags),
        }
        if not any(wanted.values()):
            return []
        read = already_read or await self._read_by_immich(asset_id, waits.read_polls)
        if not read:
            logger.warning("Immich had not read the uploaded film yet; describing it anyway")
        missing = [name for name, needed in wanted.items() if needed]
        for _ in range(_TAG_ATTEMPTS):
            await self._write_label(asset_id, label, wanted, waits.quiet_polls)
            missing = await self._label_not_kept(asset_id, label, wanted)
            if not read:
                return [name for name, needed in wanted.items() if needed]
            if not missing:
                return []
        return missing

    async def _write_label(
        self, asset_id: str, label: FilmLabel, wanted: dict[str, bool], quiet_polls: int
    ) -> None:
        # One write at a time, each left to settle: Immich rewrites the film's sidecar per
        # write, and two rewrites that overlap lose one of them.
        if wanted["tags"]:
            await self._put_tags(asset_id, label.tags)
            await self.settled(asset_id, quiet_polls)
        if wanted["description"]:
            # PATCH from 3.0 on (the documented method from 4.0; PUT goes in 5), PUT on 2.x.
            method = "PUT" if await self._get_api_version() is ResolvedApiVersion.V2 else "PATCH"
            await self._request(
                method, f"/assets/{asset_id}", json={"description": label.description}
            )
            await self.settled(asset_id, quiet_polls)

    async def _put_tags(self, asset_id: str, values: Sequence[str]) -> None:
        tags = await self._request("PUT", "/tags", json={"tags": list(values)})
        ids = [tag["id"] for tag in tags if isinstance(tag, dict) and tag.get("value") in values]
        if ids:
            # Every tag in one write: one per tag made Immich rewrite the sidecar per tag, and
            # the rewrites collided (#2505 on a real server: the story tag was lost).
            await self._request("PUT", "/tags/assets", json={"tagIds": ids, "assetIds": [asset_id]})

    async def settled(self, asset_id: str, quiet_polls: int) -> None:
        """Wait until Immich has stopped rewriting the asset: `quiet_polls` reads unchanged,
        within a minute or three quiet windows, whichever is longer.

        A check made sooner passes, then the read-back that lands after it takes back what
        was just written.
        """
        last, unchanged = None, 0
        for _ in range(max(READ_WAIT_POLLS, 3 * quiet_polls)):
            stamp = (await self._request("GET", f"/assets/{asset_id}") or {}).get("updatedAt")
            unchanged = unchanged + 1 if stamp == last else 0
            if unchanged >= quiet_polls:
                return
            last = stamp
            await asyncio.sleep(_POLL_SECONDS)

    async def _label_not_kept(
        self, asset_id: str, label: FilmLabel, wanted: dict[str, bool]
    ) -> list[str]:
        asset = await self._request("GET", f"/assets/{asset_id}") or {}
        missing = []
        if wanted["description"]:
            kept = str((asset.get("exifInfo") or {}).get("description") or "").strip()
            if kept != label.description:
                missing.append("description")
        if wanted["tags"]:
            carried = {t.get("value") for t in asset.get("tags") or () if isinstance(t, dict)}
            if not set(label.tags) <= carried:
                missing.append("tags")
        return missing

    async def _read_by_immich(self, asset_id: str, polls: int = READ_WAIT_POLLS) -> bool:
        for _ in range(polls):
            asset = await self._request("GET", f"/assets/{asset_id}") or {}
            if (asset.get("exifInfo") or {}).get("modifyDate"):
                return True
            await asyncio.sleep(_POLL_SECONDS)
        return False

    async def _carries_generated_tag(self, asset_id: str) -> bool:
        asset = await self._request("GET", f"/assets/{asset_id}") or {}
        return any(
            isinstance(tag, dict) and tag.get("value") == GENERATED_MEMORY_TAG
            for tag in asset.get("tags") or ()
        )

    async def generated_asset_ids(
        self, within: Sequence[DateRange] | None = None
    ) -> frozenset[str]:
        """The assets under this app's provenance tag; ``within`` may bound the search to
        those windows (see `generated_asset_tags.generated_asset_ids`)."""
        if self._get_key_capabilities is None:
            return await generated_asset_ids(self._request, within=within)
        capabilities = await self._get_key_capabilities()
        return await generated_asset_ids(
            self._request,
            can_read_tags=capabilities.allows("tag.read"),
            within=within,
        )

    async def trash_assets(self, asset_ids: list[str]) -> None:
        """Move assets to Immich's trash. Recoverable; never a hard delete."""
        await self._request("DELETE", "/assets", json={"ids": asset_ids, "force": False})

    async def upload_memory(
        self,
        video_path: Path,
        album_name: str | None = None,
        *,
        captured_at: datetime | None = None,
        label: FilmLabel | None = None,
    ) -> dict[str, Any]:
        """Upload a generated memory video, optionally adding it to an album.

        Reuses existing album if one with the same name exists. A `label` gives the film
        its description and tags once Immich has read it.
        """
        capabilities = await self._get_key_capabilities() if self._get_key_capabilities else None
        missing = list(capabilities.missing_upload) if capabilities else []
        # Told to the user, but no reason to keep an old render: the film itself arrived.
        label_missing = (
            [DESCRIBE]
            if label and label.description and capabilities and not capabilities.allows(DESCRIBE)
            else []
        )
        if capabilities is not None and not capabilities.allows("asset.upload"):
            return {
                "asset_id": None,
                "album_id": None,
                "delivery_complete": False,
                "missing_permissions": missing + label_missing,
                "warnings": [coded("not_uploaded", permissions=", ".join(missing + label_missing))],
            }
        shown_name = label.file_name if label else None
        asset_id = await self.upload_asset(
            video_path, captured_at=captured_at, shown_name=shown_name
        )
        waits = upload_waits(video_path.stat().st_size)
        warnings: list[str] = []
        if missing:
            warnings.append(coded("delivery_incomplete", permissions=", ".join(missing)))
        allows = capabilities.allows if capabilities else lambda _permission: True
        # A key that cannot label is reported, never an incomplete delivery: keys made
        # before films had labels lack `asset.update`, and treating that as incomplete
        # would keep every earlier render beside the new one. A label the key may write
        # but that did not stay leaves the delivery pending, so the retry writes it again.
        label_notes: list[str] = []
        await self._mark_delivery(asset_id, label, allows, (label_notes, warnings), waits)
        album_id = await self._album_delivery(asset_id, album_name, allows, warnings)
        complete = not warnings
        warnings.extend(label_notes)
        warnings.extend(
            await self._retire_previous_renders(
                asset_id, album_id, video_path.name, shown_name, allows, complete=complete
            )
        )
        for warning in warnings:
            logger.warning("%s", render_warning(warning))
        return {
            "asset_id": asset_id,
            "album_id": album_id,
            "delivery_complete": complete,
            "missing_permissions": missing + label_missing,
            "warnings": warnings,
        }

    async def _retire_previous_renders(
        self,
        asset_id: str,
        album_id: str | None,
        filename: str,
        shown_name: str | None,
        allows: Callable[[str], bool],
        *,
        complete: bool,
    ) -> list[str]:
        """Retire the earlier renders this film replaces: the note naming the ones moved to the
        trash, so the owner knows what to restore, or the warning when they stay."""
        if not allows("asset.delete"):
            return [coded("previous_kept_key", permission="asset.delete")]
        if not complete:
            return [coded("previous_kept_incomplete")]
        try:
            trashed = await supersede_previous_renders(
                self,
                album_id=album_id,
                filename=filename,
                keep_asset_id=asset_id,
                shown_name=shown_name,
            )
        except (OSError, RuntimeError, ValueError, KeyError) as exc:
            return [coded("previous_kept_error", detail=exc)]
        if not trashed:
            return []
        return [coded("previous_replaced", names=", ".join(r.file_name for r in trashed))]

    async def _mark_delivery(
        self,
        asset_id: str,
        label: FilmLabel | None,
        allows: Callable[[str], bool],
        reports: tuple[list[str], list[str]],
        waits: UploadWaits,
    ) -> None:
        """File the film under the provenance tag and give it its label.

        The provenance tag rides in the label's own tag write when there is one: every
        write makes Immich rewrite the film's sidecar, and each is waited out on its own
        (#2711). Otherwise it goes on alone.
        """
        carried = bool(label and label.tags) and not tag_rights_missing(allows)
        if not carried:
            await self._tag_delivery(asset_id, allows, reports[1], waits)
        if label and (label.description or label.tags):
            await self._label_delivery(asset_id, label, allows, reports, waits, provenance=carried)

    async def _tag_delivery(
        self,
        asset_id: str,
        allows: Callable[[str], bool],
        warnings: list[str],
        waits: UploadWaits,
    ) -> None:
        if tag_missing := tag_rights_missing(allows):
            warnings.append(coded("no_provenance_key", permissions=", ".join(tag_missing)))
            return
        try:
            if not await self.tag_as_generated_once_read(asset_id, waits=waits):
                warnings.append(coded("provenance_unverified"))
        except Exception as exc:
            warnings.append(coded("provenance_error", detail=exc))

    async def _label_delivery(
        self,
        asset_id: str,
        label: FilmLabel,
        allows: Callable[[str], bool],
        reports: tuple[list[str], list[str]],
        waits: UploadWaits,
        *,
        provenance: bool = False,
    ) -> None:
        """Label the film; `reports` are (notes, warnings): a key that cannot label is a
        note, a label that did not stay is a warning that leaves the delivery pending.
        `provenance` writes the provenance tag with the label's tags, in the same write."""
        notes, warnings = reports
        tag_missing = tag_rights_missing(allows)
        if label.tags and tag_missing:
            notes.append(coded("no_story_tags_key", permissions=", ".join(tag_missing)))
        if label.description and not allows(DESCRIBE):
            notes.append(coded("no_description_key", permission=DESCRIBE))
        written = replace(label, tags=(GENERATED_MEMORY_TAG, *label.tags)) if provenance else label
        try:
            not_kept = await self.apply_label_once_read(
                asset_id,
                written,
                description=allows(DESCRIBE),
                tags=not tag_missing,
                waits=waits,
            )
        except Exception as exc:
            if provenance:
                warnings.append(coded("provenance_error", detail=exc))
            warnings.append(coded("label_unverified_error", detail=exc))
            return
        if provenance and "tags" in not_kept:
            warnings.append(coded("provenance_unverified"))
        warnings.extend(coded(f"{name}_not_kept") for name in not_kept)

    async def _album_delivery(
        self,
        asset_id: str,
        album_name: str | None,
        allows: Callable[[str], bool],
        warnings: list[str],
    ) -> str | None:
        if not album_name:
            return None
        album_id = None
        try:
            album_id = await self.find_album_by_name(album_name)
            if album_id is None:
                if not allows("album.create"):
                    warnings.append(coded("album_not_created_key", permission="album.create"))
                    return None
                album_id = await self.create_album(album_name)
            if allows("albumAsset.create"):
                await self.add_assets_to_album(album_id, [asset_id])
            else:
                warnings.append(coded("album_not_added_key", permission="albumAsset.create"))
        except Exception as exc:
            warnings.append(coded("album_not_added_error", detail=exc))
        return album_id


def _is_our_upload(asset: dict) -> bool:
    """Whether this app uploaded the asset, by the identity it stamps at upload."""
    return asset.get("deviceId") == UPLOAD_DEVICE_ID and str(
        asset.get("deviceAssetId", "")
    ).startswith(f"{UPLOAD_DEVICE_ID}-")


async def _tagged_ids(client) -> frozenset[str]:
    try:
        return await client.generated_asset_ids()
    except Exception as exc:  # WHY: unreadable tags only keep an old render
        logger.warning("Could not read the provenance tag; earlier renders kept: %s", exc)
        return frozenset()


class TrashedRender(NamedTuple):
    """An earlier render moved to Immich's trash: its asset id and the file name it shows."""

    asset_id: str
    file_name: str


async def supersede_previous_renders(
    client,
    *,
    album_id: str | None,
    filename: str,
    keep_asset_id: str,
    shown_name: str | None = None,
) -> list[TrashedRender]:
    """Trash earlier uploads of the same recipe, keeping the one just uploaded.

    The filename carries a hash of the recipe -- the memory type, range, duration
    and the exact clips in order -- so an identical name means an identical edit
    and the older copy is superseded rather than kept beside it. Without this, a
    library accumulates one indistinguishable file per run; eight of them is what
    prompted this.

    Deliberately narrow. Only assets inside the album we just uploaded to, with
    exactly this filename, never the asset we just created, and only ones
    carrying this app's own upload identity. A matching name is not proof of
    authorship -- a custom `output.filename` can name a video the user shot
    themselves, and trashing that is not ours to do. Ours means the v2 device
    identity or the provenance tag; v3 keeps no device identity, so there the
    tag alone decides, and a v3 render uploaded before tagging is kept. Immich's
    trash is recoverable, so this is reversible by the user.

    A film uploaded under its shown name (`shown_name`) or under its disk name, as
    earlier releases sent it, is the same recipe. Each render moved to the trash is logged
    with its id and file name, and returned, so the run can say what to restore.
    """
    if not album_id:
        return []

    assets = await client.list_album_assets(album_id)
    names = {filename, shown_name} - {None}
    same_recipe = [
        asset
        for asset in assets
        if asset.get("originalFileName") in names and asset.get("id") != keep_asset_id
    ]
    tagged = (
        await _tagged_ids(client)
        if any(not _is_our_upload(asset) for asset in same_recipe)
        else frozenset()
    )
    superseded = [
        TrashedRender(asset["id"], str(asset.get("originalFileName")))
        for asset in same_recipe
        if _is_our_upload(asset) or asset["id"] in tagged
    ]
    if superseded:
        await client.trash_assets([render.asset_id for render in superseded])
    for render in superseded:
        logger.info(
            "Moved an earlier render of this film to the Immich trash: asset=%s, file=%s",
            render.asset_id,
            render.file_name,
        )
    return superseded
