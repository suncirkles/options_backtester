import sqlite3
import os
from typing import Any, Dict

class SettingsManager:
    """
    Manages persistent application settings using a local SQLite database.
    """
    def __init__(self):
        self.db_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'data', 'settings.db')
        self._init_db()
        
    def _init_db(self):
        """Initializes the settings table and inserts default values if they don't exist."""
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT,
                type TEXT
            )
        ''')
        
        # Default settings
        defaults = [
            ('risk_free_rate', '0.07', 'float'),
            ('zerodha_strikes_range', '10', 'int'),
            ('zerodha_max_expiries', '2', 'int'),
            ('log_level', 'INFO', 'str')
        ]
        
        for key, val, stype in defaults:
            cursor.execute('INSERT OR IGNORE INTO app_settings (key, value, type) VALUES (?, ?, ?)', (key, val, stype))
            
        conn.commit()
        conn.close()

    def get_setting(self, key: str, default: Any = None) -> Any:
        """Retrieves a setting and casts it to its original type."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('SELECT value, type FROM app_settings WHERE key = ?', (key,))
        row = cursor.fetchone()
        conn.close()
        
        if not row:
            return default
            
        val, stype = row
        if stype == 'float':
            return float(val)
        elif stype == 'int':
            return int(val)
        elif stype == 'bool':
            return val.lower() == 'true'
        return val

    def set_setting(self, key: str, value: Any):
        """Persists a setting to the database."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        stype = 'str'
        if isinstance(value, float): stype = 'float'
        elif isinstance(value, int): stype = 'int'
        elif isinstance(value, bool): stype = 'bool'
        
        cursor.execute('''
            INSERT OR REPLACE INTO app_settings (key, value, type)
            VALUES (?, ?, ?)
        ''', (key, str(value), stype))
        
        conn.commit()
        conn.close()

    def get_all_settings(self) -> Dict[str, Any]:
        """Returns all settings as a dictionary."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('SELECT key, value, type FROM app_settings')
        rows = cursor.fetchall()
        conn.close()
        
        settings = {}
        for key, val, stype in rows:
            if stype == 'float':
                settings[key] = float(val)
            elif stype == 'int':
                settings[key] = int(val)
            elif stype == 'bool':
                settings[key] = val.lower() == 'true'
            else:
                settings[key] = val
        return settings
