from unittest.mock import patch, MagicMock
from bot.notifier import Notifier

def test_send_calls_telegram_api():
    notifier = Notifier(token="fake_token", chat_id="123")
    with patch("bot.notifier.requests.post") as mock_post:
        mock_post.return_value = MagicMock(status_code=200)
        notifier.send("Worker 1 reached checkout!")
        mock_post.assert_called_once()
        call_kwargs = mock_post.call_args
        assert "Worker 1 reached checkout!" in str(call_kwargs)

def test_disabled_notifier_does_not_call_api():
    notifier = Notifier(token=None, chat_id=None)
    with patch("bot.notifier.requests.post") as mock_post:
        notifier.send("test")
        mock_post.assert_not_called()

def test_send_failure_does_not_raise():
    notifier = Notifier(token="fake_token", chat_id="123")
    with patch("bot.notifier.requests.post", side_effect=Exception("network error")):
        notifier.send("test")  # should not raise
