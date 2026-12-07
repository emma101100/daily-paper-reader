import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from llm import LLMClient


class LlmBaseUrlTest(unittest.TestCase):
    def _mock_response(self):
        resp = MagicMock()
        resp.raise_for_status.return_value = None
        resp.json.return_value = {
            "choices": [
                {
                    "message": {
                        "content": "ok",
                    }
                }
            ],
            "usage": {
                "prompt_tokens": 1,
                "completion_tokens": 1,
                "total_tokens": 2,
            },
        }
        return resp

    @patch("llm.requests.post")
    def test_chat_auth_error_fails_without_retrying_other_bases(self, mock_post):
        resp = MagicMock()
        resp.status_code = 401
        resp.json.return_value = {
            "error": {
                "message": "Authentication Fails, Your api key is invalid",
                "type": "authentication_error",
            }
        }
        err = Exception("401 Client Error: Authorization Required")
        err.response = resp
        resp.raise_for_status.side_effect = err
        mock_post.return_value = resp

        client = LLMClient(
            api_key="bad-key",
            model="deepseek-v4-flash",
            base_url="https://api.deepseek.com,https://fallback.invalid",
        )

        with self.assertRaises(Exception):
            client.chat([{"role": "user", "content": "hello"}])

        self.assertEqual(mock_post.call_count, 1)

    @patch("llm.requests.post")
    def test_chat_appends_v1_when_base_is_root(self, mock_post):
        mock_post.return_value = self._mock_response()
        client = LLMClient(
            api_key="test-key",
            model="gpt-4.1-mini",
            base_url="https://api.openai.com",
        )

        client.chat([{"role": "user", "content": "hello"}])

        self.assertEqual(
            mock_post.call_args.args[0],
            "https://api.openai.com/v1/chat/completions",
        )

    @patch("llm.requests.post")
    def test_chat_keeps_versioned_base(self, mock_post):
        mock_post.return_value = self._mock_response()
        client = LLMClient(
            api_key="test-key",
            model="gpt-4.1-mini",
            base_url="https://api.openai.com/v1",
        )

        client.chat([{"role": "user", "content": "hello"}])

        self.assertEqual(
            mock_post.call_args.args[0],
            "https://api.openai.com/v1/chat/completions",
        )

    @patch("llm.requests.post")
    def test_chat_uses_full_endpoint_directly(self, mock_post):
        mock_post.return_value = self._mock_response()
        client = LLMClient(
            api_key="test-key",
            model="gpt-4.1-mini",
            base_url="https://api.openai.com/v1/chat/completions",
        )

        client.chat([{"role": "user", "content": "hello"}])

        self.assertEqual(
            mock_post.call_args.args[0],
            "https://api.openai.com/v1/chat/completions",
        )

    @patch("llm.requests.post")
    def test_chat_402_and_single_base_404_fail_fast_without_retrying(self, mock_post):
        for status_code, body in (
            (402, '{"error":{"message":"Insufficient Balance"}}'),
            (404, '{"error":{"message":"model_not_found"}}'),
        ):
            with self.subTest(status_code=status_code):
                mock_post.reset_mock()
                resp = MagicMock()
                resp.status_code = status_code
                resp.text = body
                resp.json.side_effect = ValueError("plain")
                err = Exception(f"{status_code} Client Error")
                err.response = resp
                resp.raise_for_status.side_effect = err
                mock_post.return_value = resp

                client = LLMClient(
                    api_key="test-key",
                    model="invalid-model",
                    base_url="https://api.deepseek.com",
                )
                with self.assertRaises(Exception):
                    client.chat([{"role": "user", "content": "hello"}])

                self.assertEqual(mock_post.call_count, 1)

    @patch.dict("llm.os.environ", {"DPR_LLM_MIN_INTERVAL_SECONDS": "0"}, clear=False)
    @patch("llm.requests.post")
    def test_chat_supports_gemini_openai_base_and_sanitizes_payload(self, mock_post):
        mock_post.return_value = self._mock_response()
        client = LLMClient(
            api_key="gemini-key",
            model="gemini-3.8-flash",
            base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        )
        client.kwargs["thinking"] = {"type": "disabled"}
        client.kwargs["presence_penalty"] = 0.2

        client.chat([{"role": "user", "content": "hello"}])

        self.assertEqual(
            mock_post.call_args.args[0],
            "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        )
        sent = mock_post.call_args.kwargs["json"]
        self.assertNotIn("thinking", sent)
        self.assertNotIn("frequency_penalty", sent)
        self.assertNotIn("presence_penalty", sent)
        self.assertEqual(sent["max_tokens"], 16384)

    @patch.dict("llm.os.environ", {"DPR_LLM_MIN_INTERVAL_SECONDS": "0"}, clear=False)
    @patch("llm.time.sleep")
    @patch("llm.requests.post")
    def test_chat_429_retries_with_backoff_and_succeeds(self, mock_post, mock_sleep):
        rate_resp = MagicMock()
        rate_resp.status_code = 429
        rate_resp.headers = {"Retry-After": "7"}
        rate_resp.text = '{"error":{"message":"Resource exhausted"}}'
        rate_resp.json.return_value = {"error": {"message": "Resource exhausted"}}
        err = Exception("429 Too Many Requests")
        err.response = rate_resp
        rate_resp.raise_for_status.side_effect = err

        mock_post.side_effect = [rate_resp, self._mock_response()]
        client = LLMClient(
            api_key="gemini-key",
            model="gemini-3.8-flash",
            base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        )

        result = client.chat([{"role": "user", "content": "hello"}])

        self.assertEqual(result["content"], "ok")
        self.assertEqual(mock_post.call_count, 2)
        mock_sleep.assert_called_once_with(7.0)


if __name__ == "__main__":
    unittest.main()
