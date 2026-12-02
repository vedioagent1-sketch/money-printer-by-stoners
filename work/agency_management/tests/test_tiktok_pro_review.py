"""Pilot 26 Nov: a German pro copy is re-rendered (German voice, new timing, English pictures by position) and has an
opening check, so the release check demands a visual review of that exact export - but tiktok_pro had no review
stage, so every German pro copy was held at release. The copy now gets the same review as tiktok_visuals copies."""
import json
from pathlib import Path

PIPES = json.loads((Path(__file__).resolve().parents[1] / 'studio' / 'pipeline.json').read_text(encoding='utf-8'))


def test_every_pro_tiktok_pipeline_reviews_its_export():
    for name, stages in PIPES.items():
        if not isinstance(stages, list) or not name.startswith('tiktok'):
            continue
        ids = [s['id'] for s in stages]
        if 'opening' in ids:          # pro copies (the legacy 'tiktok' pipeline has no opening check or review)
            assert 'review' in ids and ids.index('render') < ids.index('review') < ids.index('package'), (name, ids)


def test_review_stage_matches_the_english_one():
    pro = {s['id']: s for s in PIPES['tiktok_pro']}
    en = {s['id']: s for s in PIPES['youtube_pro']}
    assert pro['review']['step'] == en['review']['step'] and pro['review']['section'] == 'review'
