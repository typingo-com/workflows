import base64
import json
import os
import stat
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / ".github/actions/registry-login/login.sh"
AUTH = base64.b64encode(b"short-lived:short-lived").decode()


class RegistryLoginTest(unittest.TestCase):
    def setUp(self):
        self.requests = requests = []
        self.status = 200
        self.body = {"auths": {"registry.digitalocean.com": {"auth": AUTH}}}
        case = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append((self.path, self.headers.get("Authorization")))
                self.send_response(case.status)
                self.end_headers()
                self.wfile.write(json.dumps(case.body).encode())

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.config = Path(directory.name) / "docker" / "config.json"

    def login(self, token="secret-token"):
        return subprocess.run(
            ["bash", str(SCRIPT)], capture_output=True, text=True, timeout=30,
            env={"PATH": os.environ["PATH"], "HOME": str(self.config.parent.parent), "DO_TOKEN": token,
                 "DOCKER_CONFIG": str(self.config.parent),
                 "DO_API_URL": f"http://127.0.0.1:{self.server.server_port}"},
        )

    def write_config(self, content):
        self.config.parent.mkdir()
        self.config.write_text(json.dumps(content))

    def test_asks_for_short_read_only_credentials(self):
        result = self.login()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.requests, [
            ("/v2/registry/docker-credentials?expiry_seconds=3600&read_write=false", "Bearer secret-token"),
        ])
        self.assertEqual(json.loads(self.config.read_text())["auths"]["registry.digitalocean.com"]["auth"], AUTH)

    def test_keeps_logins_to_other_registries(self):
        self.write_config({"auths": {"ghcr.io": {"auth": "x"}}, "currentContext": "default"})
        self.assertEqual(self.login().returncode, 0)
        config = json.loads(self.config.read_text())
        self.assertEqual(set(config["auths"]), {"ghcr.io", "registry.digitalocean.com"})
        self.assertEqual(config["currentContext"], "default")
        self.assertEqual(stat.S_IMODE(self.config.stat().st_mode), 0o600)

    def test_refused_token_is_a_clear_error(self):
        self.write_config({"auths": {}})
        self.status, self.body = 401, {"id": "unauthorized"}
        result = self.login()
        self.assertEqual(result.returncode, 1)
        self.assertIn("DigitalOcean token", result.stdout + result.stderr)
        self.assertEqual(json.loads(self.config.read_text()), {"auths": {}})

    def test_answer_without_credentials_is_an_error(self):
        self.body = {"auths": {}}
        self.assertEqual(self.login().returncode, 1)
        self.assertFalse(self.config.exists())

    def test_empty_token_is_a_clear_error(self):
        result = self.login(token="")
        self.assertEqual(result.returncode, 1)
        self.assertIn("DigitalOcean token", result.stdout + result.stderr)
        self.assertEqual(self.requests, [])

    def test_token_is_never_printed(self):
        result = self.login()
        # GitHub consumes the ::add-mask:: command, it does not show it in the log.
        printed = "\n".join(line for line in (result.stdout + result.stderr).splitlines()
                            if not line.startswith("::add-mask::"))
        self.assertNotIn("secret-token", printed)
        self.assertNotIn(AUTH, printed)


if __name__ == "__main__":
    unittest.main()
