from pathlib import Path

from onboarding import recipes
from studio.pro import recipe_sources as sources, visuals


def test_film_defaults_and_explicit_recipe_follow_identical_route(monkeypatch):
    seen = []
    def collect(job, plan, vid, log, progress):
        seen.append(("collect", vid))
        return [], []
    monkeypatch.setattr(visuals, "collect", collect)
    monkeypatch.setattr(visuals, "rank", lambda *a: [{"still": "s.jpg", "clip": None}])
    plan = {"beats": [{"text": "Film prop"}]}
    base = visuals.build({"format": "short"}, plan, "sample", "ffmpeg")
    explicit = visuals.build({"format": "short", "recipe_id": "film_commentary"}, plan, "sample", "ffmpeg")
    assert explicit == base and seen == [("collect", "sample")] * 2


def test_recipe_source_order_and_candidate_counts(monkeypatch, tmp_path):
    calls = []
    def provider(name):
        def provide(count, **kw):
            calls.append((name, count))
            return [str(kw["folder"] / "source.png")], []
        return provide
    monkeypatch.setattr(sources, "archives", provider("archive"))
    monkeypatch.setattr(sources, "motion", provider("graphics"))
    result, pool = sources.collect(recipes.RECIPES["archive_short"], {}, {"beats":[{"text":"Sputnik"}]},
                                   tmp_path, "ffmpeg")
    assert calls == [("archive", 4), ("graphics", 1)]
    assert len(result[0]["stills"]) == 2 and not pool


def test_loc_skips_unclear_rights(monkeypatch):
    from onboarding import archive
    rows = [{"title": "Object", "id":"item", "image_url":["thumb", "large"], "rights": rights}
            for rights in ("rights status unknown", "Public domain")]
    monkeypatch.setattr(archive, "_get", lambda url: {"results":rows})
    assert [a.url for a in sources.loc("object", 3)] == ["large"]


def test_recipe_choice_persists_and_writer_receives_it(tmp_path):
    from onboarding import service
    from onboarding.store import Store
    from tests.test_onboarding import draft, laptop
    import channel_rules
    store = Store(tmp_path)
    store.save_device(laptop())
    key, profile = service.plan_channel(store, "space history", ask=lambda _: draft())
    from onboarding.models import to_dict
    series = to_dict(profile.series)
    series[0]["recipe_id"] = "motion_graphics"
    service.edit_channel(store, key, {"series": series})
    service.activate(store, key)
    plan = channel_rules.day_plan("20261122", data=tmp_path)
    assert plan.recipes[plan.short_ids[0]][1] == "motion_graphics"
    assert recipes.RECIPES["motion_graphics"].writing in plan.brief


def test_archival_sidecar_credits(tmp_path):
    from studio.pro.publish_kit import credit_line
    asset = tmp_path / "photo.jpg"
    asset.with_suffix(".json").write_text('{"title":"Satellite","credit":"Museum","licence":"CC0","page":"https://example.org/item"}')
    assert "Museum - CC0 https://example.org/item" in credit_line(asset)



def test_recipe_number_is_accurate_from_first_frame(monkeypatch):
    from studio.pro import graphics

    labels = []
    monkeypatch.setattr(graphics, '_center', lambda draw, text, *args, **kw: labels.append(text))
    next(graphics.number_frames({'type': 'year', 'value': 1957, 'label': 'Sputnik 1', 'fixed_value': True},
                                60, 270, 480, (255, 214, 10)))
    assert labels == ['1957', 'SPUTNIK 1']
