"""Tests for speech configuration."""

from surf.core.config import SpeechConfig, SurfConfig


def test_speech_config_defaults():
    cfg = SpeechConfig()
    assert cfg.backend == "auto"
    assert cfg.model == "base"
    assert cfg.language == ""
    assert cfg.device == "auto"
    assert cfg.compute_type == "float16"


def test_surf_config_has_speech():
    cfg = SurfConfig()
    assert hasattr(cfg, "speech")
    assert isinstance(cfg.speech, SpeechConfig)
    assert cfg.speech.backend == "auto"


def test_surf_system_has_speech_backend():
    """SurfSystem has a speech_backend attribute."""
    from surf.system import SurfSystem

    assert "speech_backend" in SurfSystem.__dataclass_fields__
