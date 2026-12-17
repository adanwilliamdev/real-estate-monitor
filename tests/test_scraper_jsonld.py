"""Extração de anúncios via JSON-LD (schema.org), mais estável que seletores CSS."""
import json

from src.data_ingestion.scraper import extract_jsonld_listings


def _html(*blocks):
    return "<html><head>" + "".join(
        f'<script type="application/ld+json">{b if isinstance(b, str) else json.dumps(b)}</script>' for b in blocks
    ) + "</head></html>"


APT = {
    "@type": "Apartment", "url": "https://x/1", "floorSize": {"value": "80"}, "numberOfRooms": 3,
    "address": {"streetAddress": "Rua A, 10", "addressLocality": "São Paulo"},
    "offers": {"@type": "Offer", "price": "R$ 750.000,00"},
}


def test_extracts_price_area_rooms_and_address():
    [rec] = extract_jsonld_listings(_html(APT))
    assert rec["price"] == 750_000 and rec["area"] == 80 and rec["rooms"] == 3
    assert rec["address"] == "Rua A, 10" and rec["city"] == "São Paulo" and rec["url"] == "https://x/1"


def test_finds_listings_inside_graph_and_item_lists_and_dedupes():
    data = {"@graph": [{"@type": "ItemList", "itemListElement": [{"item": APT}, {"item": APT}]}]}
    assert len(extract_jsonld_listings(_html(data))) == 1


def test_skips_nodes_without_price_and_non_listing_types():
    no_price = {**APT, "offers": {}}
    org = {"@type": "Organization", "name": "Portal", "offers": {"price": "10"}}
    assert extract_jsonld_listings(_html(no_price, org)) == []


def test_invalid_json_and_empty_html_never_raise():
    assert extract_jsonld_listings(_html("{not json")) == []
    assert extract_jsonld_listings("") == []
    assert extract_jsonld_listings("<html></html>") == []


def test_offers_as_list_and_numeric_price():
    node = {**APT, "offers": [{"price": 600000}], "numberOfBedrooms": 2}
    [rec] = extract_jsonld_listings(_html(node))
    assert rec["price"] == 600_000 and rec["rooms"] == 2
