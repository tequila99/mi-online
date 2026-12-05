from datetime import timedelta

from livekit import api

from mockint.domain.session import SessionConfig


class LiveKitTokenIssuer:
    """TokenIssuer on livekit-api. Lives in bootstrap: adapters stay free of LiveKit (ADR-003)."""

    def __init__(
        self,
        *,
        api_key: str,
        api_secret: str,
        public_url: str,
        ttl_s: int = 3600,
        departure_timeout_s: int = 0,
    ) -> None:
        self._key = api_key
        self._secret = api_secret
        self._public_url = public_url
        self._ttl_s = ttl_s
        # How long LiveKit keeps the room open after the candidate left (reconnect window, S7).
        self._departure_timeout_s = departure_timeout_s

    @property
    def public_url(self) -> str:
        return self._public_url

    def issue(self, *, room: str, config: SessionConfig) -> str:
        return (
            api.AccessToken(self._key, self._secret)
            .with_identity("candidate")
            .with_name("Candidate")
            .with_ttl(timedelta(seconds=self._ttl_s))
            .with_grants(
                api.VideoGrants(
                    room_join=True, room=room, room_create=True, can_update_own_metadata=True
                )
            )
            .with_room_config(
                api.RoomConfiguration(
                    name=room,
                    metadata=config.model_dump_json(),
                    departure_timeout=self._departure_timeout_s,
                )
            )
            .to_jwt()
        )
