"""Run with: python -m unittest discover lambda/freshprints-upload (no dependencies or AWS access needed)."""
import json
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.modules.setdefault("boto3", MagicMock())
sys.modules.setdefault("requests", MagicMock())
import app  # noqa: E402

VALID = {
    "fileName": "art.pdf", "fileType": "application/pdf", "firstName": "A", "lastName": "B",
    "company": "Co", "email": "a@b.com", "phone": "(619) 555-0100", "quantity": "500",
    "size": "4x6", "extraNotes": "", "recaptchaToken": "tok",
}


class UploadTest(unittest.TestCase):
    def post(self, captcha=True, raw=None, **changes):
        body = raw if raw is not None else {**VALID, **changes}
        with patch.object(app, "verify_recaptcha", return_value=captcha) as self.verify, \
                patch.object(app, "send_email") as self.email, \
                patch.object(app, "s3_client") as self.s3, patch("builtins.print"):
            self.s3.generate_presigned_url.return_value = "https://signed"
            res = app.lambda_handler({"body": json.dumps(body)}, None)
        return res["statusCode"], json.loads(res["body"])

    def assert_rejected(self, result, status, code):
        self.assertEqual((result[0], result[1]["code"]), (status, code))
        self.email.assert_not_called()
        self.s3.generate_presigned_url.assert_not_called()

    def test_valid_upload(self):
        status, body = self.post()
        self.assertEqual((status, body["uploadUrl"]), (200, "https://signed"))
        self.assertTrue(body["fileKey"].endswith(".pdf"))
        self.assertEqual(self.email.call_args.args[2:],
                         ("A", "B", "Co", "a@b.com", "(619) 555-0100", "500", "4x6"))

    def test_page_cached_before_honeypot_still_works(self):
        self.assertEqual(self.post(raw={k: v for k, v in VALID.items() if k != "extraNotes"})[0], 200)

    def test_failed_captcha(self):
        self.assert_rejected(self.post(captcha=False), 403, "captcha_failed")

    def test_honeypot(self):
        self.assert_rejected(self.post(extraNotes="buy now"), 400, "invalid_request")

    def test_bad_input(self):
        for change in [{k: " "} for k in app.REQUIRED_FIELDS] + [
            {"fileName": ""}, {"fileType": "text/html"}, {"fileType": None}, {"email": "nope"}]:
            with self.subTest(change):
                self.assert_rejected(self.post(**change), 400, "invalid_request")

    def test_non_object_body(self):
        self.assert_rejected(self.post(raw=[1]), 400, "invalid_request")

    def test_unexpected_extension_is_replaced(self):
        self.assertTrue(self.post(fileName="x.html")[1]["fileKey"].endswith(".pdf"))

    def test_generate_link_needs_no_captcha(self):
        self.assertEqual(self.post(captcha=False, raw={"action": "generate_link", "fileKey": "k", "type": "view"}),
                         (200, {"url": "https://signed"}))

    def test_missing_token_fails_verification(self):
        with patch("builtins.print"):
            self.assertFalse(app.verify_recaptcha(""))


if __name__ == "__main__":
    unittest.main()
