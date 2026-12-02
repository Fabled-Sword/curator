"""Sources: where an artist's posts came from (a platform and an account).

A source is the origin a post belongs to, read from the files an import brings
in. Curator does not fetch from it. The one change made here by hand is moving
a source, with the posts and pictures it brought in, to another artist.
"""

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Artist, ImageProvenance, ImageRecord, Post, Source
from .platforms import known_platform_keys

# The platforms a source or a post can name (services/platforms is the registry).
KNOWN_PLATFORMS = known_platform_keys()


class ArtistNotFoundError(LookupError):
    pass


class SourceService:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def reassign(self, source_id: int, target_artist_id: int) -> dict:
        """Move a source, and the content it brought in, to another artist. The
        library folder is named once and never changes, so no file moves: the
        source, its posts and the pictures it contributed (those still on the
        old artist) are re-attributed. An old artist left with no sources,
        pictures or posts is deleted. No-op when already on the target.
        Raises LookupError for an unknown source, ArtistNotFoundError for an
        unknown target."""
        source = (await self.session.execute(
            select(Source).where(Source.id == source_id)
        )).scalar_one_or_none()
        if source is None:
            raise LookupError(f"source id={source_id} not found")
        target = (await self.session.execute(
            select(Artist).where(Artist.id == target_artist_id)
        )).scalar_one_or_none()
        if target is None:
            raise ArtistNotFoundError(f"artist id={target_artist_id} not found")
        old_artist_id = source.artist_id
        if old_artist_id != target_artist_id:
            source.artist_id = target_artist_id
            # Post.artist_id is denormalized from the source.
            await self.session.execute(
                update(Post).where(Post.source_id == source_id)
                .values(artist_id=target_artist_id)
            )
            # Only pictures still on the old artist move, so a picture another
            # artist's source also brought in is not taken from them.
            contributed = select(ImageProvenance.image_record_id).where(
                ImageProvenance.source_id == source_id
            )
            await self.session.execute(
                update(ImageRecord)
                .where(
                    ImageRecord.artist_id == old_artist_id,
                    ImageRecord.id.in_(contributed),
                )
                .values(artist_id=target_artist_id)
            )
            await self.session.flush()
            await self._delete_if_empty(old_artist_id)
            await self.session.commit()
        return {"id": source.id, "artist_id": source.artist_id, "platform": source.platform}

    async def _delete_if_empty(self, artist_id: int) -> None:
        old = await self.session.get(Artist, artist_id)
        if old is None:
            return
        for model, column in (
            (Source, Source.artist_id), (ImageRecord, ImageRecord.artist_id),
            (Post, Post.artist_id),
        ):
            n = (await self.session.execute(
                select(func.count()).select_from(model).where(column == artist_id)
            )).scalar_one()
            if n:
                return
        await self.session.delete(old)  # ArtistVisit cascades
