import logging
from typing import Callable, Optional

from om1_utils import ws

from .singleton import singleton


class AudioDeviceError(Exception):
    """Exception raised when no audio input devices are available."""

    pass


def check_audio_devices_available() -> tuple[bool, int, str]:
    """
    Check if audio input devices are available on the system.

    Returns
    -------
    tuple[bool, int, str]
        A tuple containing:
        - bool: True if audio devices are available, False otherwise
        - int: Number of audio devices found
        - str: Diagnostic message with details
    """
    try:
        import pyaudio

        audio = pyaudio.PyAudio()
        device_count = audio.get_device_count()

        if device_count == 0:
            audio.terminate()
            return (
                False,
                0,
                "No audio devices found. This is common in headless environments "
                "(servers, cloud VMs, WSL, Docker containers without audio support).",
            )

        # Check for input devices specifically
        input_device_count = 0
        input_devices = []
        for i in range(device_count):
            try:
                device_info = audio.get_device_info_by_index(i)
                if device_info.get("maxInputChannels", 0) > 0:
                    input_device_count += 1
                    input_devices.append(f"  [{i}] {device_info.get('name', 'Unknown')}")
            except Exception:
                continue

        audio.terminate()

        if input_device_count == 0:
            return (
                False,
                device_count,
                f"Found {device_count} audio device(s), but none have input channels. "
                "This may indicate missing microphone or audio driver issues.",
            )

        device_list = "\n".join(input_devices)
        return (
            True,
            input_device_count,
            f"Found {input_device_count} audio input device(s):\n{device_list}",
        )

    except ImportError:
        return (
            False,
            0,
            "PyAudio is not installed. Please install it with: pip install pyaudio",
        )
    except Exception as e:
        return (
            False,
            0,
            f"Error checking audio devices: {e}. "
            "This may indicate missing audio drivers or system audio configuration issues.",
        )


@singleton
class ASRProvider:
    """
    Audio Speech Recognition Provider that handles audio streaming and websocket communication.

    This class implements a singleton pattern to manage audio input streaming and websocket
    communication for speech recognition services. It runs in a separate thread to handle
    continuous audio processing.
    """

    def __init__(
        self,
        ws_url: str,
        stream_url: Optional[str] = None,
        device_id: Optional[int] = None,
        microphone_name: Optional[str] = None,
        rate: Optional[int] = None,
        chunk: Optional[int] = None,
        language_code: Optional[str] = None,
        remote_input: bool = False,
        enable_tts_interrupt: bool = False,
        allow_headless: bool = False,
    ):
        """
        Initialize the ASR Provider.

        Parameters
        ----------
        ws_url : str
            The websocket URL for the ASR service connection.
        device_id : int
            The device ID of the chosen microphone; used the system default if None
        microphone_name : str
            The name of the microphone to use for audio input
        rate : int
            The audio sample rate for the audio stream; used the system default if None
        chunk : int
            The audio chunk size for the audio stream; used the 200ms default if None
        language_code : str
            The language code for language in the audio stream; used the en-US default if None
        remote_input : bool
            If True, the audio input is processed remotely; defaults to False.
        enable_tts_interrupt : bool
            If True, enables TTS interrupt.
        allow_headless : bool
            If True, allows running without audio devices (headless mode).
            The provider will operate in a degraded state without audio input.

        Raises
        ------
        AudioDeviceError
            If no audio devices are available and allow_headless is False.
        """
        self.running: bool = False
        self.headless_mode: bool = False
        self.audio_stream: Optional["AudioInputStream"] = None

        # Check audio device availability before initializing (skip if using remote input)
        if not remote_input:
            is_available, device_count, diagnostic_msg = check_audio_devices_available()

            if not is_available:
                if allow_headless:
                    logging.warning(
                        "ASR Provider running in HEADLESS MODE - no audio input available.\n"
                        "Diagnostic: %s\n"
                        "Voice input will be disabled. Consider using remote_input=True "
                        "or text-based input alternatives.",
                        diagnostic_msg,
                    )
                    self.headless_mode = True
                else:
                    error_msg = (
                        f"Cannot initialize ASR Provider: {diagnostic_msg}\n"
                        "Possible solutions:\n"
                        "  1. Connect a microphone or audio input device\n"
                        "  2. Set 'allow_headless: true' in config to run without audio\n"
                        "  3. Set 'remote_input: true' to use remote audio input\n"
                        "  4. Use a different input type (e.g., text input) for headless environments"
                    )
                    logging.error(error_msg)
                    raise AudioDeviceError(error_msg)
            else:
                logging.info("Audio device check passed. %s", diagnostic_msg)

        self.ws_client: ws.Client = ws.Client(url=ws_url)
        self.stream_ws_client: Optional[ws.Client] = (
            ws.Client(url=stream_url) if stream_url else None
        )

        # Only initialize AudioInputStream if not in headless mode
        if not self.headless_mode:
            from om1_speech import AudioInputStream

            self.audio_stream = AudioInputStream(
                rate=rate,
                chunk=chunk,
                device=device_id,
                device_name=microphone_name,  # type: ignore
                audio_data_callback=self.ws_client.send_message,
                language_code=language_code,
                remote_input=remote_input,
                enable_tts_interrupt=enable_tts_interrupt,
            )

    def register_message_callback(self, message_callback: Optional[Callable]):
        """
        Register a callback for processing ASR results.

        Parameters
        ----------
        callback : Optional[Callable])
            The callback function to process ASR results.
        """
        if message_callback is not None:
            self.ws_client.register_message_callback(message_callback)

    def start(self):
        """
        Start the ASR provider.

        Initializes and starts the websocket client, audio stream, and processing thread
        if not already running. In headless mode, only websocket clients are started.
        """
        if self.running:
            logging.warning("ASR provider is already running")
            return

        if self.headless_mode:
            logging.warning(
                "ASR provider starting in HEADLESS MODE - audio input disabled"
            )
            self.running = True
            self.ws_client.start()
            if self.stream_ws_client:
                self.stream_ws_client.start()
            return

        self.running = True
        self.ws_client.start()
        if self.audio_stream:
            self.audio_stream.start()

        if self.stream_ws_client:
            self.stream_ws_client.start()
            if self.audio_stream:
                self.audio_stream.register_audio_data_callback(
                    self.stream_ws_client.send_message
                )
                # Register the audio stream to fill the buffer for remote input
                if self.audio_stream.remote_input:
                    self.stream_ws_client.register_message_callback(
                        self.audio_stream.fill_buffer_remote
                    )

        logging.info("ASR provider started")

    def stop(self):
        """
        Stop the ASR provider.

        Stops the audio stream and websocket clients, and sets the running state to False.
        """
        self.running = False
        if self.audio_stream:
            self.audio_stream.stop()
        self.ws_client.stop()

        if self.stream_ws_client:
            self.stream_ws_client.stop()
