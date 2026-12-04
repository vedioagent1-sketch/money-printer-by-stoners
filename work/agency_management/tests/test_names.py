"""Names said right: the owner's pronunciation list and script respellings reach the voice as exact sounds."""
from studio import stages_comic as C
from studio.pro import names


def fake_phonemize(text):                       # stand-in for the engine's phonemizer: lowercase letters only
    return text.lower()


def test_owner_list_loads_names_and_skips_letter_names():
    found = names.owner_list()
    assert len(found) > 1000
    assert found['Mephisto'] == 'meh-FIS-toh' and found['Victor von Doom'] == 'VIK-ter von DOOM'
    assert 'M' not in found and 'Q' not in found         # would match ordinary letters


def test_script_text_gets_markers_longest_name_first_and_captions_untouched():
    C._lib()
    import longform
    line = 'Victor von Doom rules Latveria. Doom waits.'
    spoken = longform.spoken_text(line, {'Latveria': 'lat-VEER-ee-uh'})
    assert '⟦Victor von Doom|VIK-ter von DOOM⟧' in spoken and '⟦Latveria|lat-VEER-ee-uh⟧' in spoken
    assert spoken.count('⟦') == 2 and 'Doom waits.' in spoken
    assert names.plain(spoken) == line               # other engines say the names as written


def test_respelling_becomes_sounds_with_stress_before_the_vowel_never_capital_letters():
    ph = names.phonemes('Hi ⟦Mephisto|meh-FIS-toh⟧, bye.', fake_phonemize)
    assert ph == 'hi mehfˈistoh, bye.'
    assert not any(c.isupper() for c in ph)
    assert names.to_phonemes('THAN-ohs', lambda t: {'than': 'ðæn'}.get(t, t)).startswith('θ')
