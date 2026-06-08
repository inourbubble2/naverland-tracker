from app.crawler import NaverLandCrawler, _extract_010_phone


def test_parse_listing_maps_naver_article_fields() -> None:
    listing = NaverLandCrawler._parse_listing(
        "1117010400",
        {
            "articleNo": "2630466329",
            "articleName": "더샵분당파크리버",
            "buildingName": "103동",
            "tradeTypeCode": "A1",
            "tradeTypeName": "매매",
            "dealOrWarrantPrc": "20억 7,000",
            "areaName": "114F",
            "area1": 114,
            "area2": 84,
            "floorInfo": "2/32",
            "direction": "서향",
            "articleConfirmYmd": "20260605",
            "representativeImgUrl": "/20260605/example/property.jpg",
        },
        "https://new.land.naver.com/houses?articleNo=2630466329",
    )

    assert listing.article_id == "2630466329"
    assert listing.area_summary == "공급 114㎡ / 전용 84㎡"
    assert "articleNo=2630466329" in listing.source_url
    assert listing.image_urls == [
        "https://landthumb-phinf.pstatic.net/"
        "20260605/example/property.jpg?type=m562"
    ]


def test_parse_monthly_rent_combines_deposit_and_rent() -> None:
    listing = NaverLandCrawler._parse_listing(
        "1117010400",
        {
            "articleNo": "2628685399",
            "articleName": "일반원룸",
            "tradeTypeCode": "B2",
            "tradeTypeName": "월세",
            "dealOrWarrantPrc": "1,000",
            "rentPrc": "60",
        },
        "https://new.land.naver.com/houses?articleNo=2628685399",
    )

    assert listing.price == "1,000/60"


def test_parse_listing_uses_detail_description_and_mobile_phone() -> None:
    listing = NaverLandCrawler._parse_listing(
        "1117010400",
        {
            "articleNo": "2628685399",
            "articleName": "일반원룸",
            "tradeTypeCode": "B2",
            "tradeTypeName": "월세",
            "dealOrWarrantPrc": "1,000",
            "rentPrc": "60",
            "articleFeatureDesc": "목록 설명",
            "realtorName": "목록 중개사",
        },
        "https://new.land.naver.com/houses?articleNo=2628685399",
        detail={
            "articleDetail": {"detailDescription": "상세 설명\n두 번째 줄"},
            "articleRealtor": {
                "realtorName": "상세 중개사",
                "cellPhoneNo": "010 4109 3723",
            },
            "articlePhotos": [
                {"imageSrc": "/20260606/example/detail.jpg"},
            ],
        },
    )

    assert listing.description == "상세 설명\n두 번째 줄"
    assert listing.realtor_name == "상세 중개사"
    assert listing.realtor_phone == "010-4109-3723"
    assert listing.image_urls[0].startswith(
        "https://landthumb-phinf.pstatic.net/20260606/example/detail.jpg"
    )
    assert listing.raw["_detail"]["articleRealtor"]["cellPhoneNo"] == "010 4109 3723"


def test_phone_extractor_rejects_non_010_numbers() -> None:
    detail = {
        "articleRealtor": {
            "cellPhoneNo": "",
            "representativeTelNo": "02-712-8949",
        }
    }

    assert _extract_010_phone(detail) == ""
