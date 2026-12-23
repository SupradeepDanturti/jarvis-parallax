"""Optional offline speech-to-text (faster-whisper) with clean OpenAI fallback."""
import importlib.util
import io
import os
from pathlib import Path
import tempfile

STT_MODES = ('auto', 'local', 'openai')
STT_PROMPT = (
    'Laptop assistant command or conversational reply. '
    'App names may be any installed Windows application. '
    'Rest commands: enter rest mode; wake up.'
)


def local_stt_available() -> bool:
    """Return True when the optional faster-whisper package is importable."""
    return importlib.util.find_spec('faster_whisper') is not None


def resolve_stt_provider(mode: str, key_configured: bool, local_available: bool) -> str | None:
    """Choose the active STT provider for the configured mode and capabilities."""
    if mode == 'local':
        return 'local' if local_available else None
    if mode == 'openai':
        return 'openai' if key_configured else None
    if mode == 'auto':
        if local_available:
            return 'local'
        if key_configured:
            return 'openai'
        return None
    return None


def _wav_bytes(source) -> bytes:
    if isinstance(source, (bytes, bytearray)):
        return bytes(source)
    if hasattr(source, 'seek') and hasattr(source, 'read'):
        try:
            source.seek(0)
        except (OSError, io.UnsupportedOperation):
            pass
        return bytes(source.read())
    raise TypeError('WAV audio must be bytes or a readable binary stream.')


def transcribe_pcm_wav(
    wav_bytes,
    provider: str,
    *,
    openai_key: str | None = None,
    local_model_dir: str | Path | None = None,
    model_size: str = 'base.en',
    client=None,
) -> str:
    """Transcribe a 16 kHz PCM WAV payload using the selected STT provider."""
    raw = _wav_bytes(wav_bytes)
    if not raw:
        return ''

    if provider == 'local':
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise RuntimeError('Local speech recognition (faster-whisper) is not installed.') from exc
        model_source = str(local_model_dir) if local_model_dir and Path(local_model_dir).exists() else model_size
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(suffix='.wav', delete=False) as handle:
                handle.write(raw)
                tmp_path = handle.name
            model = WhisperModel(model_source, device='cpu', compute_type='int8')
            segments, _info = model.transcribe(tmp_path, beam_size=1, vad_filter=True)
            return ' '.join(
                seg.text.strip() for seg in segments if getattr(seg, 'text', None) and seg.text.strip()
            ).strip()[:1000]
        finally:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    if provider == 'openai':
        owned_client = None
        active_client = client
        if active_client is None:
            if not openai_key:
                raise RuntimeError('OpenAI API key is not configured.')
            try:
                from openai import OpenAI
            except ImportError as exc:
                raise RuntimeError('The openai package is not installed.') from exc
            owned_client = OpenAI(
                api_key=openai_key,
                base_url='https://api.openai.com/v1',
                timeout=15,
                max_retries=0,
            )
            active_client = owned_client
        try:
            audio = io.BytesIO(raw)
            audio.name = 'command.wav'
            transcript = active_client.audio.transcriptions.create(
                model='gpt-transcribe',
                file=audio,
                prompt=STT_PROMPT,
            )
            return (getattr(transcript, 'text', '') or '').strip()[:1000]
        finally:
            if owned_client is not None:
                close = getattr(owned_client, 'close', None)
                if callable(close):
                    close()

    raise RuntimeError(f'Unsupported STT provider: {provider!r}.')
