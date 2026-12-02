from sections.base import Artifact, Contract

CONTRACT = Contract('review', ('video.mp4', 'storyboard.json'), (Artifact('qc.json', 'object'), Artifact('review.json', 'array')))
