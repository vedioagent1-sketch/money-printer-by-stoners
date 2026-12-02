"""Production choices shared by the special-order form and catalogue."""
import datetime as dt
import json
import uuid


PRODUCTIONS = {
    'comic_story': ('Comic story', 'Ready to order', "A subject's whole story as a long video in chapters (painted "
                    'illustration, animation, narration); every chapter is also posted as its own Short.'),
    'source': ('Source-led edit', 'Ready to order', 'A narrated scene breakdown using stills, clips and evidence cards.'),
    'graphics': ('Motion graphics', 'Custom editing', 'A space-race timeline built from dates, counters and maps.'),
    'illustrated': ('Illustrated story', 'Custom editing', 'A lighthouse mystery told through original illustrations.'),
    'comic': ('Motion comic', 'Prototype', 'A detective story told with moving panels and sound hits.'),
    'depth': ('2.5D photo documentary', 'Custom editing', 'Explore a historic street by moving through a layered photograph.'),
    'education': ('Educational explainer', 'Custom editing', 'Show how an eclipse works with an original diagram.'),
    'audio': ('Audio-first story', 'Custom editing', 'A ghost story carried by voice, ambience and a few stills.'),
    'collage': ('Cut-out collage', 'Custom editing', 'Rebuild a case on an evidence board, object by object.'),
    'type': ('Kinetic typography', 'Custom editing', 'Reveal a scam call through animated words and emphasis.'),
}
LANGUAGES = dict(pair.split(':') for pair in (
    'en:English de:German ar:Arabic zh:Chinese da:Danish nl:Dutch fi:Finnish fr:French '
    'el:Greek he:Hebrew hi:Hindi it:Italian ja:Japanese ko:Korean ms:Malay no:Norwegian '
    'pl:Polish pt:Portuguese ru:Russian sw:Swahili sv:Swedish tr:Turkish es:Spanish'
).split())


def custom_requests(directory):
    requests = []
    for path in sorted(directory.glob('*.json'), reverse=True):
        requests.append(json.loads(path.read_text(encoding='utf-8')))
    return requests


def save_request(directory, brief):
    directory.mkdir(parents=True, exist_ok=True)
    key = dt.datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:10]
    pending = directory / (key + '.tmp')
    pending.write_text(json.dumps(dict(brief, id=key), ensure_ascii=False), encoding='utf-8')
    pending.replace(directory / (key + '.json'))
    return key
