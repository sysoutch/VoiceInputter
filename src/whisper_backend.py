"""Local transcription using faster-whisper, loaded only when selected."""
import shutil
import threading

from .config import INPUT_FILENAME

LANGUAGE_CODES = {
    "english": "en", "german": "de", "french": "fr", "italian": "it",
    "spanish": "es", "japanese": "ja", "chinese": "zh",
}


class WhisperBackend:
    def __init__(self, logger, model_name="base"):
        self.logger = logger
        self.model_name = model_name
        self.model = None
        self.lock = threading.Lock()
        self.last_error = None

    def _ensure_model(self):
        """Load the model once. Call with self.lock held."""
        if self.model is not None:
            return
        from faster_whisper import WhisperModel
        try:
            # Already downloaded: load from the local cache without contacting Hugging Face.
            self.model = WhisperModel(self.model_name, device="cpu", compute_type="int8",
                                      local_files_only=True)
            self.logger.info("Loaded local Whisper model %s from cache", self.model_name)
        except Exception:
            self.logger.info("Downloading local Whisper model %s (first use)", self.model_name)
            self.model = WhisperModel(self.model_name, device="cpu", compute_type="int8")
            self.logger.info("Loaded local Whisper model %s", self.model_name)

    def preload(self):
        """Load the model in the background so the first transcription is fast."""
        def run():
            try:
                with self.lock:
                    self._ensure_model()
            except Exception as exc:
                self.logger.error("Whisper preload failed: %s", exc)
        threading.Thread(target=run, daemon=True).start()

    def process(self, audio_data, sample_rate, language="auto"):
        self.last_error = None
        try:
            with self.lock:
                self._ensure_model()
                name = language.lower()
                selected_language = None if name == "auto" else LANGUAGE_CODES.get(name, name)
                segments, _ = self.model.transcribe(INPUT_FILENAME, language=selected_language)
                return " ".join(segment.text.strip() for segment in segments).strip()
        except Exception as exc:
            self.last_error = str(exc)
            self.logger.error("Local Whisper transcription failed: %s", exc)
            return None


class TranscriptionBackend:
    def __init__(self, comfy, whisper):
        self.comfy = comfy
        self.whisper = whisper
        self.selected = "Whisper (local)"
        self.last_error = None
        # Every backend reads the shared INPUT_FILENAME, so local recordings,
        # bot audio and LAN requests take turns.
        self.file_lock = threading.Lock()

    def transcribe_bytes(self, data, language="auto"):
        """Transcribe audio given as bytes (any format ffmpeg reads)."""
        with self.file_lock:
            with open(INPUT_FILENAME, "wb") as f:
                f.write(data)
            return self.process(None, None, language=language)

    def transcribe_file(self, path, language="auto"):
        """Transcribe an audio file without disturbing a concurrent request."""
        with self.file_lock:
            shutil.copy(path, INPUT_FILENAME)
            return self.process(None, None, language=language)

    def process(self, audio_data, sample_rate, language="auto"):
        backend = self.whisper if self.selected == "Whisper (local)" else self.comfy
        result = backend.process(audio_data, sample_rate, language=language)
        self.last_error = getattr(backend, "last_error", None)
        return result
