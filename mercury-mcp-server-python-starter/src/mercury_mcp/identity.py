"""Local RS256 profile, with a pinned verification key per deployment."""

import re
import time
from pathlib import Path

import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key

from .config import ServerConfig
from .context import TrustedCaller

FIELD = "mercury/identity"


def gateway_verifier(config: ServerConfig, path: Path):
    key = load_pem_public_key(path.read_bytes())
    if not isinstance(key, RSAPublicKey) or key.key_size < 2048:
        raise ValueError("Invalid gateway public key")

    def verify(request, name):
        if request is None or request.meta is None:
            return None
        token = (request.meta.model_extra or {}).get(FIELD)
        if not isinstance(token, str) or len(token) > 8192:
            return None
        try:
            result = jwt.decode_complete(
                token,
                key,
                algorithms=["RS256"],
                audience=config.name,
                issuer=config.gateway_service_id,
                options={"strict_aud": True, "require": ["exp", "iat", "iss", "aud"]},
            )
            if result["header"] != {"alg": "RS256", "typ": "mercury-call+jwt"}:
                return None
            c = result["payload"]
            if any(
                type(c[k]) is not int or not 0 < c[k] < 2**63 for k in ("iat", "exp", "policyVersion")
            ):
                return None
            if not c["iat"] <= time.time() < c["exp"] <= c["iat"] + 30:
                return None
            if (c["environment"], c["namespace"], c["serverId"], c["toolName"]) != (
                config.environment,
                config.namespace,
                config.name,
                name,
            ):
                return None
            for field in (
                "traceId",
                "requestId",
                "applicationId",
                "iss",
                "environment",
                "namespace",
                "serverId",
                "toolName",
            ):
                if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", c[field]):
                    return None
            if c["kind"] == "USER":
                for field in ("userId", "departmentId"):
                    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", c[field]):
                        return None
                roles = c["roles"]
                if not isinstance(roles, list) or len(set(roles)) != len(roles):
                    return None
            elif c["kind"] != "APPLICATION" or {"roles", "userId", "departmentId"} & c.keys():
                return None
            return TrustedCaller(
                service_id=c["iss"],
                application_id=c["applicationId"],
                user_id=c.get("userId"),
                department_id=c.get("departmentId"),
                roles=frozenset(c.get("roles", [])),
                trace_id=c["traceId"],
                parent_request_id=c["requestId"],
                policy_version=c["policyVersion"],
            )
        except (jwt.InvalidTokenError, KeyError, TypeError, ValueError):
            return None

    return verify
