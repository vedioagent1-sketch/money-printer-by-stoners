"""A fixed Manim template. Episode content is read only as JSON data."""
import json
from pathlib import Path

from manim import Create, Dot, FadeIn, Line, Scene, Text, VGroup


class EvidenceDiagram(Scene):
    def construct(self):
        data = json.loads(Path("diagram.json").read_text(encoding="utf-8"))
        kind = data["type"]
        if kind == "timeline":
            items = [f"{year}  {label}" for year, label in data["events"]]
        elif kind == "map":
            items = [str(data.get("label", "Location")), f"{data['lat']}°, {data['lon']}°"]
        else:
            items = [str(data.get("label", kind)), str(data["value"])]
        line = Line([-4, 0, 0], [4, 0, 0])
        self.play(Create(line))
        for i, item in enumerate(items):
            x = -4 + 8 * i / max(1, len(items)-1)
            title = Text(item[:48], font_size=24).scale_to_fit_width(min(3, 8/len(items)))
            title.move_to([x, 0.65 if i % 2 == 0 else -0.65, 0])
            self.play(FadeIn(VGroup(Dot([x, 0, 0]), title)), run_time=.5)
        self.wait(1)

