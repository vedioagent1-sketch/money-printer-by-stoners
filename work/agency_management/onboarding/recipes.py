"""Production choices shared by the planner, writer and editors."""
from dataclasses import dataclass

from .catalog import BY_ID


@dataclass(frozen=True)
class Recipe:
    sources: tuple
    fallback: str
    writing: str
    look: str
    graphics: str
    seconds: tuple


RECIPES = {
    "film_commentary": Recipe((("film", 4), ("stock", 2), ("trailer", 1), ("site", 1)), "card", "Name the scene and explain what it proves. Separate opinion from confirmed facts.", "automatic", "existing", (20, 30)),
    "archive_short": Recipe((("archive", 4), ("graphics", 1)), "card", "Build the story around a dated photograph or document.", "archive", "timeline", (25, 45)),
    "pro_explainer_short": Recipe((("archive", 3), ("stock", 2), ("graphics", 1)), "card", "Explain one cause and show one consequence per shot.", "automatic", "counter", (20, 30)),
    "documentary_long": Recipe((("archive", 4), ("stock", 2), ("graphics", 1)), "card", "Organize the evidence chronologically and credit each primary source.", "archive", "timeline", (300, 420)),
    "motion_graphics": Recipe((("graphics", 4), ("archive", 1)), "card", "Describe a relationship the diagram can show. Source every number.", "case_file", "timeline", (30, 60)),
    "animated_diagram": Recipe((("manim", 3), ("graphics", 1)), "card", "Introduce the labels before describing their movement.", "cold", "diagram", (20, 40)),
    "owner_demo": Recipe((("owner", 4),), "hold", "Describe visible actions in their recorded order. Use only demonstrated results.", "automatic", "callouts", (30, 70)),
    "screen_tutorial": Recipe((("screen", 4),), "hold", "Name the visible control, action and result for each step.", "cold", "callouts", (30, 70)),
    "ai_image_story": Recipe((("illustration", 3), ("graphics", 1)), "card", "Identify reconstructions as illustrations. Cite evidence separately.", "archive", "labels", (30, 60)),
    "comic_story": Recipe((("illustration", 4),), "card", "One subject's whole story in chapters; every chapter opens with its own hook and works alone as a Short.", "comic", "callouts", (420, 720)),
    "ai_video": Recipe((("generated_video", 1),), "hold", "Describe generated scenes as reconstructions and label them.", "automatic", "labels", (30, 60)),
}


def for_series(series, profile, recommended=None):
    if series.recipe_id:
        if series.recipe_id not in RECIPES:
            raise ValueError(f"Unknown production recipe: {series.recipe_id}")
        return series.recipe_id
    if recommended in RECIPES and BY_ID[recommended].length in ("both", series.format):
        return recommended
    for src, key in (("film", "film_commentary"), ("owner_footage", "owner_demo"), ("screen", "screen_tutorial"),
                     ("archive", "archive_short"), ("diagram", "motion_graphics"), ("ai_image", "ai_image_story")):
        if src in profile.visual_sources and BY_ID[key].length in ("both", series.format):
            return key
    return "documentary_long" if series.format == "long" else "pro_explainer_short"

