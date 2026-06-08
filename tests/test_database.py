from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo

from app.database import PropertyRepository
from app.models import PropertyListing


def make_listing(article_id: str) -> PropertyListing:
    return PropertyListing(
        article_id=article_id,
        complex_id="121966",
        complex_name="테스트단지",
        trade_type_code="A1",
        trade_type_name="매매",
        price="10억",
        description="기존 설명",
        realtor_name="테스트 중개사",
        realtor_phone="010-1234-5678",
        source_url=f"https://new.land.naver.com/?articleNo={article_id}",
        image_urls=["https://example.com/1.jpg", "https://example.com/2.jpg"],
    )


def test_repository_filters_and_saves_new_listings(tmp_path: Path) -> None:
    repository = PropertyRepository(tmp_path / "tracker.db")
    repository.initialize()
    first = make_listing("100")
    second = make_listing("200")

    assert repository.is_initialized() is False
    repository.mark_initialized()
    assert repository.is_initialized() is True
    repository.set_metadata("search_fingerprint", "abc")
    assert repository.get_metadata("search_fingerprint") == "abc"
    assert repository.filter_new([first, second]) == [first, second]
    assert repository.save(first, notified=False) is True
    assert repository.save(first, notified=False) is False
    assert repository.filter_new([first, second]) == [second]
    assert repository.count() == 1

    stored = repository.list_all()
    assert len(stored) == 1
    assert stored[0].article_id == "100"
    assert stored[0].image_urls == first.image_urls
    assert stored[0].realtor_phone == "010-1234-5678"
    assert stored[0].raw == {}


def test_repository_list_all_can_include_raw_data(tmp_path: Path) -> None:
    repository = PropertyRepository(tmp_path / "tracker.db")
    repository.initialize()
    listing = make_listing("300").model_copy(update={"raw": {"source": "naver"}})
    repository.save(listing, notified=True)

    stored = repository.list_all(include_raw=True)

    assert stored[0].raw == {"source": "naver"}
    assert stored[0].notified_at is not None


def test_repository_updates_existing_listing_details(tmp_path: Path) -> None:
    repository = PropertyRepository(tmp_path / "tracker.db")
    repository.initialize()
    repository.save(make_listing("400"), notified=False)
    updated = make_listing("400").model_copy(
        update={
            "description": "새 상세 설명",
            "realtor_phone": "010-9999-8888",
            "raw": {"detail": True},
        }
    )

    assert repository.update_existing([updated]) == 1

    stored = repository.list_all(include_raw=True)[0]
    assert stored.description == "새 상세 설명"
    assert stored.realtor_phone == "010-9999-8888"
    assert stored.raw == {"detail": True}


def test_repository_persists_commute_result(tmp_path: Path) -> None:
    repository = PropertyRepository(tmp_path / "tracker.db")
    repository.initialize()
    checked_at = datetime.now(ZoneInfo("Asia/Seoul"))
    listing = make_listing("500").model_copy(
        update={
            "commute_minutes": 24,
            "commute_distance_meters": 5300,
            "commute_checked_at": checked_at,
        }
    )

    repository.save(listing, notified=False)
    stored = repository.list_all()[0]

    assert stored.commute_minutes == 24
    assert stored.commute_distance_meters == 5300
    assert stored.commute_checked_at == checked_at


def test_repository_favorites_and_soft_deletes_properties(tmp_path: Path) -> None:
    repository = PropertyRepository(tmp_path / "tracker.db")
    repository.initialize()
    listing = make_listing("600")
    repository.save(listing, notified=False)

    assert repository.set_favorite("600", True) is True
    assert repository.favorite_count() == 1
    assert repository.list_all()[0].is_favorite is True

    assert repository.soft_delete("600") is True
    assert repository.count() == 0
    assert repository.favorite_count() == 0
    assert repository.list_all() == []
    assert repository.filter_new([listing]) == []
    assert repository.soft_delete("600") is False
