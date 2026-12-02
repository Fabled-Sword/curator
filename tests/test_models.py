"""Smoke test — every model imports cleanly and shares the same metadata."""

from backend.app.models import Base, ImageRecord


def test_all_models_use_shared_metadata():
    expected_tables = {
        "artist",
        "source",
        "post",
        "image_record",
        "image_provenance",
        "tag",
        "image_tag",
    }
    assert expected_tables.issubset(Base.metadata.tables.keys())


def test_image_record_has_primary_post():
    assert "primary_post_id" in {c.name for c in ImageRecord.__table__.columns}
