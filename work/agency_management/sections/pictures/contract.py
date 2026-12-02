from sections.base import Artifact, Contract

CONTRACT = Contract('pictures', ('plan.json',), (
    Artifact('visuals.json', 'object'), Artifact('matchcheck.json', 'object'),
    Artifact('opening.json', 'object'), Artifact('banned.json', 'array'),
))
