"""Publish lock-screen-safe notifications for opted-in M.A.T.T. installations."""
import base64
import json
import logging
import time
import uuid


def compact_json(value):
    return json.dumps(value, separators=(",", ":")).encode()


def b64(value):
    return base64.urlsafe_b64encode(value).rstrip(b"=")


def notification_payload(row):
    messages = {
        "completed": "An AI reply is ready.",
        "failed": "An AI request needs your attention.",
        "interrupted": "Check the result of an AI request.",
    }
    return {
        "aps": {"alert": {"title": "M.A.T.T.", "body": messages[row["status"]]},
                "sound": "default", "thread-id": row["conversation"]},
        "conversation": row["conversation"],
        "job": row["job"],
    }


class ApplePush:
    def __init__(self, path, topic):
        import httpx
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec

        config = json.loads(path.read_text())
        self.team = config["team_id"]
        self.key_id = config["key_id"]
        self.host = {"production": "api.push.apple.com", "development": "api.sandbox.push.apple.com"}[
            config.get("environment", "production")
        ]
        self.key = serialization.load_pem_private_key((path.parent / config["private_key"]).read_bytes(), password=None)
        if not isinstance(self.key, ec.EllipticCurvePrivateKey) or not isinstance(self.key.curve, ec.SECP256R1):
            raise ValueError("An APNs P-256 key is required.")
        self.topic = topic
        self.http = httpx.Client(http2=True, timeout=6, trust_env=False)
        self.token = None
        self.issued = 0

    def authorization(self):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

        now = int(time.time())
        if not self.token or not 0 <= now - self.issued < 45 * 60:
            data = b".".join((b64(compact_json({"alg": "ES256", "kid": self.key_id})),
                              b64(compact_json({"iss": self.team, "iat": now}))))
            r, s = decode_dss_signature(self.key.sign(data, ec.ECDSA(hashes.SHA256())))
            self.token = (data + b"." + b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))).decode()
            self.issued = now
        return "bearer " + self.token

    def deliver(self, row):
        import httpx

        delivery_id = uuid.uuid5(uuid.NAMESPACE_URL, f'matt:{row["job"]}:{row["installation"]}')
        headers = {
            "authorization": self.authorization(), "apns-topic": self.topic, "apns-push-type": "alert",
            "apns-id": str(delivery_id), "apns-collapse-id": str(delivery_id),
            "apns-expiration": str(row["expires"]),
        }
        try:
            response = self.http.post(f"https://{self.host}/3/device/" + row["token"],
                                      headers=headers, json=notification_payload(row))
        except httpx.TransportError:
            return "retry"
        if response.status_code == 200:
            return "sent"
        if response.status_code == 410:
            return "unregistered"
        if response.status_code in (429, 500, 503):
            return "retry"
        logging.warning("M.A.T.T. alert rejected by APNs (HTTP %s)", response.status_code)
        return "failed"

    def close(self):
        self.http.close()
