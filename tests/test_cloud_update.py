from __future__ import annotations

import base64
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app import cloud_update, update_signing
from app.desktop_storage import DesktopStorage
from app.desktop_ui import DesktopApi, DesktopController
from app.version import APP_NAME, LEGACY_APP_NAME


class CloudUpdateTests(unittest.TestCase):
    def setUp(self):
        self.key = Ed25519PrivateKey.generate()
        public_key = base64.b64encode(self.key.public_key().public_bytes_raw()).decode("ascii")
        self.enterContext(patch.object(update_signing, "load_trusted_keys", return_value={"test": public_key}))
        self.enterContext(patch.object(cloud_update, "APP_VERSION", "1.3.1"))

    def release(self, version="1.10.0", name=LEGACY_APP_NAME, url=None):
        now = datetime.now(timezone.utc)
        payload = {
            "schema_version": 1,
            "product_name": name,
            "version": version,
            "filename": f"{name}_V{version}_Setup.exe",
            "sha256": "b" * 64,
            "size": 123,
            "published_at": (now - timedelta(hours=1)).isoformat(),
            "expires_at": (now + timedelta(days=1)).isoformat(),
            "notes": "示例更新",
            "download_url": url or cloud_update.setup_url(version),
        }
        signature = self.key.sign(update_signing.canonical_payload(payload))
        return {"payload": payload, "key_id": "test", "signature": base64.b64encode(signature).decode("ascii")}

    def set_response(self, envelope):
        return patch.object(cloud_update, "_fetch_manifest", return_value=json.dumps(envelope).encode())

    def test_new_signed_release_and_browser_action(self):
        profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        api = DesktopApi(DesktopController(DesktopStorage(profile)))
        newer = self.release()
        with self.set_response(newer), patch("app.desktop_ui.os.startfile") as start:
            self.assertFalse(api.dispatch("open_update_download", {"url": "https://example.com/"})["ok"])
            self.assertEqual(api.dispatch("check_update")["update"], {
                "version": "1.10.0", "notes": "示例更新", "remote": True,
            })
            self.assertTrue(api.dispatch("open_update_download", {"url": "https://example.com/"})["ok"])
            start.assert_called_once_with(cloud_update.setup_url("1.10.0"))

    def test_same_and_older_releases_do_not_offer_an_update(self):
        for version in ("1.3.1", "1.3.0"):
            with self.subTest(version=version), self.set_response(self.release(version)):
                self.assertIsNone(cloud_update.check_for_update())

    def test_rebrand_keeps_existing_update_channel_identity(self):
        version = "1.3.4"
        release = self.release(version)
        payload = release["payload"]
        self.assertEqual(payload["product_name"], "差一点")
        self.assertEqual(payload["filename"], "差一点_V1.3.4_Setup.exe")
        self.assertTrue(payload["download_url"].endswith("/1.3.4/%E5%B7%AE%E4%B8%80%E7%82%B9_V1.3.4_Setup.exe"))
        with self.set_response(release):
            self.assertEqual(cloud_update.check_for_update(), release)
        with self.set_response(self.release(version, name=APP_NAME)):
            with self.assertRaises(cloud_update.UpdateCheckError):
                cloud_update.check_for_update()

    def test_update_check_does_not_block_reimbursement_actions(self):
        profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        controller = DesktopController(DesktopStorage(profile))
        api = DesktopApi(controller)
        release = self.release()

        def fetch_while_editing():
            reply = api.dispatch("patch", {"reason": "产品交流"})
            self.assertTrue(reply["ok"], reply.get("message"))
            return json.dumps(release).encode()

        with patch.object(cloud_update, "_fetch_manifest", side_effect=fetch_while_editing):
            reply = api.dispatch("check_update")
        self.assertTrue(reply["ok"], reply.get("message"))
        self.assertEqual(reply["update"]["version"], "1.10.0")
        self.assertNotIn("state", reply)
        self.assertEqual(api.dispatch("state")["state"]["case"]["reason"], "产品交流")

    def test_other_product_and_offsite_download_are_rejected(self):
        for release in (self.release(name="差旅报销助手"), self.release(url="https://example.com/installer.exe")):
            with self.subTest(release=release["payload"]), self.set_response(release):
                with self.assertRaises(cloud_update.UpdateCheckError):
                    cloud_update.check_for_update()

    def test_changed_payload_never_uses_legacy_fallback(self):
        release = self.release()
        release["payload"]["notes"] = "未签名的修改"
        with self.set_response(release), patch.object(cloud_update, "_confirm_legacy_release") as fallback:
            with self.assertRaises(cloud_update.UpdateCheckError):
                cloud_update.check_for_update()
            fallback.assert_not_called()

    def test_missing_manifest_requires_existing_legacy_installer(self):
        response = MagicMock()
        response.__enter__.return_value = response
        response.status = 200
        response.headers = {"Content-Length": "123", "x-cos-meta-sha256": "a" * 64}
        manifest_url = f"{cloud_update.RELEASE_URL}/latest.json"
        missing = HTTPError(manifest_url, 404, "Not Found", None, None)
        with patch.object(cloud_update, "_open", side_effect=[missing, response]) as open_release:
            self.assertIsNone(cloud_update.check_for_update())
            open_release.assert_called_with(cloud_update.setup_url("1.3.0"), method="HEAD")
        with patch.object(cloud_update, "_open", side_effect=[missing, missing]):
            with self.assertRaises(cloud_update.UpdateCheckError):
                cloud_update.check_for_update()

    def test_cos_stage_and_promote_and_av_packet_generation(self):
        import hashlib
        import io
        import sys
        packaging_dir = str(Path(__file__).resolve().parents[1] / "packaging")
        if packaging_dir not in sys.path:
            sys.path.insert(0, packaging_dir)
        import codesign_helper  # noqa: E402
        import publish_cos_release  # noqa: E402

        class _Err(Exception):
            def __init__(self, code):
                self.code = code
            def get_status_code(self):
                return self.code

        class _FakeCos:
            def __init__(self):
                self.objects = {}
                self.meta = {}
                self.puts = []
            def get_object(self, *, Bucket, Key):
                if Key not in self.objects:
                    raise _Err(404)
                return {"Body": SimpleBody(self.objects[Key])}
            def head_object(self, *, Bucket, Key):
                if Key not in self.objects:
                    raise _Err(404)
                return dict(self.meta[Key])
            def put_object(self, **kwargs):
                key = kwargs["Key"]
                self.puts.append(key)
                data = kwargs["Body"].read()
                self.objects[key] = data
                self.meta[key] = {"Content-Length": str(len(data)), **kwargs["Metadata"]}
                return {}

        class SimpleBody:
            def __init__(self, data):
                self.data = data
            def get_raw_stream(self):
                return io.BytesIO(self.data)

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        setup = root / f"{APP_NAME}_V1.3.5_Setup.exe"
        setup.write_bytes(b"chayidian staged test binary")
        checksum = root / f"{APP_NAME}_V1.3.5_SHA256.txt"
        sha = hashlib.sha256(setup.read_bytes()).hexdigest().upper()
        checksum.write_text(f"{sha}  {setup.name}\n", encoding="utf-8")
        html = root / "download.html"
        html.write_text("<html>ok</html>", encoding="utf-8")
        latest = root / "latest.json"
        latest.write_text(json.dumps(self.release("1.3.5")), encoding="utf-8")

        client = _FakeCos()
        with self.assertRaisesRegex(publish_cos_release.ReleasePublishError, "--stage-only"):
            publish_cos_release._upload_to_cos(
                credentials=None, version="1.3.5", setup=setup, checksum_file=checksum,
                download_html=html, latest_json=latest, sha256_upper=sha,
                promote_only=True, client=client, public_verify=lambda *_a: None,
            )

        staged = publish_cos_release._upload_to_cos(
            credentials=None, version="1.3.5", setup=setup, checksum_file=checksum,
            download_html=html, latest_json=latest, sha256_upper=sha,
            stage_only=True, client=client, public_verify=lambda *_a: None,
        )
        self.assertEqual(len(staged), 3)
        self.assertNotIn("releases/chayidian/latest.json", client.objects)
        self.assertNotIn("releases/chayidian/download.html", client.objects)

        client.puts.clear()
        promoted = publish_cos_release._upload_to_cos(
            credentials=None, version="1.3.5", setup=setup, checksum_file=checksum,
            download_html=html, latest_json=latest, sha256_upper=sha,
            promote_only=True, client=client, public_verify=lambda *_a: None,
        )
        self.assertEqual(client.puts, ["releases/chayidian/download.html", "releases/chayidian/latest.json"])
        self.assertEqual(promoted, ["releases/chayidian/download.html", "releases/chayidian/latest.json"])

        text = publish_cos_release.render_whitelist_submission(
            version="1.3.5", setup_name=setup.name, size_bytes=setup.stat().st_size,
            md5=hashlib.md5(setup.read_bytes()).hexdigest().upper(), sha256=sha,
            download_url=cloud_update.setup_url("1.3.5"), repo_url="https://github.com/example/chayidian",
            signer_status="Valid", signer_subject="CN=Example",
        )
        self.assertIn("open.soft.360.cn/report.php", text)
        self.assertIn(hashlib.md5(setup.read_bytes()).hexdigest().upper(), text)
        with self.assertRaisesRegex(codesign_helper.CodeSignError, "未配置"):
            codesign_helper.sign_file(setup)

    def test_render_download_page_supports_custom_domain_and_leaves_no_placeholders(self):
        import sys
        packaging_dir = str(Path(__file__).resolve().parents[1] / "packaging")
        if packaging_dir not in sys.path:
            sys.path.insert(0, packaging_dir)
        import publish_cos_release  # noqa: E402

        template = Path(__file__).resolve().parents[1] / "packaging" / "download_page_template.html"
        custom_url = publish_cos_release._public_setup_url("1.3.6", "https://chayidian.example.com/")
        self.assertEqual(
            custom_url,
            "https://chayidian.example.com/releases/chayidian/1.3.6/%E5%B7%AE%E4%B8%80%E7%82%B9_V1.3.6_Setup.exe",
        )
        rendered = publish_cos_release.render_download_page(
            template,
            version="1.3.6",
            filename="差1点_V1.3.6_Setup.exe",
            download_url=custom_url,
            sha256="ABCD1234",
            size_bytes=145 * 1024 * 1024,
            repo_url="https://github.com/riverliu1989-commits/chayidian",
            contact_qr_data_uri="data:image/png;base64,AAAA",
        )
        self.assertIn("V1.3.6", rendered)
        self.assertIn("约 145 MB", rendered)
        self.assertIn(custom_url, rendered)
        self.assertIn("https://github.com/riverliu1989-commits/chayidian/blob/main/PRIVACY.md", rendered)
        self.assertIn("Microsoft Store", rendered)
        self.assertIn("GitHub Actions", rendered)
        self.assertNotIn("SignPath Foundation", rendered)
        self.assertIn("data:image/png;base64,AAAA", rendered)
        self.assertNotRegex(rendered, r"__[A-Z0-9_]+__")

    def test_msix_packaged_app_skips_external_cos_update_check(self):
        with patch.object(cloud_update, "is_msix_packaged", return_value=True), patch.object(
            cloud_update, "_fetch_manifest", side_effect=AssertionError("MSIX build must not poll COS updates")
        ):
            self.assertIsNone(cloud_update.check_for_update())
