from pathlib import Path

from .host import state_home

ROOT = Path(__file__).resolve().parents[2]
STATE_DIR = state_home() / 'agent-pet'
SETTINGS_FILE = STATE_DIR / 'settings.json'
POSITION_FILE = STATE_DIR / 'position.json'
