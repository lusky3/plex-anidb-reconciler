import os
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import brotli
import pytest

from plex_anidb_reconciler.mylist import MyListIndex, SnapshotError, load_mylist

FIXTURE = Path(__file__).parent / "fixtures" / "mylist_sample.json.br"
EST = timezone(timedelta(hours=-5))


def test_parses_offsets_to_aware_datetimes():
    entries = load_mylist(FIXTURE)
    assert len(entries) == 5
    first = entries[0]
    assert first.viewed_at == datetime(2023, 3, 1, 21, 0, tzinfo=EST)
    assert first.viewed_at.utcoffset() == timedelta(hours=-5)
    assert (first.fid, first.eid, first.aid, first.state, first.is_viewed) == (999, 50, 10, "Deleted", True)
    assert entries[1].viewed_at is None and entries[1].is_viewed is False
    assert entries[2].fid is None  # FileID 0 -> None


def test_episode_watched_via_other_release():
    index = MyListIndex(load_mylist(FIXTURE))
    assert index.episode_watched_at(50) == [datetime(2023, 3, 1, 21, 0, tzinfo=EST)]
    assert index.fid_watched(12345) is False
    assert index.fid_watched(999) is True
    assert index.fid_watched(None) is False
    assert index.fid_watched(0) is False


def test_generic_entry_counts_for_episode():
    index = MyListIndex(load_mylist(FIXTURE))
    assert 51 in index.watched_eids()
    assert 52 not in index.watched_eids()


def test_null_episode_ignored():
    index = MyListIndex(load_mylist(FIXTURE))
    assert index.fid_watched(888) is True
    assert index.watched_eids() == {50, 51}
    assert index.episode_watched_at(52) == []


def test_max_watch():
    index = MyListIndex(load_mylist(FIXTURE))
    assert index.max_watch([50, 51]) == datetime(2023, 3, 2, 9, 0, tzinfo=EST)
    assert index.max_watch([52, 999]) is None


def test_invalid_json_raises_snapshot_error(tmp_path):
    p = tmp_path / "mylist.json.br"
    p.write_bytes(brotli.compress(b"{not valid json"))
    with pytest.raises(SnapshotError) as exc:
        load_mylist(p)
    assert str(p) in str(exc.value)


def test_corrupt_brotli_raises_snapshot_error(tmp_path):
    p = tmp_path / "mylist.json.br"
    p.write_bytes(b"not-valid-brotli-stream")
    with pytest.raises(SnapshotError, match="cannot decompress"):
        load_mylist(p)


def test_missing_file_raises_snapshot_error(tmp_path):
    with pytest.raises(SnapshotError, match="nope.json.br"):
        load_mylist(tmp_path / "nope.json.br")


@pytest.mark.parametrize("payload", ["[]", '{"a": 1}', '{"Entries": "not-a-list"}'])
def test_invalid_top_level_raises_snapshot_error(tmp_path, payload):
    p = tmp_path / "m.json"
    p.write_text(payload)
    with pytest.raises(SnapshotError, match="Entries"):
        load_mylist(p)


def test_naive_timestamp_raises_snapshot_error(tmp_path):
    p = write_entries(
        tmp_path,
        [
            {
                "AnimeID": 1,
                "EpisodeID": 2,
                "FileID": 3,
                "IsViewed": True,
                "ViewedAt": "2023-03-01T21:00:00",
                "State": "Deleted",
            }
        ],
    )
    with pytest.raises(SnapshotError, match="m.json.br"):
        load_mylist(p)


def test_snapshot_age(tmp_path):
    from plex_anidb_reconciler.mylist import snapshot_age

    p = tmp_path / "m.json"
    p.write_text("[]")
    mtime = datetime(2024, 1, 1, 0, 0, tzinfo=UTC)
    os.utime(p, (mtime.timestamp(), mtime.timestamp()))
    assert snapshot_age(p, mtime + timedelta(hours=5)) == timedelta(hours=5)


def test_non_utf8_raises_snapshot_error(tmp_path):
    p = tmp_path / "bad.json"
    p.write_bytes(b"\xff\xfe[\x80")
    with pytest.raises(SnapshotError, match="bad.json"):
        load_mylist(p)


def test_has_fid_counts_unwatched_entries():
    from plex_anidb_reconciler.models import MyListEntry

    ml = MyListIndex(
        [
            MyListEntry(fid=5, eid=1, aid=1, viewed_at=None, state="HDD"),
            MyListEntry(fid=6, eid=2, aid=1, viewed_at=datetime(2023, 1, 1, tzinfo=UTC), state="HDD", is_viewed=True),
        ]
    )
    assert ml.has_fid(5) and ml.has_fid(6)
    assert not ml.fid_watched(5) and ml.fid_watched(6)
    assert not ml.has_fid(7) and not ml.has_fid(None) and not ml.has_fid(0)


def test_eids_for_fid_collects_non_null_eids():
    from plex_anidb_reconciler.models import MyListEntry

    ml = MyListIndex(
        [
            MyListEntry(fid=5, eid=1, aid=1, viewed_at=None, state="HDD"),
            MyListEntry(fid=5, eid=2, aid=1, viewed_at=None, state="HDD"),
            MyListEntry(fid=5, eid=None, aid=1, viewed_at=None, state="HDD"),
            MyListEntry(fid=6, eid=None, aid=1, viewed_at=None, state="HDD"),
        ]
    )
    assert ml.eids_for_fid(5) == frozenset({1, 2})
    assert ml.eids_for_fid(6) == frozenset()
    assert ml.eids_for_fid(7) == frozenset()
    assert ml.eids_for_fid(None) == frozenset()


# --- snapshot_age hardening ---


