from sections.base import Artifact, Contract

CONTRACT = Contract('setup', (), (Artifact('channel.json', 'object'), Artifact('answers.json', 'object'), Artifact('test_video.json', 'object')))
