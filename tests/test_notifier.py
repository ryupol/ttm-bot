import os
import tempfile
from unittest.mock import patch, MagicMock
from bot.notifier import Notifier


# ---------------------------------------------------------------------------
# send()
# ---------------------------------------------------------------------------

def test_send_calls_telegram_api():
    notifier = Notifier(token="fake_token", chat_id="123")
    with patch("bot.notifier.requests.post") as mock_post:
        mock_post.return_value = MagicMock(status_code=200)
        notifier.send("Worker 1 reached checkout!")
        mock_post.assert_called_once()
        assert "Worker 1 reached checkout!" in str(mock_post.call_args)


def test_send_disabled_does_not_call_api():
    notifier = Notifier(token=None, chat_id=None)
    with patch("bot.notifier.requests.post") as mock_post:
        notifier.send("test")
        mock_post.assert_not_called()


def test_send_network_failure_does_not_raise():
    notifier = Notifier(token="fake_token", chat_id="123")
    with patch("bot.notifier.requests.post", side_effect=Exception("network error")):
        notifier.send("test")  # must not raise


def test_send_uses_correct_endpoint_and_payload():
    notifier = Notifier(token="mytoken", chat_id="456")
    with patch("bot.notifier.requests.post") as mock_post:
        mock_post.return_value = MagicMock(status_code=200)
        notifier.send("hello")
        url, = mock_post.call_args.args
        assert "mytoken" in url
        assert mock_post.call_args.kwargs["json"]["chat_id"] == "456"
        assert mock_post.call_args.kwargs["json"]["text"] == "hello"


# ---------------------------------------------------------------------------
# send_photo()
# ---------------------------------------------------------------------------

def test_send_photo_calls_telegram_photo_api():
    notifier = Notifier(token="fake_token", chat_id="123")
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
        f.write(b"\x89PNG\r\n")
        tmp_path = f.name
    try:
        with patch("bot.notifier.requests.post") as mock_post:
            mock_post.return_value = MagicMock(status_code=200)
            notifier.send_photo(tmp_path, caption="Worker stuck")
            mock_post.assert_called_once()
            url, = mock_post.call_args.args
            assert "sendPhoto" in url
            assert mock_post.call_args.kwargs["data"]["chat_id"] == "123"
            assert "Worker stuck" in mock_post.call_args.kwargs["data"]["caption"]
    finally:
        os.unlink(tmp_path)


def test_send_photo_disabled_does_not_call_api():
    notifier = Notifier(token=None, chat_id=None)
    with patch("bot.notifier.requests.post") as mock_post:
        notifier.send_photo("/nonexistent.png", caption="test")
        mock_post.assert_not_called()


def test_send_photo_missing_file_does_not_raise():
    notifier = Notifier(token="fake_token", chat_id="123")
    with patch("bot.notifier.requests.post"):
        notifier.send_photo("/tmp/does_not_exist_ttm.png", caption="oops")  # must not raise


def test_send_photo_caption_truncated_to_1024():
    notifier = Notifier(token="fake_token", chat_id="123")
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
        f.write(b"\x89PNG")
        tmp_path = f.name
    try:
        with patch("bot.notifier.requests.post") as mock_post:
            mock_post.return_value = MagicMock(status_code=200)
            notifier.send_photo(tmp_path, caption="x" * 2000)
            caption = mock_post.call_args.kwargs["data"]["caption"]
            assert len(caption) <= 1024
    finally:
        os.unlink(tmp_path)
