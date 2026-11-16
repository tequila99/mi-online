from datetime import timedelta

from livekit import api

from mockint.domain.session import SessionConfig


class LiveKitTokenIssuer:
    """TokenIssuer on livekit-api. Lives in bootstrap: adapters stay free of LiveKit (ADR-003)."""

    def __init__(
        self, *, api_key: str, api_secret: str, public_url: str, ttl_s: int = 3600
    ) -> None:
        self._key, self._secret, self._public_url, self._ttl_s = (
            api_key,
            api_secret,
            public_url,
            ttl_s,
        )

    @property
    def public_url(self) -> str:
        return self._public_url

    def issue(self, *, room: str, config: SessionConfig) -> str:
        return (
            api.AccessToken(self._key, self._secret)
            .with_identity("candidate")
            .with_name("Candidate")
            .with_ttl(timedelta(seconds=self._ttl_s))
            .with_grants(api.VideoGrants(room_join=True, room=room, room_create=True))
            .with_room_config(api.RoomConfiguration(name=room, metadata=config.model_dump_json()))
            .to_jwt()
        )
