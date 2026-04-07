"""
Stub out the heavy app.services chain so unit tests run without a full deployment stack.
This file is auto-loaded by pytest before any test module is imported.
"""
import sys, types

def _stub(mod_name):
    m = types.ModuleType(mod_name)
    sys.modules.setdefault(mod_name, m)
    return m

_noop = lambda *a, **k: None

for _n in [
    'sentence_transformers',
    'app.services',
    'app.services.auth',
    'app.services.ai_usage_helpers',
    'app.services.ai_usage_tracker',
    'app.services.activity_logging',
    'app.db',
    'app.db.base',
    'app.db.session',
]:
    _stub(_n)

# Minimal attributes the real modules reference at import time
_h = sys.modules['app.services.ai_usage_helpers']
_h.track_interview_asr = _noop
_h.track_interview_tts = _noop
_h.track_interview_llm = _noop

_t = sys.modules['app.services.ai_usage_tracker']
_t.get_tracker = _noop

sys.modules['app.services'].AuthService = None
