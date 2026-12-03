import logging
from uuid import UUID

from mockint.ports.admin import AdminDirectory
from mockint.ports.cache import TtlCache

_LOG = logging.getLogger(__name__)


class CachedAdminAccess:
    def __init__(self, directory: AdminDirectory, cache: TtlCache, ttl_s: float = 60) -> None:
        self.directory, self.cache, self.ttl_s = directory, cache, ttl_s

    async def is_admin(self, user_id: UUID, *, fresh: bool = False) -> bool:
        key = f"admin:{user_id}"
        if not fresh:
            try:
                value = await self.cache.get(key)
                if value in {"0", "1"}:
                    return value == "1"
            except Exception:
                _LOG.warning("admin_cache_read_failed")
        try:
            result = await self.directory.is_admin(user_id)
        except Exception:
            _LOG.warning("admin_directory_failed")
            return False
        try:
            await self.cache.set(key, "1" if result else "0", self.ttl_s)
        except Exception:
            _LOG.warning("admin_cache_write_failed")
        return result
