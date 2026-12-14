"""Data source connectors for Deep Research."""

from surf.connectors._stubs import (
    Attachment,
    BaseConnector,
    Document,
    SyncStatus,
)
from surf.connectors.store import KnowledgeStore

__all__ = ["Attachment", "BaseConnector", "Document", "KnowledgeStore", "SyncStatus"]

# Auto-register built-in connectors
import surf.connectors.obsidian  # noqa: F401

try:
    import surf.connectors.gmail  # noqa: F401
except ImportError:
    pass

try:
    import surf.connectors.gmail_imap  # noqa: F401
except ImportError:
    pass

try:
    import surf.connectors.gdrive  # noqa: F401
except ImportError:
    pass  # httpx may not be installed

try:
    import surf.connectors.notion  # noqa: F401
except ImportError:
    pass

try:
    import surf.connectors.granola  # noqa: F401
except ImportError:
    pass

try:
    import surf.connectors.gcontacts  # noqa: F401
except ImportError:
    pass

try:
    import surf.connectors.imessage  # noqa: F401
except ImportError:
    pass

try:
    import surf.connectors.apple_notes  # noqa: F401
except ImportError:
    pass

try:
    import surf.connectors.apple_music  # noqa: F401
except ImportError:
    pass

try:
    import surf.connectors.apple_contacts  # noqa: F401
except ImportError:
    pass

try:
    import surf.connectors.apple_calendar  # noqa: F401
except ImportError:
    pass

try:
    import surf.connectors.slack_connector  # noqa: F401
except ImportError:
    pass

try:
    import surf.connectors.outlook  # noqa: F401
except ImportError:
    pass

try:
    import surf.connectors.imap  # noqa: F401
except ImportError:
    pass

try:
    import surf.connectors.gcalendar  # noqa: F401
except ImportError:
    pass

try:
    import surf.connectors.dropbox  # noqa: F401
except ImportError:
    pass  # httpx may not be installed

try:
    import surf.connectors.whatsapp  # noqa: F401
except ImportError:
    pass

try:
    import surf.connectors.oura  # noqa: F401
except ImportError:
    pass

try:
    import surf.connectors.apple_health  # noqa: F401
except ImportError:
    pass

try:
    import surf.connectors.strava  # noqa: F401
except ImportError:
    pass

try:
    import surf.connectors.spotify  # noqa: F401
except ImportError:
    pass

try:
    import surf.connectors.google_tasks  # noqa: F401
except ImportError:
    pass

try:
    import surf.connectors.weather  # noqa: F401
except ImportError:
    pass

try:
    import surf.connectors.github_notifications  # noqa: F401
except ImportError:
    pass

try:
    import surf.connectors.hackernews  # noqa: F401
except ImportError:
    pass

try:
    import surf.connectors.news_rss  # noqa: F401
except ImportError:
    pass
