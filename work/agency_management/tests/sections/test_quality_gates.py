import hashlib
import json

from sections.base import CheckContext, evaluate
from studio.state import create


def save(folder, name, value):
    (folder / name).write_text(json.dumps(value), encoding='utf-8')


def test_picture_opening_hold_is_recorded_without_spending_retries(studio, tmp_path):
    _, runner = studio()
    stage = {'id': 'opening', 'section': 'pictures', 'outputs': ['opening.json'], 'retries': 5}
    video = create(tmp_path / 'clip', 'youtube_pro', [stage])
    save(video.dir, 'plan.json', {'beats': []})                 # written by the plan stage before opening
    save(video.dir, 'opening.json', {'ok': False, 'note': 'stock image shows a different object'})
    runner._handle(video, stage, {'ok': True})
    state = video.load()
    assert state['stages']['opening']['status'] == 'failed'
    problem = state['section_checks']['pictures']['opening']['problems'][0]
    assert problem['severity'] == 'hold' and 'different object' in problem['what']


def test_review_checks_export_then_requires_valid_visual_review(tmp_path):
    ctx = CheckContext(tmp_path, 'review', ('review.json',))
    (tmp_path / 'video.mp4').write_bytes(b'export')            # review inputs: the render's MP4 and storyboard
    save(tmp_path, 'storyboard.json', {'beats': []})
    save(tmp_path, 'qc.json', {'pass': True})
    save(tmp_path, 'upload.json', {'ready': True})
    assert not evaluate('review', ctx).ok
    save(tmp_path, 'review.json', [{'opening_ok': True, 'defects': []}])
    assert evaluate('review', ctx).ok
    save(tmp_path, 'review.json', [{'opening_ok': True, 'defects': [{'severity': 'high'} for _ in range(2)]}])
    result = evaluate('review', ctx)
    assert not result.ok and any('2 serious picture mismatches' in p.what for p in result.problems)


def test_edit_gate_requires_audio_in_the_saved_probe(tmp_path):
    (tmp_path / 'video.mp4').write_bytes(b'synthetic video')
    (tmp_path / 'narration.wav').write_bytes(b'voice')
    ctx = CheckContext(tmp_path, 'render', ('video.mp4',))
    probe = {'video_sha256': hashlib.sha256(b'synthetic video').hexdigest(), 'duration_s': 0.7, 'size_bytes': 15,
             'width': 1080, 'height': 1920, 'streams': [{'codec_type': 'video', 'codec_name': 'h264'}]}
    save(tmp_path, 'media_probe.json', probe)
    assert 'The MP4 has no valid audio stream' in [p.what for p in evaluate('edit', ctx).problems]
    probe['streams'].append({'codec_type': 'audio', 'codec_name': 'aac'})
    save(tmp_path, 'media_probe.json', probe)
    assert evaluate('edit', ctx).ok
