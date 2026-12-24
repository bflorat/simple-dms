import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from integration.mail_tls import Certificates
from simple_dms.kube import KubeError, SecretWriter

PATH = "/api/v1/namespaces/dms/secrets/simple-dms-active"
FILES = {"config.toml": b"secret-content", "final.pdf": b"%PDF\xff", "final.check": b"{}"}


class Api:
    def __init__(self, certificates):
        self.secret = {
            "kind": "Secret",
            "metadata": {"name": "simple-dms-active", "resourceVersion": "7"},
            "type": "Opaque",
        }
        self.requests = []
        self.status = {"GET": 200, "PUT": 200}
        self.reply = None
        api = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self):
                size = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(size)
                api.requests.append((self.command, self.path, dict(self.headers), body))
                if self.command == "PUT" and api.status["PUT"] == 200:
                    api.secret = json.loads(body)
                content = json.dumps(api.secret).encode() if api.reply is None else api.reply
                self.send_response(api.status[self.command])
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            do_GET = do_PUT = _answer

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.server.socket = certificates.server_context().wrap_socket(
            self.server.socket, server_side=True, do_handshake_on_connect=False
        )
        self.server.handle_error = lambda *_: None
        threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        ).start()


@pytest.fixture(scope="module")
def certificates():
    return Certificates()


@pytest.fixture
def api(certificates):
    api = Api(certificates)
    yield api
    api.server.shutdown()
    api.server.server_close()


@pytest.fixture
def account(tmp_path, certificates):
    (tmp_path / "token").write_text("the-token\n")
    (tmp_path / "namespace").write_text("dms")
    certificates.ca.cert_pem.write_to_path(tmp_path / "ca.crt")
    return tmp_path


def writer(api, account):
    environment = {
        "KUBERNETES_SERVICE_HOST": "localhost",
        "KUBERNETES_SERVICE_PORT": str(api.server.server_port),
    }
    return SecretWriter(environment, account, timeout=2)


def test_the_three_files_are_saved(api, account):
    api.secret["data"] = {"old": "b2xk"}
    writer(api, account).save(FILES)
    [get, put] = api.requests
    assert (get[0], get[1]) == ("GET", PATH)
    assert (put[0], put[1]) == ("PUT", PATH)
    assert get[2]["Authorization"] == put[2]["Authorization"] == "Bearer the-token"
    assert api.secret["metadata"]["resourceVersion"] == "7"
    saved = {name: base64.b64decode(value) for name, value in api.secret["data"].items()}
    assert saved == FILES


@pytest.mark.parametrize("method", ["GET", "PUT"])
@pytest.mark.parametrize("status", [403, 404, 409, 500])
def test_refusals_are_errors(api, account, method, status):
    api.status[method] = status
    with pytest.raises(KubeError) as error:
        writer(api, account).save(FILES)
    assert str(status) in str(error.value)


@pytest.mark.parametrize("reply", [b"", b"[]", b"\xff"])
def test_incomprehensible_replies_are_errors(api, account, reply):
    api.reply = reply
    with pytest.raises(KubeError):
        writer(api, account).save(FILES)


def test_an_unreachable_api_is_an_error(api, account):
    target = writer(api, account)
    target.environment["KUBERNETES_SERVICE_PORT"] = "1"
    with pytest.raises(KubeError):
        target.save(FILES)


def test_the_certificate_is_verified(api, account):
    Certificates().ca.cert_pem.write_to_path(account / "ca.crt")
    with pytest.raises(KubeError):
        writer(api, account).save(FILES)
    assert api.requests == []


def test_outside_a_cluster(tmp_path):
    with pytest.raises(KubeError, match="cluster"):
        SecretWriter({}, tmp_path).save(FILES)


def test_missing_credentials(api, tmp_path):
    with pytest.raises(KubeError):
        writer(api, tmp_path).save(FILES)


def test_errors_contain_no_secret(api, account):
    api.status["PUT"] = 500
    api.reply = json.dumps(api.secret).encode()
    with pytest.raises(KubeError) as error:
        writer(api, account).save(FILES)
    for secret in ("the-token", "secret-content", base64.b64encode(b"secret-content").decode()):
        assert secret not in str(error.value)


def test_proxy_settings_are_ignored(api, account, monkeypatch):
    monkeypatch.setenv("https_proxy", "http://127.0.0.1:1")
    writer(api, account).save(FILES)
    assert len(api.requests) == 2
