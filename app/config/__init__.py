"""Configuration module for TalentFlow"""

# Import settings from the sibling config.py module
# This allows "from app.config import settings" to work correctly
# even though there's both app/config.py and app/config/ directory

import sys
from pathlib import Path

# Get the path to config.py (sibling to this config/ directory)
config_file = Path(__file__).resolve().parent.parent / 'config.py'

# Import the config module dynamically
import importlib.util
spec = importlib.util.spec_from_file_location('_app_config', config_file)
_config_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(_config_module)

# Export settings so "from app.config import settings" works
settings = _config_module.settings

# Also export the Settings class if needed
Settings = _config_module.Settings
get_settings = _config_module.get_settings
