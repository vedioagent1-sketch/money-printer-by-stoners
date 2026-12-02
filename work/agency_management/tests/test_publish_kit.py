"""The publishing kit: subtitles, chapters (description + lower thirds) and a credits list for every video."""
import json

from studio.pro import publish_kit as pk


def words(text, step=.4):
    return [{'text': ' ' + w, 'start': i * step, 'end': i * step + .3} for i, w in enumerate(text.split())]


def test_subtitles_break_at_sentences_and_never_overlap():
    out = pk.srt(words('The *vault* opened. Nobody inside knew why the alarm stayed silent that night at all.'))
    blocks = out.strip().split('\n\n')
    assert blocks[0] == '1\n00:00:00,000 --> 00:00:01,100\nThe vault opened.'       # spelling kept, * removed
    assert len(blocks) == 3 and all(b.count('\n') == 2 for b in blocks)
    times = [b.split('\n')[1].split(' --> ') for b in blocks]
    assert all(times[k][1] <= times[k + 1][0] for k in range(len(times) - 1))


def test_long_video_gets_0_00_plus_chapters_at_story_turns():
    beats = [{'text': f'Sentence {i}.', 'title_words': 'The Heist' if i == 0 else ('The Getaway' if i == 9 else
              ('The Trial' if i == 21 else ''))} for i in range(30)]
    starts = [i * 10.0 for i in range(30)]
    chs = pk.chapters(beats, starts, 300.0)
    assert chs[0] == (0.0, 'The Heist') and (90.0, 'The Getaway') in chs and (210.0, 'The Trial') in chs
    assert all(b[0] - a[0] >= 10 for a, b in zip(chs, chs[1:])) and len(chs) <= pk.MAX_CHAPTERS


def test_no_chapters_for_short_videos():
    assert pk.chapters([{'text': 'a'}] * 5, [0, 5, 10, 15, 20], 60.0) == []


def test_chapters_replace_an_old_list_instead_of_doubling():
    d = pk.with_chapters('Hook line.\nMore.', [(0, 'Intro'), (65, 'Turn'), (3700, 'End')])
    assert d.endswith('Chapters:\n0:00 Intro\n1:05 Turn\n1:01:40 End')
    assert pk.with_chapters(d, [(0, 'A'), (50, 'B'), (100, 'C')]).count('Chapters:') == 1


def test_credits_name_every_source_and_flag_unknown_licences(tmp_path):
    stills, stock, site = tmp_path / 'b01', tmp_path / 'footage', tmp_path / 'site'
    for d in (stills, stock, site):
        d.mkdir()
    (stills / 'Source_Record.json').write_text(json.dumps([{'file': 's001.jpg', 'url': 'https://img.example.org/a.jpg', 'host': 'img.example.org'}]))
    (stock / 'Footage_Record.json').write_text(json.dumps([{'file': 'f_1.mp4', 'id': 'pexels_9', 'licence': 'Pexels licence',
                                                            'credit': 'Jane Doe', 'source': 'https://pexels.com/v/9'}]))
    (site / 'site_sections.json').write_text(json.dumps([{'file': str(site / 'site_home_00.jpg'), 'url': 'https://x.ai/'}]))
    sb = {'beats': [{'image': str(stills / 's001.jpg')}, {'clip': str(stock / 'f_1.mp4')}, {'image': str(site / 'site_home_00.jpg')},
                    {'clip': str(tmp_path / 'trailer_01_90.mp4')}, {'image': str(stills / 's001.jpg'), 'graphic': {'kind': 'map'}}]}
    text, unknown = pk.credits(sb, 'Song - Artist (CC BY)', {'title': 'Film - Official Trailer', 'id': 'abc', 'channel': 'Studio'}, 'T')
    assert 'Song - Artist (CC BY)' in text and 'Jane Doe - Pexels licence' in text and 'screenshot of https://x.ai/' in text
    assert 'watch?v=abc' in text and 'img.example.org/a.jpg (licence not stated' in text
    assert unknown == 1 and text.count('s001.jpg:') == 1


def test_apply_writes_the_kit_and_puts_chapters_in_the_description(tmp_path):
    beats = [{'text': f'S{i}.', 'title_words': 'Part' + str(i) if i % 10 == 0 else ''} for i in range(30)]
    sb = {'beats': [{'start': i * 10.0, 'sent': i, 'image': 'x.jpg'} for i in range(30)]}
    (tmp_path / 'storyboard.json').write_text(json.dumps(sb))
    (tmp_path / 'upload.json').write_text(json.dumps({'title': 'T', 'description': 'Hook line here.', 'format': 'long'}))
    r = pk.apply(tmp_path, {'format': 'long', 'title': 'T'}, {'beats': beats}, words('One two. Three.'), 300.0, 'm')
    up = json.loads((tmp_path / 'upload.json').read_text())
    assert r['chapters'] >= 3 and '\n0:00 Part0' in up['description'] and up['chapters'][0] == [0.0, 'Part0']
    assert (tmp_path / 'subtitles.srt').read_text().startswith('1\n') and (tmp_path / 'CREDITS.md').exists()
