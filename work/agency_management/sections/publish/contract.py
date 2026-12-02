from sections.base import Artifact, Contract

CONTRACT = Contract('publish', ('video.mp4', 'qc.json'), (Artifact('upload.json', 'object'), Artifact('published.json', 'object'), Artifact('release.json', 'object')))