def test_snapshot_age_missing_file_raises_snapshot_error(tmp_path):
    from plex_anidb_reconciler.mylist import snapshot_age

    with pytest.raises(SnapshotError, match="gone.json"):
        snapshot_age(tmp_path / "gone.json", datetime(2024, 1, 1, tzinfo=UTC))


def test_snapshot_age_future_mtime_is_negative(tmp_path):
    from plex_anidb_reconciler.mylist import snapshot_age

    p = tmp_path / "m.json"
    p.write_text("[]")
    mtime = datetime(2024, 1, 1, 12, tzinfo=UTC)
    os.utime(p, (mtime.timestamp(), mtime.timestamp()))
    assert snapshot_age(p, mtime - timedelta(hours=3)) == timedelta(hours=3).__neg__()


def test_snapshot_is_fresh_rejects_far_future_but_allows_small_skew():
    from plex_anidb_reconciler.mylist import snapshot_is_fresh

    max_age = timedelta(hours=26)
    assert snapshot_is_fresh(timedelta(hours=1), max_age)
    assert snapshot_is_fresh(timedelta(minutes=-4), max_age)  # small clock skew
    assert not snapshot_is_fresh(timedelta(minutes=-6), max_age)
    assert not snapshot_is_fresh(timedelta(hours=27), max_age)


# --- entry types: the whole snapshot is rejected on any malformed entry (fail closed) ---


def write_entries(tmp_path, entries):
    import json

    p = tmp_path / "m.json.br"
    payload = {"LastFetchedAt": "2024-01-01T00:00:00Z", "Entries": entries}
    p.write_bytes(brotli.compress(json.dumps(payload).encode("utf-8")))
    return p


def good(**over):
    return {"AnimeID": 1, "EpisodeID": 2, "FileID": 3, "IsViewed": False, "ViewedAt": None, "State": "HDD", **over}


def test_numeric_strings_are_coerced_to_int(tmp_path):
    (e,) = load_mylist(write_entries(tmp_path, [good(AnimeID="1", EpisodeID="2", FileID="3", State="Deleted")]))
    assert (e.aid, e.eid, e.fid, e.state) == (1, 2, 3, "Deleted")
    assert MyListIndex([e]).fid_watched(3) is False and MyListIndex([e]).has_fid(3)


def test_is_viewed_without_viewed_at_marks_watched(tmp_path):
    entries = load_mylist(
        write_entries(
            tmp_path,
            [
                good(FileID=10, EpisodeID=20, IsViewed=True, ViewedAt=None),
                good(FileID=11, EpisodeID=21, IsViewed=True, ViewedAt=""),
                good(FileID=12, EpisodeID=22, IsViewed=True, ViewedAt="2023-03-01T21:00:00Z"),
            ],
        )
    )
    index = MyListIndex(entries)
    assert index.fid_watched(10) and index.fid_watched(11) and index.fid_watched(12)
    assert index.watched_eids() == {20, 21, 22}
    assert index.max_watch([20, 21]) is None
    assert index.max_watch([20, 22]) is None  # mixed dated + undated: latest date is unknown


def test_missing_is_viewed_falls_back_to_viewed_at(tmp_path):
    e_unwatched = good(FileID=10, ViewedAt=None)
    e_watched = good(FileID=11, ViewedAt="2023-03-01T21:00:00Z")
    del e_unwatched["IsViewed"]
    del e_watched["IsViewed"]
    unwatched, watched = load_mylist(write_entries(tmp_path, [e_unwatched, e_watched]))
    assert unwatched.is_viewed is False and watched.is_viewed is True


@pytest.mark.parametrize(
    "bad",
    [
        "not-an-object",
        ["list"],
        good(FileID="abc"),
        good(EpisodeID=1.5),
        good(AnimeID={"x": 1}),
        good(FileID=True),
        good(ViewedAt="yesterday"),
        good(ViewedAt=12345),
        good(State=1),
        good(IsViewed="yes"),
    ],
    ids=[
        "string",
        "list",
        "fid_str",
        "eid_float",
        "aid_obj",
        "fid_bool",
        "viewed_text",
        "viewed_int",
        "state_int",
        "is_viewed_str",
    ],
)
def test_malformed_entry_rejects_snapshot_with_count(tmp_path, bad):
    p = write_entries(tmp_path, [good(), bad, good(FileID=4)])
    with pytest.raises(SnapshotError) as exc:
        load_mylist(p)
    assert "m.json.br" in str(exc.value)
    assert "1 malformed" in str(exc.value)


@pytest.mark.parametrize("drop", [True, False])
def test_null_or_missing_state_defaults_to_unknown(tmp_path, drop):
    entry = good()
    if drop:
        del entry["State"]
    else:
        entry["State"] = None
    (e,) = load_mylist(write_entries(tmp_path, [entry]))
    assert e.state == "Unknown" and e.fid == 3 and e.eid == 2


def test_file_state_reports_state_latest_viewdate_and_aid():
    from plex_anidb_reconciler.models import MyListEntry

    t1 = datetime(2024, 1, 1, tzinfo=UTC)
    t2 = datetime(2024, 2, 1, tzinfo=UTC)
    index = MyListIndex(
        [
            MyListEntry(fid=7, eid=1, aid=42, viewed_at=t1, state="Remote", is_viewed=True),
            MyListEntry(fid=7, eid=2, aid=42, viewed_at=t2, state="Remote", is_viewed=True),
            MyListEntry(fid=8, eid=3, aid=43, viewed_at=None, state="HDD"),
        ]
    )
    assert index.file_state(7) == ("Remote", t2, 42)
    assert index.file_state(8) == ("HDD", None, 43)
    assert index.file_state(9) is None
    assert index.file_state(None) is None
