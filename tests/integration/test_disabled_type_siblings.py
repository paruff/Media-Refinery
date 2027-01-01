"""#244: a file of a disabled type must not hold back the rest of its folder."""

import pytest
from sqlalchemy import select

from app.core.orchestrator import PipelineOrchestrator
from app.models.media import FileState, MediaItem, MediaType
from app.pipeline.types import strategy_for
from app.pipeline.types.music import album_pending
from tests.pipeline_helpers import (
    import_input,
    make_config,
    make_mp3,
    make_session_factory,
)

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kind,folder",
    [("audiobook", "audiobooks/A Book"), ("music", "An Artist/An Album")],
)
async def test_a_disabled_type_in_the_folder_does_not_block_planning(
    tmp_path, kind, folder
):
    cfg = make_config(tmp_path, enabled_types=frozenset({kind}))
    unit = cfg.input_dir / folder
    unit.mkdir(parents=True)
    for n in (1, 2):
        make_mp3(
            unit / f"0{n}.mp3",
            freq=300 * n,
            artist="An Artist",
            album="An Album",
            track=str(n),
        )
    booklet = unit / "booklet.pdf"
    booklet.write_bytes(b"%PDF-1.4 booklet")
    engine, factory = await make_session_factory(tmp_path)
    ids = await import_input(cfg, factory)

    await PipelineOrchestrator(factory, cfg).run_until_idle(only=set(ids))

    async with factory() as s:
        items = (await s.execute(select(MediaItem))).scalars().all()
    states = {i.source_path.rsplit("/", 1)[-1]: i.state for i in items}
    assert states.pop("booklet.pdf") == FileState.scanned  # parked, not processed
    assert FileState.planned in states.values(), states
    assert booklet.read_bytes() == b"%PDF-1.4 booklet"
    await engine.dispose()


@pytest.mark.asyncio
async def test_a_track_not_yet_retyped_as_audiobook_still_holds_the_book(tmp_path):
    # classification commits `music` before the audiobook rule runs; with music off
    # that file must still hold the folder, or the book is built without it
    cfg = make_config(tmp_path, enabled_types=frozenset({"audiobook"}))
    engine, factory = await make_session_factory(tmp_path)
    book = cfg.input_dir / "audiobooks" / "A Book"
    async with factory() as s:
        s.add(
            MediaItem(
                id="mid-classification",
                source_path=str(book / "02.mp3"),
                state=FileState.scanned,
                media_type=MediaType.music,
            )
        )
        await s.commit()
        lead = MediaItem(id="lead", source_path=str(book / "01.mp3"))
        orch = PipelineOrchestrator(factory, cfg)
        unit = strategy_for(MediaType.audiobook).unit

        assert await album_pending(orch, s, lead, unit) is True
    await engine.dispose()
