from onboarding import recipes
from onboarding.catalog import BY_ID
from onboarding.models import ChannelProfile, Series


def test_every_format_has_complete_recipe():
    assert set(recipes.RECIPES) == set(BY_ID)
    for recipe in recipes.RECIPES.values():
        assert all(weight > 0 for _, weight in recipe.sources)
        assert recipe.look and recipe.graphics and recipe.writing and recipe.fallback
        assert 0 < recipe.seconds[0] <= recipe.seconds[1]


def test_existing_film_series_and_explicit_override():
    profile = ChannelProfile("film", visual_sources=["film"])
    series = Series("Scenes", "Explain a scene")
    assert recipes.for_series(series, profile) == "film_commentary"
    series.recipe_id = "motion_graphics"
    assert recipes.for_series(series, profile, "film_commentary") == "motion_graphics"

