"""Print a LiveKit token for a fresh interview room (for LiveKit Agents Playground).

Run from the repository root:  uv run --project server --extra agent server/scripts/dev_token.py
Open https://agents-playground.livekit.io, choose "Manual", paste the URL and the token.
"""

import json
import sys
from uuid import uuid4

from livekit import api

from mockint.application.session_naming import room_name
from mockint.config import Settings


def main() -> None:
    settings = Settings()
    room = room_name(uuid4())
    metadata = settings.dev_session_config if "--with-config" in sys.argv else ""
    token = (
        api.AccessToken(settings.livekit_api_key, settings.livekit_api_secret.get_secret_value())
        .with_identity("candidate")
        .with_name("Candidate")
        .with_grants(api.VideoGrants(room_join=True, room=room, room_create=True))
        .with_room_config(api.RoomConfiguration(name=room, metadata=metadata))
        .to_jwt()
    )
    print(json.dumps({"url": settings.livekit_public_url, "room": room, "token": token}, indent=2))


if __name__ == "__main__":
    main()
