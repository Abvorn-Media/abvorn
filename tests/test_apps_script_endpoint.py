"""Unit tests for the shared Apps Script endpoint used by reaction JS."""
from src.deployment import reaction_endpoint

LIVE = (
    "https://script.google.com/macros/s/"
    "AKfycbz5ig_KUJojrqoVK6M6vqx8IQHr6VnlOWf_FozrwkhB_5I9UVbCrvX3Wkrj7gUki4BB_g/exec"
)
RETIRED = (
    "https://script.google.com/macros/s/"
    "AKfycbxtu2kQ_OeFLE9Kz6cFUBsuqbLQEy_WiYBQaWALSNqsTtRqOM8s_7lL1pGYBK-LA2wL/exec"
)


def test_empty_endpoint_falls_back_to_live_deployment():
    assert reaction_endpoint("") == LIVE


def test_retired_endpoint_falls_back_to_live_deployment():
    assert reaction_endpoint(RETIRED) == LIVE


def test_live_endpoint_is_preserved():
    assert reaction_endpoint(LIVE) == LIVE


def test_other_explicit_endpoint_is_preserved():
    assert reaction_endpoint("https://example.invalid/apps-script") == (
        "https://example.invalid/apps-script"
    )
