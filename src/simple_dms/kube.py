"""Saves the last valid configuration in K8S_2 through the Kubernetes API.

This is the only use of the API, and the pod's service account can access only this Secret.
"""

import base64
import json
import ssl
from collections.abc import Mapping, MutableMapping
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPSHandler, ProxyHandler, Request, build_opener

from simple_dms.i18n import E_, N_

SECRET_NAME = "simple-dms-active"  # noqa: S105 - name of the object, not a secret
ACCOUNT = Path("/var/run/secrets/kubernetes.io/serviceaccount")


ANSWERED = E_("the Kubernetes API answered {code}")
CALL_FAILED = E_("the Kubernetes API failed: {error}")


class KubeError(Exception):
    """K8S_2 cannot be updated. The text contains no secret."""


class SecretWriter:
    def __init__(
        self,
        environment: MutableMapping[str, str] | Mapping[str, str],
        account: Path = ACCOUNT,
        timeout: float = 30.0,
    ):
        self.environment = dict(environment)
        self.account = account
        self.timeout = timeout

    def save(self, files: Mapping[str, bytes]) -> None:
        try:
            secret = self._request("GET")
            if not isinstance(secret, dict):
                raise KubeError(N_("the Kubernetes API sent an unexpected reply"))
            secret["data"] = {
                name: base64.b64encode(content).decode() for name, content in files.items()
            }
            self._request("PUT", json.dumps(secret).encode())
        except HTTPError as error:
            error.close()
            raise KubeError(ANSWERED.format(code=error.code)) from None
        except (HTTPException, OSError) as error:
            raise KubeError(CALL_FAILED.format(error=type(error).__name__)) from error
        except ValueError as error:
            raise KubeError(N_("the Kubernetes API sent an unexpected reply")) from error

    def _request(self, method: str, content: bytes | None = None) -> object:
        host = self.environment.get("KUBERNETES_SERVICE_HOST")
        if not host:
            raise KubeError(N_("the tool is not running in a cluster"))
        host = f"[{host}]" if ":" in host else host
        port = self.environment.get("KUBERNETES_SERVICE_PORT", "443")
        namespace = (self.account / "namespace").read_text().strip()
        request = Request(
            f"https://{host}:{port}/api/v1/namespaces/{namespace}/secrets/{SECRET_NAME}",
            data=content,
            method=method,
            headers={
                "Authorization": f"Bearer {(self.account / 'token').read_text().strip()}",
                "Content-Type": "application/json",
            },
        )
        context = ssl.create_default_context(cafile=self.account / "ca.crt")
        opener = build_opener(ProxyHandler({}), HTTPSHandler(context=context))
        with opener.open(request, timeout=self.timeout) as reply:
            return json.load(reply)
