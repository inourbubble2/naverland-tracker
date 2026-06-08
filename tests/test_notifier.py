from app.models import PropertyListing
from app.notifier import build_discord_payload


def test_discord_payload_contains_embed_and_link_button() -> None:
    listing = PropertyListing(
        article_id="2630466329",
        complex_id="121966",
        complex_name="더샵분당파크리버",
        building_name="103동",
        trade_type_code="A1",
        trade_type_name="매매",
        price="20억 7,000",
        supply_area_m2=114,
        exclusive_area_m2=84,
        floor="2/32",
        direction="서향",
        description="상세 매물 설명",
        realtor_name="테스트공인중개사",
        realtor_phone="010-1234-5678",
        commute_minutes=24,
        confirmed_date="20260605",
        source_url="https://new.land.naver.com/complexes/121966?articleNo=2630466329",
        image_urls=[
            "https://landthumb-phinf.pstatic.net/1.jpg?type=m562",
            "https://landthumb-phinf.pstatic.net/2.jpg?type=m562",
        ],
    )

    payload = build_discord_payload(
        listing,
        attachment_filenames=["property-001.jpg", "property-002.jpg"],
        photo_total=2,
    )

    assert payload["embeds"][0]["title"] == "더샵분당파크리버 103동"
    assert payload["embeds"][0]["fields"][0]["value"] == "**매매 20억 7,000**"
    assert payload["embeds"][0]["description"] == "상세 매물 설명"
    assert payload["embeds"][0]["fields"][4]["value"] == "010-1234-5678"
    assert payload["embeds"][0]["fields"][5]["value"] == "약 24분"
    assert payload["components"][0]["components"][0]["style"] == 5
    assert payload["embeds"][0]["image"]["url"] == "attachment://property-001.jpg"
    assert payload["embeds"][1]["image"]["url"] == "attachment://property-002.jpg"
    assert (
        payload["components"][0]["components"][0]["url"] == listing.source_url
    )


def test_additional_photo_batch_has_ten_image_embeds() -> None:
    listing = PropertyListing(
        article_id="1",
        complex_id="1117010400",
        complex_name="테스트 매물",
        trade_type_code="B2",
        trade_type_name="월세",
        price="1,000/60",
        source_url="https://new.land.naver.com/houses?articleNo=1",
    )
    filenames = [f"property-{index:03d}.jpg" for index in range(11, 21)]

    payload = build_discord_payload(
        listing,
        attachment_filenames=filenames,
        photo_start=11,
        photo_total=23,
        include_details=False,
    )

    assert len(payload["embeds"]) == 10
    assert payload["embeds"][0]["title"] == "추가 사진 11-20 / 23"
    assert "components" not in payload
