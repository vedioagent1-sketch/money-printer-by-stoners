from sections.base import Artifact, CheckContext, Contract


def test_input_missing(tmp_path):
    contract=Contract('sample',('input.json',),(Artifact('output.json','object'),))
    (tmp_path/'output.json').write_text('{}')
    assert contract.validate(CheckContext(tmp_path)).status=='warning'
    assert contract.validate(CheckContext(tmp_path,stage='run')).status=='failed'
    (tmp_path/'input.json').write_text('{}')
    assert contract.validate(CheckContext(tmp_path,stage='run')).status=='passed'


def test_inapplicable(tmp_path):
    contract=Contract('sample',('input.json',),(Artifact('output.json','object'),))
    assert contract.validate(CheckContext(tmp_path)).status=='not_applicable'


def test_declared_output(tmp_path):
    contract=Contract('sample',(),(Artifact('output.json','object'),))
    assert not contract.validate(CheckContext(tmp_path,stage='run',declared_outputs=('output.json',))).ok


def test_ui_applicability(tmp_path):
    assert Contract('ui',(),()).validate(CheckContext(tmp_path,response_status=500)).applicable
