"""Phase 8.10c (27 Nov Apollo diagnostic): a director's long shot query must find the picture that shows what the shot
needs (the "mail box" rig), not the first six loosely related results. No network."""
from onboarding import archive

RIG = ('NASA Apollo 13 April 1970 Aquarius in-flight photo improvised mailbox lithium hydroxide canister plastic bag '
       'tape hose installed')


def asset(title, description=''):
    return archive.Asset('nasa', title, f'https://img/{title}', 'p', 'public domain', 'NASA', description=description)


def test_long_queries_also_try_the_subject_with_each_distinctive_word():
    tries = archive.relaxed(RIG)
    assert tries[0] == RIG and 'Apollo 13 mailbox' in tries and 'Apollo 13 canister' in tries
    assert archive.relaxed('Sputnik 1 replica shown as the opening object')[1] == 'Sputnik 1 replica opening'


def test_candidates_are_ranked_by_rare_distinctive_words_and_mail_box_matches_mailbox():
    keys = archive.distinctive(RIG)
    assert 'mailbox' in keys and 'nasa' not in keys and 'april' not in keys
    found = [asset('Saturn Apollo Program', 'Apollo model'), asset('Aquarius Mirror', 'Apollo 13 Aquarius mirror'),
             asset('Interior view of "mail box" for purging carbon dioxide from Lunar Module',
                   'Apollo 13 the "mail box," a jury-rigged arrangement ... lithium hydroxide canister')]
    w = archive.rarity(found, keys)
    ranked = sorted(found, key=lambda a: -archive.overlap(a, keys, w))
    assert ranked[0].title.startswith('Interior view of "mail box"')
    assert w['apollo'] < w['mailbox'], 'a word every result has weighs less'
