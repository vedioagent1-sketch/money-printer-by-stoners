from sections.base import Artifact, Contract

CONTRACT = Contract('edit', ('narration.wav',), (Artifact('storyboard.json', 'object'), Artifact('video.mp4', 'file'), Artifact('subtitles.srt', 'file')))
