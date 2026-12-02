"""Pilot 26 Nov: "Am 17. April 1970 landen ..." was split after "17.", which made a meaningless "Am 17." card and
moved every later German picture by one sentence."""
from studio.pro.factcheck import sentences


def test_german_ordinal_date_stays_in_its_sentence():
    assert sentences('Der Wert sinkt. Am 17. April 1970 landen sie sicher im Pazifik. Ein Wort.') == [
        'Der Wert sinkt.', 'Am 17. April 1970 landen sie sicher im Pazifik.', 'Ein Wort.']


def test_english_sentences_are_unchanged():
    assert sentences('The tank exploded on Apollo 13. April 1970 was a long month. *Duct* tape?') == [
        'The tank exploded on Apollo 13.', 'April 1970 was a long month.', 'Duct tape?']
