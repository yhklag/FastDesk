import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PIL import Image

import localview


class LocalViewTest(unittest.TestCase):
    def setUp(self):
        self.image = Image.new("RGB", (48, 48), "white")
        self.image.putpixel((0, 0), (0, 0, 0))

    def test_uniform_frame_needs_no_model(self):
        with localview.LocalView() as views, patch.object(views, "_start") as start:
            self.assertEqual(views.classify(Image.new("RGB", (80, 80))), "blank")
            start.assert_not_called()

    def test_model_path_and_size(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            manifest = root / "manifests/registry.ollama.ai/library/qwen3-vl/8b"
            manifest.parent.mkdir(parents=True)
            digest = "a" * 64
            blob = root / "blobs" / ("sha256-" + digest)
            blob.parent.mkdir()
            blob.write_bytes(b"gguf")
            layer = dict(mediaType="application/vnd.ollama.image.model", digest="sha256:" + digest, size=4)
            manifest.write_text(json.dumps(dict(layers=[layer])), "utf8")
            self.assertEqual(localview._weights(root), blob)
            for change in (dict(digest="sha256:../other"), dict(size=5)):
                manifest.write_text(json.dumps(dict(layers=[{**layer, **change}])), "utf8")
                with self.assertRaises(ValueError):
                    localview._weights(root)

    def test_other_listener_receives_no_payload(self):
        with localview.LocalView() as views, patch("localview.http.client.HTTPConnection") as client:
            views._proc = Mock()
            views._proc.poll.return_value = None
            views._port = 1234
            conn = client.return_value
            server = ("127.0.0.1", 1234)
            peer = ("127.0.0.1", 5678)
            conn.sock.getpeername.return_value = server
            conn.sock.getsockname.return_value = peer
            listener = SimpleNamespace(laddr=server, raddr=(), status="LISTEN")
            accepted = SimpleNamespace(laddr=server, raddr=peer, status="ESTABLISHED")
            with patch("localview.psutil.Process") as process:
                for conns in ([], [listener], [accepted]):
                    process.return_value.net_connections.return_value = conns
                    with self.assertRaisesRegex(RuntimeError, "Unverified"):
                        views._request(time.monotonic() + 2, {"image": "private"})
                conn.request.assert_not_called()
                process.return_value.net_connections.return_value = [listener, accepted]
                localview._verify_socket(views._proc, conn.sock)

    def test_unexpected_content_fails_and_stops_server(self):
        with localview.LocalView() as views:
            proc = views._proc = Mock()
            with patch.object(views, "_request", return_value={"choices": [{"message": {"content": "click"}}]}):
                with self.assertRaises(ValueError):
                    views.classify(self.image)
            proc.kill.assert_called_once()
            proc.wait.assert_called_once()
            self.assertIsNone(views._proc)

    def test_deadline_kills_only_owned_server(self):
        proc = Mock()
        done = localview.threading.Event()
        proc.kill.side_effect = done.set
        with self.assertRaises(TimeoutError), localview._limit(proc, time.monotonic() + .02):
            self.assertTrue(done.wait(1))

    @unittest.skipUnless(os.name == "nt", "Windows child process flags")
    def test_private_offline_child_without_secrets(self):
        with (localview.LocalView() as views, patch("localview._weights", return_value=Path("model")),
              patch("localview._server", return_value=Path("llama-server.exe")),
              patch("localview.subprocess.Popen") as launch, patch.dict(os.environ, TEST_API_KEY="unused"),
              patch.object(views, "_request", return_value={"status": "ok"})):
            launch.return_value.poll.return_value = None
            views._start()
            argv = launch.call_args.args[0]
            self.assertNotIn("TEST_API_KEY", launch.call_args.kwargs["env"])
            self.assertIn("--offline", argv)
            self.assertIn("--no-webui", argv)
            self.assertEqual(argv[argv.index("--host") + 1], "127.0.0.1")
            self.assertEqual(argv[argv.index("--device") + 1], "none")
        launch.return_value.kill.assert_called_once()
