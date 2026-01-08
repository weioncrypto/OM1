from unittest.mock import Mock, patch

import pytest

from providers.asr_provider import ASRProvider, AudioDeviceError, check_audio_devices_available


@pytest.fixture
def ws_url():
    return "ws://test.url"


@pytest.fixture(autouse=True)
def reset_singleton():
    """Reset singleton instances between tests."""
    ASRProvider.reset()  # type: ignore
    yield
    ASRProvider.reset()  # type: ignore


@pytest.fixture
def mock_dependencies():
    with (
        patch("providers.asr_provider.ws.Client") as mock_ws_client,
        patch("providers.asr_provider.AudioInputStream") as mock_audio_stream,
        patch("providers.asr_provider.check_audio_devices_available") as mock_check_audio,
    ):
        mock_check_audio.return_value = (True, 1, "Found 1 audio input device(s)")
        yield mock_ws_client, mock_audio_stream, mock_check_audio


@pytest.fixture
def mock_dependencies_no_audio():
    """Mock dependencies with no audio devices available."""
    with (
        patch("providers.asr_provider.ws.Client") as mock_ws_client,
        patch("providers.asr_provider.check_audio_devices_available") as mock_check_audio,
    ):
        mock_check_audio.return_value = (
            False,
            0,
            "No audio devices found. This is common in headless environments.",
        )
        yield mock_ws_client, mock_check_audio


def test_initialization(ws_url, mock_dependencies):
    mock_ws_client, mock_audio_stream, mock_check_audio = mock_dependencies
    provider = ASRProvider(ws_url)

    mock_ws_client.assert_called_once_with(url=ws_url)
    mock_audio_stream.assert_called_once()
    assert not provider.running
    assert not provider.headless_mode


def test_singleton_pattern(ws_url, mock_dependencies):
    mock_ws_client, mock_audio_stream, mock_check_audio = mock_dependencies
    provider1 = ASRProvider(ws_url)
    provider2 = ASRProvider(ws_url)
    assert provider1 is provider2


def test_register_message_callback(ws_url, mock_dependencies):
    mock_ws_client, mock_audio_stream, mock_check_audio = mock_dependencies
    provider = ASRProvider(ws_url)
    callback = Mock()
    provider.register_message_callback(callback)

    mock_ws_client.return_value.register_message_callback.assert_called_once_with(
        callback
    )


def test_start(ws_url, mock_dependencies):
    mock_ws_client, mock_audio_stream, mock_check_audio = mock_dependencies
    provider = ASRProvider(ws_url)
    provider.start()

    assert provider.running
    mock_ws_client.return_value.start.assert_called_once()
    mock_audio_stream.return_value.start.assert_called_once()


def test_stop(ws_url, mock_dependencies):
    mock_ws_client, mock_audio_stream, mock_check_audio = mock_dependencies
    provider = ASRProvider(ws_url)
    provider.start()
    provider.stop()

    assert not provider.running
    mock_audio_stream.return_value.stop.assert_called_once()
    mock_ws_client.return_value.stop.assert_called_once()


# Tests for headless mode and audio device detection


def test_no_audio_devices_raises_error(ws_url, mock_dependencies_no_audio):
    """Test that AudioDeviceError is raised when no audio devices and allow_headless=False."""
    mock_ws_client, mock_check_audio = mock_dependencies_no_audio

    with pytest.raises(AudioDeviceError) as exc_info:
        ASRProvider(ws_url, allow_headless=False)

    assert "Cannot initialize ASR Provider" in str(exc_info.value)
    assert "No audio devices found" in str(exc_info.value)


def test_headless_mode_enabled(ws_url, mock_dependencies_no_audio):
    """Test that headless mode is enabled when allow_headless=True and no audio devices."""
    mock_ws_client, mock_check_audio = mock_dependencies_no_audio

    provider = ASRProvider(ws_url, allow_headless=True)

    assert provider.headless_mode is True
    assert provider.audio_stream is None
    mock_ws_client.assert_called_once_with(url=ws_url)


def test_headless_mode_start(ws_url, mock_dependencies_no_audio):
    """Test that start() works in headless mode."""
    mock_ws_client, mock_check_audio = mock_dependencies_no_audio

    provider = ASRProvider(ws_url, allow_headless=True)
    provider.start()

    assert provider.running is True
    mock_ws_client.return_value.start.assert_called_once()


def test_headless_mode_stop(ws_url, mock_dependencies_no_audio):
    """Test that stop() works in headless mode."""
    mock_ws_client, mock_check_audio = mock_dependencies_no_audio

    provider = ASRProvider(ws_url, allow_headless=True)
    provider.start()
    provider.stop()

    assert provider.running is False
    mock_ws_client.return_value.stop.assert_called_once()


def test_remote_input_skips_audio_check(ws_url):
    """Test that remote_input=True skips audio device check."""
    with (
        patch("providers.asr_provider.ws.Client") as mock_ws_client,
        patch("providers.asr_provider.AudioInputStream") as mock_audio_stream,
        patch("providers.asr_provider.check_audio_devices_available") as mock_check_audio,
    ):
        mock_check_audio.return_value = (False, 0, "No audio devices")

        provider = ASRProvider(ws_url, remote_input=True)

        mock_check_audio.assert_not_called()
        assert provider.headless_mode is False


def test_check_audio_devices_available_with_devices():
    """Test check_audio_devices_available function with mocked PyAudio."""
    with patch("pyaudio.PyAudio") as mock_pyaudio:
        mock_audio = Mock()
        mock_pyaudio.return_value = mock_audio
        mock_audio.get_device_count.return_value = 2
        mock_audio.get_device_info_by_index.side_effect = [
            {"name": "Microphone", "maxInputChannels": 2},
            {"name": "Speaker", "maxInputChannels": 0},
        ]

        is_available, count, msg = check_audio_devices_available()

        assert is_available is True
        assert count == 1
        assert "Microphone" in msg
        mock_audio.terminate.assert_called_once()


def test_check_audio_devices_available_no_devices():
    """Test check_audio_devices_available when no devices found."""
    with patch("pyaudio.PyAudio") as mock_pyaudio:
        mock_audio = Mock()
        mock_pyaudio.return_value = mock_audio
        mock_audio.get_device_count.return_value = 0

        is_available, count, msg = check_audio_devices_available()

        assert is_available is False
        assert count == 0
        assert "No audio devices found" in msg
        assert "headless environments" in msg


def test_check_audio_devices_available_no_input_channels():
    """Test check_audio_devices_available when devices have no input channels."""
    with patch("pyaudio.PyAudio") as mock_pyaudio:
        mock_audio = Mock()
        mock_pyaudio.return_value = mock_audio
        mock_audio.get_device_count.return_value = 2
        mock_audio.get_device_info_by_index.side_effect = [
            {"name": "Speaker 1", "maxInputChannels": 0},
            {"name": "Speaker 2", "maxInputChannels": 0},
        ]

        is_available, count, msg = check_audio_devices_available()

        assert is_available is False
        assert count == 2
        assert "none have input channels" in msg
