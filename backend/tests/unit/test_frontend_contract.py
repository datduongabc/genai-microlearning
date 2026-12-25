"""The frontend's copy of the request bodies and limits is the one this API has now."""
from scripts.frontend_contract import TARGET, contract


def test_the_frontend_contract_is_up_to_date():
    assert TARGET.read_text(encoding="utf-8") == contract(), "run: python -m scripts.frontend_contract"
