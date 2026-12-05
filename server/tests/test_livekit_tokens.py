import jwt

from mockint.bootstrap.livekit_tokens import LiveKitTokenIssuer
from mockint.domain.session import SessionConfig


def test_candidate_token_allows_readiness_attributes_in_its_room() -> None:
    issuer = LiveKitTokenIssuer(api_key="dev", api_secret="s" * 40, public_url="ws://localhost")
    token = issuer.issue(
        room="interview-test",
        config=SessionConfig(
            scope=["python"],
            tech_level="senior",
            language_level="B2",
            duration_min=15,
        ),
    )
    claims = jwt.decode(token, "s" * 40, algorithms=["HS256"], issuer="dev")
    assert claims["sub"] == "candidate"
    assert claims["video"]["room"] == "interview-test"
    assert claims["video"]["canUpdateOwnMetadata"] is True
