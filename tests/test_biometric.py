import pytest
import mobile.biometric as mod

CASES = [
    ("bio_session_cache", (1,)),
    ("bio_fallback_channel", (1,)),
    ("bio_credential_invalidate", (1,)),
    ("bio_method_hint", (1,)),
    ("bio_click_guard", (1,)),
    ("bio_state_callback", (1,)),
    ("load_biometric", (1,)),
    ("build_biometric", (1,)),
    ("render_biometric", (1,)),
    ("validate_biometric", (1,)),
    ("metrics_biometric", (1,)),
    ("audit_biometric", (1,)),
    ("fallback_biometric", (1,)),
    ("determinism_biometric", (1,)),
    ("replay_biometric", (1,)),
]

@pytest.mark.parametrize("fn_name,args", CASES)
def test_contract(fn_name, args):
    fn = getattr(mod, fn_name)
    assert fn(*args) is not None
