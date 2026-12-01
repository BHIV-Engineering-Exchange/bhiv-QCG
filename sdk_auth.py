"""
sdk_auth.py — SDK Authentication Helpers

Provides SDK-side authentication header construction and response
signature verification. Works with any TrustProvider implementation
and supports Insight Constitutional Runtime (ICR) Bearer execution-token
authentication (Option A, EXT-QCG-01).

RESPONSIBILITY BOUNDARY
-----------------------
SDKAuthenticator OWNS:
    - Building authentication headers for outgoing requests
      (asymmetric X-Service-* headers + optional Authorization: Bearer <token>)
    - Verifying response signatures from servers

SDKAuthenticator does NOT OWN:
    - Trust provider implementation   → quantum_trust_provider.py
    - Certificate management          → service_identity.py
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any, Dict, Optional

import config
from quantum_trust_provider import TrustProvider, ClassicalTrustProvider, KeyPairResult

logger = logging.getLogger("tantra.platform.sdk.auth")


class SDKAuthenticator:
    """
    SDK-side authentication for outgoing requests and incoming responses.

    Uses a TrustProvider for all cryptographic operations, ensuring
    that trust level migration (classical → PQ → hybrid) requires
    no code changes in the SDK consumer.

    Also supports ICR Bearer execution-token authentication via an explicit
    ``execution_token`` constructor parameter or the ``INSIGHT_EXECUTION_TOKEN``
    environment variable.
    """

    def __init__(
        self,
        service_id: str,
        trust_provider: TrustProvider = None,
        execution_token: Optional[str] = None,
    ):
        self.service_id = service_id
        self._provider = trust_provider or ClassicalTrustProvider()
        self._keypair: Optional[KeyPairResult] = None
        self._execution_token: Optional[str] = (
            execution_token.strip() if isinstance(execution_token, str) and execution_token.strip() else None
        )

    def initialise(self):
        """Generate the SDK's own identity keypair."""
        self._keypair = self._provider.generate_key_pair()

    @property
    def execution_token(self) -> str:
        """Resolve configured execution token (explicit param > env > config)."""
        if self._execution_token:
            return self._execution_token
        env_token = os.environ.get("INSIGHT_EXECUTION_TOKEN", "")
        if env_token.strip():
            return env_token.strip()
        return getattr(config, "INSIGHT_EXECUTION_TOKEN", "").strip()

    def set_execution_token(self, token: Optional[str]) -> None:
        """Update or clear the execution token at runtime."""
        self._execution_token = token.strip() if isinstance(token, str) and token.strip() else None

    @staticmethod
    def _format_bearer(token: str) -> str:
        cleaned = token.strip()
        if cleaned.lower().startswith("bearer "):
            cleaned = cleaned[7:].strip()
        return f"Bearer {cleaned}"

    def build_bearer_header(self, execution_token: Optional[str] = None) -> Dict[str, str]:
        """Return Authorization Bearer header dict if an execution token is configured."""
        token = (
            execution_token.strip()
            if isinstance(execution_token, str) and execution_token.strip()
            else self.execution_token
        )
        if not token:
            return {}
        return {"Authorization": self._format_bearer(token)}

    @property
    def public_key(self) -> bytes:
        if not self._keypair:
            self.initialise()
        return self._keypair.public_key

    @property
    def public_key_hex(self) -> str:
        return self.public_key.hex()

    def build_auth_headers(
        self,
        request_payload: dict,
        execution_token: Optional[str] = None,
    ) -> Dict[str, str]:
        """
        Build authentication headers for an outgoing request.

        Returns headers:
        - X-Service-ID: the SDK's service identity
        - X-Service-Signature: signature over the request payload
        - X-Service-PublicKey: hex-encoded public key
        - X-Trust-Level: current trust level
        - Authorization: Bearer <token> (when execution_token or INSIGHT_EXECUTION_TOKEN is set)
        """
        if not request_payload or not isinstance(request_payload, dict):
            logger.warning("build_auth_headers called with empty or non-dict payload")
            request_payload = {}

        if not self._keypair:
            self.initialise()

        payload_bytes = json.dumps(request_payload, sort_keys=True, default=str).encode()
        signature = self._provider.sign(payload_bytes, self._keypair.private_key_handle)

        headers = {
            "X-Service-ID": self.service_id,
            "X-Service-Signature": signature.hex(),
            "X-Service-PublicKey": self._keypair.public_key.hex(),
            "X-Trust-Level": self._provider.trust_level(),
        }
        headers.update(self.build_bearer_header(execution_token=execution_token))
        return headers

    def verify_response_signature(
        self,
        response_body: dict,
        signature_hex: str,
        server_public_key_hex: str,
    ) -> bool:
        """
        Verify a response signature from a server.

        Returns True if the server's signature over the response
        body is valid for the given public key.
        """
        try:
            if not signature_hex or not server_public_key_hex:
                logger.warning("verify_response_signature called with empty signature or public key")
                return False
            response_bytes = json.dumps(response_body, sort_keys=True, default=str).encode()
            signature = bytes.fromhex(signature_hex)
            server_pub = bytes.fromhex(server_public_key_hex)
            return self._provider.verify(response_bytes, signature, server_pub)
        except Exception as e:
            logger.warning(f"Response signature verification failed: {type(e).__name__}: {e}")
            return False

    def sign_payload(self, payload: dict) -> str:
        """Sign a payload and return the hex-encoded signature."""
        if not self._keypair:
            self.initialise()
        payload_bytes = json.dumps(payload, sort_keys=True, default=str).encode()
        sig = self._provider.sign(payload_bytes, self._keypair.private_key_handle)
        return sig.hex()
