import pytest
from sections.base import CheckContext
from sections.ui.checks import gate

@pytest.mark.parametrize('status,expected',[(None,'not_applicable'),(200,'passed'),(404,'warning'),(503,'failed'),(301,'failed'),(True,'failed')])
def test_status(tmp_path,status,expected):
    assert gate(CheckContext(tmp_path,response_status=status)).status == expected
