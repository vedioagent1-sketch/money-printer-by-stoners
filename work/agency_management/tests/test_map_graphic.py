"""26 Nov 2026 pilot: a planned map card stopped the whole render because the country outlines were never installed.
The installer now fetches them (item 'mapdata', SHA-256 pinned); without the file the map card is simply not planned."""
import install_assets
from studio.pro import graphics

MAP = {'type': 'map', 'place': 'South Pacific', 'lat': -21.6, 'lon': -165.4}


def test_map_card_is_dropped_when_the_outlines_are_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(graphics, 'MAP', tmp_path / 'missing.geojson')
    assert graphics.valid(MAP) is False
    (tmp_path / 'missing.geojson').write_text('{"features": []}', encoding='utf-8')
    assert graphics.valid(MAP) is True


def test_installer_fetches_the_map_outlines_where_graphics_reads_them():
    (url, dest, sha), = install_assets.ASSETS['mapdata'][2]
    assert dest == graphics.MAP and sha and len(sha) == 64 and '/master/' not in url
