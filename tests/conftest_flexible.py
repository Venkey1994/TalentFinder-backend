"""Stub out heavy app.services imports so coverage tests run without full stack."""
import sys, types

def _stub(mod_name):
    m = types.ModuleType(mod_name)
    sys.modules[mod_name] = m
    return m

for _n in [
    'sentence_transformers',
    'app.services',
    'app.services.auth',
    'app.services.ai_usage_helpers',
    'app.services.activity_logging',
    'app.db',
    'app.db.base',
    'app.db.session',
]:
    _stub(_n)

# Minimal stubs the real modules expect
sys.modules['app.services'].AuthService = None
sys.modules['app.services.ai_usage_helpers'].track_interview_llm = lambda *a, **k: None
