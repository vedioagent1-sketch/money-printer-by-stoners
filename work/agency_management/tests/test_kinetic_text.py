"""On-screen text is animated (kinetic typography), never static."""
from studio import stages_comic as C

WORDS = [{'word': w, 'start': i * 0.4, 'end': i * 0.4 + 0.35} for i, w in enumerate('he saved one boy and it'.split())]


def _events(tmp_path, spec):
    C._lib()
    import ffrender
    ffrender.ass(spec, tmp_path / 'subs.ass')
    return [ln for ln in (tmp_path / 'subs.ass').read_text().splitlines() if ln.startswith('Dialogue:')]


def test_short_captions_build_word_by_word_with_motion(tmp_path):
    ev = _events(tmp_path, {'layout': 'short', 'words': WORDS, 'titles': [], 'callouts': []})
    caps = [e for e in ev if ',Cap,' in e]
    boxes = [e for e in ev if ',Box,' in e]
    assert len(caps) == len(WORDS) == len(boxes)            # one animated line per word, not one static line per group
    assert all(r'\move(' in e and r'\blur' in e and r'\t(' in e for e in caps)
    assert all(r'\move(' in e and r'\t(' in e for e in boxes)
    starts = [e.split(',')[1] for e in caps[:4]]
    assert starts == sorted(starts) and len(set(starts)) == 4    # words appear as they are spoken


def test_long_titles_and_labels_are_revealed_not_static(tmp_path):
    ev = _events(tmp_path, {'layout': 'long', 'words': WORDS, 'captions': False, 'callouts': [], 'titles': [
        {'text': 'Chapter one', 'start': 0, 'end': 2.6, 'pos': 'top'},
        {'text': 'Latveria, 1962', 'start': 3, 'end': 5.3, 'pos': 'top', 'kind': 'label'}]})
    assert not any(',Cap,' in e for e in ev)                  # long videos keep subtitles in the separate .srt
    title, bar, label = ev
    assert r'\fsp' in title and r'\blur' in title
    assert not any(r'\clip(' in e for e in ev)               # never a partial wipe: a cut-off "#57-60" read as "#5"
    assert r'\p1' in bar and r'\t(0,420' in bar
    assert r'\move(' in label and r'\fsp' in label and 'LATVERIA, 1962' in label


def test_long_cued_picture_cuts_to_moving_views_not_one_frozen_hold(tmp_path):
    C._lib()
    import longform
    inbox = tmp_path / 'art' / 'inbox'
    inbox.mkdir(parents=True)
    for name in ('A1', 'A2'):
        (inbox / f'{name}.png').touch()
    ch = {'id': 'c1', 'text': 'Doom stands still. Victor takes a step.', 'art': ['A1', 'A2'],
          'cues': {'A1': 'Doom stands still', 'A2': 'Victor takes a step'}}
    words = [{'word': w, 'start': i * .5} for i, w in enumerate(ch['text'].split())]
    shots = longform.shots_for(tmp_path, ch, words, 14.)          # A2 would hold about 12.7 s
    a2 = [s for s in shots if s['src'].endswith('A2.png')]
    assert len(a2) == 3 and max(s['end'] - s['start'] for s in shots) <= 6
    assert 'view' not in a2[0] and [s['view'] for s in a2[1:]] == [1, 2]
