from sections.base import Artifact, Contract

CONTRACT = Contract('facts', (), (Artifact('factcheck.json', 'object'), Artifact('pro_job.json', 'object')))
