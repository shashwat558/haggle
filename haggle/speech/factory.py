import httpx

from haggle.settings import Settings
from haggle.speech.base import SpeechProvider
from haggle.speech.elevenlabs import ElevenLabsSpeech
from haggle.speech.sarvam import SarvamSpeech


def make_speech(
    settings: Settings,
    http: httpx.AsyncClient,
    name: str | None = None,
    output_format: str = "ulaw_8000",
) -> SpeechProvider:
    choice = name or settings.speech_provider
    if choice == "elevenlabs":
        if not settings.elevenlabs_api_key or not settings.elevenlabs_voice_id:
            raise RuntimeError("HAGGLE_ELEVENLABS_API_KEY and HAGGLE_ELEVENLABS_VOICE_ID needed")
        stt_key = settings.elevenlabs_stt_api_key
        return ElevenLabsSpeech(
            settings.elevenlabs_api_key.get_secret_value(),
            settings.elevenlabs_voice_id,
            http,
            tts_model=settings.elevenlabs_tts_model,
            stt_api_key=stt_key.get_secret_value() if stt_key else None,
            output_format=output_format,
            language_code="hi" if settings.agent_language == "hinglish" else None,
            voice_settings={
                "stability": settings.elevenlabs_stability,
                "similarity_boost": settings.elevenlabs_similarity,
                "style": settings.elevenlabs_style,
                "speed": settings.elevenlabs_speed,
                "use_speaker_boost": True,
            },
        )
    if choice == "sarvam":
        if not settings.sarvam_api_key:
            raise RuntimeError("HAGGLE_SARVAM_API_KEY needed")
        return SarvamSpeech(settings.sarvam_api_key.get_secret_value(), http)
    raise RuntimeError(f"unknown speech provider {choice}")
